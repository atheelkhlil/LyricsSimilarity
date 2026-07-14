"""
Laeuft AUF KAGGLE, nicht lokal. Wird per `kaggle kernels push` hochgeladen und dort ausgefuehrt
(siehe scripts/kaggle_start_run.py). Braucht als Dataset-Inputs:
  - genius-song-lyrics-with-language-information (der Genius-Lyrics-Datensatz)
  - lyricssimilarity-sync (msd_keys_pending.parquet + processed_genius_ids.parquet +
    existing_keys.parquet, siehe scripts/export_genius_sync_files.py)

Kaggle mountet Dataset-Inputs nicht immer am gleichen Pfad (beobachtet: mal direkt unter
/kaggle/input/<slug>/, mal unter /kaggle/input/datasets/<owner>/<slug>/, je nach Lauf
unterschiedlich) -- deshalb suchen find_dir_containing()/debug_walk() die Dateien zur Laufzeit,
statt einen festen Pfad anzunehmen.

Ablauf: Pass 1 embedded zuerst alle Genius-Songs, die zu einem MSD-Song ohne Lyrics passen
(Kuenstler+Titel-Match). Erst wenn Pass 1 fertig ist (oder das Zeitlimit erreicht), startet
Pass 2 und embedded weitere, neue Songs (kein MSD-Treffer noetig, aber nicht schon Teil des
urspruenglichen 21-Kuenstler-Korpus). Ergebnisse landen als Parquet-Dateien in /kaggle/working/,
die nach Lauf-Ende heruntergeladen werden (scripts/kaggle_fetch_results.py). Bereits verarbeitete
Genius-Zeilen (per eindeutiger `id`-Spalte) werden uebersprungen -- ein Re-Run mit aktualisierten
Sync-Dateien macht dort weiter, wo der letzte Lauf aufgehoert hat.
"""

import os
import subprocess
import sys
import time
import unicodedata

subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "sentence-transformers"])

import pandas as pd  # noqa: E402
import torch  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402

INPUT_ROOT = "/kaggle/input"
OUTPUT_DIR = "/kaggle/working"

TARGET_LANGUAGE = "en"
EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
CHUNK_SIZE_WORDS = 60
CHUNK_OVERLAP_WORDS = 20
MIN_CHUNK_WORDS = 15
READ_CHUNKSIZE = 50_000
SONGS_PER_BATCH = 200
REPORT_INTERVAL_SECONDS = 60
OUTPUT_FLUSH_SONGS = 5000
MAX_RUNTIME_SECONDS = 8 * 3600  # Sicherheitsstopp vor Kaggle-Session-Limit

USE_COLUMNS = ["title", "artist", "lyrics", "language", "tag", "year", "views", "id"]


def normalize_str(s):
    if s is None:
        return ""
    nfkd = unicodedata.normalize("NFKD", str(s))
    ascii_str = nfkd.encode("ascii", "ignore").decode("ascii")
    return ascii_str.strip().lower()


def chunk_text(text, size=CHUNK_SIZE_WORDS, overlap=CHUNK_OVERLAP_WORDS, min_words=MIN_CHUNK_WORDS):
    words = str(text).split()
    if not words:
        return []
    step = size - overlap
    chunks = [" ".join(words[i : i + size]) for i in range(0, len(words), step)]
    if len(chunks) > 1:
        chunks = [c for c in chunks if len(c.split()) >= min_words]
    return chunks


def debug_walk(path, depth=0, max_depth=3):
    if depth > max_depth:
        return
    try:
        entries = os.listdir(path)
    except Exception as e:
        print(f"{'  ' * depth}{path} -> Fehler: {e}", flush=True)
        return
    print(f"{'  ' * depth}{path}/ -> {entries}", flush=True)
    for entry in entries:
        full = os.path.join(path, entry)
        if os.path.isdir(full):
            debug_walk(full, depth + 1, max_depth)


def find_dir_containing(filename, search_root=INPUT_ROOT, max_depth=5):
    """Kaggle mountet Dataset-Inputs nicht immer am gleichen Pfad (mal direkt unter
    /kaggle/input/<slug>/, mal unter /kaggle/input/datasets/<owner>/<slug>/ -- beobachtet
    zwischen zwei Laeufen desselben Setups). Deshalb hier aktiv suchen statt einen festen
    Pfad anzunehmen."""
    for root, _dirs, files in os.walk(search_root):
        depth = root[len(search_root) :].count(os.sep)
        if depth > max_depth:
            continue
        if filename in files:
            return root
    return None


