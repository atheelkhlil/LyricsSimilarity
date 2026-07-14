"""
TEST-VARIANTE von scripts/kaggle_kernel/genius_embed_kernel.py -- gleiche Logik, aber mit hartem
Limit (100 Songs gesamt) und kurzem Zeitlimit (10 Min.) als Sicherheitsnetz. Dient nur dazu, den
kompletten Kreislauf (Push -> GPU-Verarbeitung -> Fetch -> Import) einmal schnell zu verifizieren,
bevor der echte, potenziell stundenlange Lauf gestartet wird. Braucht dieselben Dataset-Inputs wie
der echte Kernel, siehe dort fuer Details.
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

GENIUS_CSV = "/kaggle/input/datasets/carlosgdcj/genius-song-lyrics-with-language-information/song_lyrics.csv"
SYNC_DIR = "/kaggle/input/datasets/fbutter/lyricssimilarity-sync-test"
OUTPUT_DIR = "/kaggle/working"

TARGET_LANGUAGE = "en"
EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
CHUNK_SIZE_WORDS = 60
CHUNK_OVERLAP_WORDS = 20
MIN_CHUNK_WORDS = 15
READ_CHUNKSIZE = 50_000
SONGS_PER_BATCH = 20
REPORT_INTERVAL_SECONDS = 15
OUTPUT_FLUSH_SONGS = 50
MAX_RUNTIME_SECONDS = 10 * 60  # Testlauf-Sicherheitsnetz
MAX_TOTAL_SONGS = 100  # Testlauf-Limit, nur fuer diese Test-Variante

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


def load_sync_files():
    debug_walk("/kaggle/input")
    msd_keys = pd.read_parquet(os.path.join(SYNC_DIR, "msd_keys_pending.parquet"))
    processed_ids_df = pd.read_parquet(os.path.join(SYNC_DIR, "processed_genius_ids.parquet"))

    msd_lookup = {}
    for row in msd_keys.itertuples():
        msd_lookup.setdefault((row.artist_norm, row.title_norm), row.mongo_id)

    processed_id_set = set(processed_ids_df["genius_id"].tolist())
    print(f"MSD-Keys geladen: {len(msd_lookup)}, bereits verarbeitete Genius-IDs: {len(processed_id_set)}")
    return msd_lookup, processed_id_set


class RunState:
    def __init__(self, model, msd_lookup, processed_id_set):
        self.model = model
        self.msd_lookup = msd_lookup
        self.processed_id_set = processed_id_set
        self.result_rows = []
        self.output_file_idx = 0
        self.processed = 0
        self.matched_msd = 0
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
        return time.time() - self.start >= MAX_RUNTIME_SECONDS or self.processed >= MAX_TOTAL_SONGS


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
        chunks = chunk_text(lyric)
        if not chunks:
            continue

        key = (normalize_str(artist), normalize_str(title))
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


def process_stream(row_filter, state):
    song_batch = []
    for chunk in pd.read_csv(GENIUS_CSV, usecols=USE_COLUMNS, chunksize=READ_CHUNKSIZE, low_memory=False):
        en = chunk[chunk["language"] == TARGET_LANGUAGE]
        for row in en.to_dict("records"):
            if row["id"] in state.processed_id_set:
                continue
            if not row_filter(row):
                continue
            song_batch.append(row)
            if len(song_batch) >= SONGS_PER_BATCH:
                process_batch(song_batch, state)
                song_batch = []

                if len(state.result_rows) >= OUTPUT_FLUSH_SONGS:
                    state.flush_output()
                state.maybe_report()

                if state.deadline_reached():
                    print("Test-Limit erreicht, schreibe letzte Ergebnisse und beende sauber.", flush=True)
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

    msd_lookup, processed_id_set = load_sync_files()
    state = RunState(model, msd_lookup, processed_id_set)

    print(f"[TEST] Pass 1: MSD-Treffer (bis zu {len(msd_lookup)} moegliche Songs, Limit {MAX_TOTAL_SONGS}) ...", flush=True)
    hit_deadline = process_stream(
        lambda r: (normalize_str(r["artist"]), normalize_str(r["title"])) in state.msd_lookup, state
    )
    state.flush_output()

    if not hit_deadline:
        print("[TEST] Pass 2: weitere, neue Songs bis Limit ...", flush=True)
        process_stream(lambda r: True, state)
        state.flush_output()

    print(
        f"[TEST] Fertig: {state.processed} Songs verarbeitet, {state.matched_msd} davon MSD-Treffer, "
        f"{state.total_chunks} Chunks."
    )


if __name__ == "__main__":
    main()