def load_sync_files():
    sync_dir = find_dir_containing("msd_keys_pending.parquet")
    if sync_dir is None:
        print("Sync-Datei nirgends unter /kaggle/input gefunden, zeige Mount-Struktur zur Diagnose:", flush=True)
        debug_walk(INPUT_ROOT)
        raise FileNotFoundError("msd_keys_pending.parquet nicht gefunden -- siehe Diagnose-Ausgabe oben")
    print(f"Sync-Dateien gefunden unter: {sync_dir}", flush=True)

    msd_keys = pd.read_parquet(os.path.join(sync_dir, "msd_keys_pending.parquet"))
    processed_ids_df = pd.read_parquet(os.path.join(sync_dir, "processed_genius_ids.parquet"))
    existing_keys_df = pd.read_parquet(os.path.join(sync_dir, "existing_keys.parquet"))

    msd_lookup = {}
    for row in msd_keys.itertuples():
        msd_lookup.setdefault((row.artist_norm, row.title_norm), row.mongo_id)

    # Songs, die schon aus dem urspruenglichen 21-Kuenstler-Korpus embedded sind -- nicht
    # nochmal als "neuen" Song importieren, sonst gibt es Fast-Duplikate in der Datenbank.
    existing_key_set = {(row.artist_norm, row.title_norm) for row in existing_keys_df.itertuples()}

    processed_id_set = set(processed_ids_df["genius_id"].tolist())
    print(
        f"MSD-Keys geladen: {len(msd_lookup)}, bereits verarbeitete Genius-IDs: {len(processed_id_set)}, "
        f"bereits vorhandene Songs (Dedup): {len(existing_key_set)}"
    )
    return msd_lookup, processed_id_set, existing_key_set


class RunState:
    def __init__(self, model, msd_lookup, processed_id_set, existing_key_set, genius_csv):
        self.model = model
        self.msd_lookup = msd_lookup
        self.processed_id_set = processed_id_set
        self.existing_key_set = existing_key_set
        self.genius_csv = genius_csv
        self.result_rows = []
        self.output_file_idx = 0
        self.processed = 0
        self.matched_msd = 0
        self.skipped_existing = 0
        self.total_chunks = 0
        self.start = time.time()
        self.last_report = self.start

    def flush_output(self):
        if self.result_rows:
            out_df = pd.DataFrame(self.result_rows)
            path = os.path.join(OUTPUT_DIR, f"genius_result_{self.output_file_idx:04d}.parquet")
            out_df.to_parquet(path, index=False)
            print(f"  -> {len(self.result_rows)} Zeilen geschrieben nach {path}", flush=True)
            self.result_rows = []
            self.output_file_idx += 1

        pd.DataFrame({"genius_id": list(self.processed_id_set)}).to_parquet(
            os.path.join(OUTPUT_DIR, "processed_genius_ids_new.parquet"), index=False
        )

    def maybe_report(self):
        now = time.time()
        if now - self.last_report < REPORT_INTERVAL_SECONDS:
            return
        elapsed = now - self.start
        rate = self.processed / elapsed if elapsed > 0 else 0
        print(
            f"  [{elapsed / 60:.1f} min] {self.processed} Songs verarbeitet "
            f"({self.matched_msd} MSD-Treffer, {self.total_chunks} Chunks), {rate:.2f} Songs/s",
            flush=True,
        )
        self.last_report = now

    def deadline_reached(self):
        return time.time() - self.start >= MAX_RUNTIME_SECONDS


def process_batch(batch, state):
    flat_chunks = []
    flat_owner = []
    song_meta = []

    for row in batch:
        title = str(row.get("title") or "").strip()
        artist = str(row.get("artist") or "").strip()
        lyric = row.get("lyrics")
        if not title or not artist or not lyric or pd.isna(lyric):
            continue

        key = row["_norm_key"]

        if key in state.existing_key_set:
            # Song ist bereits aus dem urspruenglichen 21-Kuenstler-Korpus embedded --
            # nicht nochmal als "neuen" Song importieren (Fast-Duplikat vermeiden).
            state.processed_id_set.add(row.get("id"))
            state.skipped_existing += 1
            continue

        chunks = chunk_text(lyric)
        if not chunks:
            continue

        mongo_id = state.msd_lookup.get(key)

        song_idx = len(song_meta)
        song_meta.append(
            {
                "mongo_id": mongo_id,
                "artist": artist,
                "title": title,
                "year": row.get("year"),
                "views": row.get("views"),
                "genre_tag": row.get("tag"),
                "genius_id": row.get("id"),
                "is_msd_match": mongo_id is not None,
            }
        )
        flat_chunks.extend(chunks)
        flat_owner.extend([song_idx] * len(chunks))

    if not flat_chunks:
        return

    embeddings = state.model.encode(flat_chunks, batch_size=256, show_progress_bar=False)

    chunk_counters = {}
    for chunk_txt, vector, song_idx in zip(flat_chunks, embeddings, flat_owner):
        meta = song_meta[song_idx]
        chunk_index = chunk_counters.get(song_idx, 0)
        chunk_counters[song_idx] = chunk_index + 1
        state.result_rows.append(
            {
                "mongo_id": meta["mongo_id"],
                "artist": meta["artist"][:256],
                "title": meta["title"][:512],
                "year": meta["year"],
                "views": meta["views"],
                "genre_tag": meta["genre_tag"],
                "genius_id": meta["genius_id"],
                "is_msd_match": meta["is_msd_match"],
                "chunk_index": chunk_index,
                "chunk_text": chunk_txt[:3000],
                "embedding": vector.tolist(),
            }
        )

    for meta in song_meta:
        state.processed_id_set.add(meta["genius_id"])

    state.processed += len(song_meta)
    state.matched_msd += sum(1 for m in song_meta if m["is_msd_match"])
    state.total_chunks += len(flat_chunks)


def process_stream(mode, state):
    """Iteriert durch die Genius-CSV chunkweise. mode='msd': nur Zeilen mit MSD-Treffer (Pass 1),
    mode='all': alle noch nicht verarbeiteten Zeilen (Pass 2). Gibt True zurueck, wenn das
    Zeitlimit erreicht wurde (dann sollte kein weiterer Pass mehr gestartet werden).

    Sprache/bereits-verarbeitet/MSD-Zugehoerigkeit werden vektorisiert auf dem ganzen DataFrame
    gefiltert, BEVOR einzelne Zeilen in Python-Dicts umgewandelt werden -- vorher lief `to_dict()`
    plus eine Python-Unicode-Normalisierung pro Zeile ueber alle 3,37 Mio. englischen Zeilen, auch
    wenn am Ende nur ein Bruchteil davon tatsaechlich zu einem Song wird. Das war der eigentliche
    Flaschenhals, nicht das GPU-Embedding (das ist schon gebatcht und schnell)."""
    song_batch = []
    for chunk in pd.read_csv(state.genius_csv, usecols=USE_COLUMNS, chunksize=READ_CHUNKSIZE, low_memory=False):
        chunk = chunk[chunk["language"] == TARGET_LANGUAGE]
        if chunk.empty:
            continue
        chunk = chunk[~chunk["id"].isin(state.processed_id_set)]
        if chunk.empty:
            continue

        norm_keys = [(normalize_str(a), normalize_str(t)) for a, t in zip(chunk["artist"], chunk["title"])]

        if mode == "msd":
            mask = [k in state.msd_lookup for k in norm_keys]
            chunk = chunk[mask]
            norm_keys = [k for k, keep in zip(norm_keys, mask) if keep]
            if chunk.empty:
                continue

        rows = chunk.to_dict("records")
        for row, key in zip(rows, norm_keys):
            row["_norm_key"] = key
            song_batch.append(row)
            if len(song_batch) >= SONGS_PER_BATCH:
                process_batch(song_batch, state)
                song_batch = []

                if len(state.result_rows) >= OUTPUT_FLUSH_SONGS:
                    state.flush_output()
                state.maybe_report()

                if state.deadline_reached():
                    print("Zeitlimit erreicht, schreibe letzte Ergebnisse und beende sauber.", flush=True)
                    return True

    if song_batch:
        process_batch(song_batch, state)
    return False


def detect_usable_gpu():
    """torch.cuda.is_available() kann True liefern, obwohl die zugewiesene GPU-Architektur vom
    installierten PyTorch-Build gar nicht unterstuetzt wird (z.B. aeltere Kaggle-P100-Instanzen
    mit neueren PyTorch-Versionen) -- das faellt erst bei einer echten CUDA-Operation auf, nicht
    bei is_available(). Deshalb hier aktiv testen statt blind zu vertrauen."""
    if not torch.cuda.is_available():
        return False
    try:
        test_tensor = torch.zeros(1, device="cuda")
        _ = test_tensor + 1
        return True
    except Exception as e:
        print(f"GPU gemeldet, aber nicht nutzbar ({e}) -- falle zurueck auf CPU.", flush=True)
        return False


def main():
    has_gpu = detect_usable_gpu()
    print(f"GPU verfuegbar und nutzbar: {has_gpu}", flush=True)
    device = "cuda" if has_gpu else "cpu"

    print(f"Lade Embedding-Modell '{EMBEDDING_MODEL}' ...", flush=True)
    model = SentenceTransformer(EMBEDDING_MODEL, device=device)

    genius_csv = find_dir_containing("song_lyrics.csv")
    if genius_csv is None:
        print("song_lyrics.csv nirgends unter /kaggle/input gefunden, zeige Mount-Struktur zur Diagnose:", flush=True)
        debug_walk(INPUT_ROOT)
        raise FileNotFoundError("song_lyrics.csv nicht gefunden -- siehe Diagnose-Ausgabe oben")
    genius_csv = os.path.join(genius_csv, "song_lyrics.csv")
    print(f"Genius-CSV gefunden unter: {genius_csv}", flush=True)

    msd_lookup, processed_id_set, existing_key_set = load_sync_files()
    state = RunState(model, msd_lookup, processed_id_set, existing_key_set, genius_csv)

    print(f"Pass 1: MSD-Treffer (bis zu {len(msd_lookup)} moegliche Songs) ...", flush=True)
    hit_deadline = process_stream("msd", state)
    state.flush_output()

    if not hit_deadline:
        print("Pass 2: weitere, neue Songs (kein MSD-Treffer noetig) ...", flush=True)
        process_stream("all", state)
        state.flush_output()

    print(
        f"Fertig: {state.processed} Songs verarbeitet, {state.matched_msd} davon MSD-Treffer, "
        f"{state.skipped_existing} als Duplikate uebersprungen, {state.total_chunks} Chunks."
    )


if __name__ == "__main__":
    main()
