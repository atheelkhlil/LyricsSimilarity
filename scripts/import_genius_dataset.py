import os
import random
import sys
import time

import pandas as pd
from bson import ObjectId
from pymilvus import MilvusClient
from pymongo import MongoClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from embed_lyrics_milvus import (
    CHUNK_OVERLAP_WORDS,
    CHUNK_SIZE_WORDS,
    EMBEDDING_MODEL,
    MILVUS_COLLECTION,
    MILVUS_URI,
    MIN_CHUNK_WORDS,
    MONGO_COLLECTION,
    MONGO_DB,
    MONGO_URI,
    chunk_text,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv")
GENIUS_CSV = os.path.join(CSV_DIR, "song_lyrics.csv")

TARGET_LANGUAGE = "en"
# Aus einer vollen Voranalyse der Datei ermittelt (siehe PROJECT_CONTEXT.md) -- nur fuer die
# ETA-Anzeige im GPU-Modus verwendet, nicht korrektheitsrelevant.
KNOWN_ENGLISH_COUNT = 3_374_198

CPU_TIME_BUDGET_SECONDS = 3600
CPU_SAFETY_MARGIN_SECONDS = 300
CALIBRATION_SONGS = 200

READ_CHUNKSIZE = 50_000
SONGS_PER_BATCH = 100  # wie viele Songs zusammen ans Modell gehen (bessere Batch-/GPU-Auslastung)
REPORT_INTERVAL_SECONDS = 60

USE_COLUMNS = ["title", "artist", "lyrics", "language", "tag", "year", "views"]


def detect_gpu():
    import torch

    return torch.cuda.is_available()


def read_english_rows_stream():
    """Generator ueber ALLE englischen Zeilen (GPU-Modus: kompletter Datensatz)."""
    for chunk in pd.read_csv(GENIUS_CSV, usecols=USE_COLUMNS, chunksize=READ_CHUNKSIZE, low_memory=False):
        en = chunk[chunk["language"] == TARGET_LANGUAGE]
        for row in en.to_dict("records"):
            yield row


def reservoir_sample_english_rows(target_count, seed=42):
    """Ein-Pass-Reservoir-Sampling (Algorithmus R) ueber alle englischen Zeilen.

    Liefert eine echte Zufallsstichprobe der Groesse target_count, die sich dadurch
    automatisch proportional ueber alle Kuenstler verteilt, statt durch die Reihenfolge
    in der Datei verzerrt zu sein (z.B. wenn die ersten N Zeilen zufaellig wenige
    Kuenstler dominieren wuerden). Haelt dabei nur target_count Zeilen im Speicher,
    nicht die komplette 9GB-Datei.
    """
    rng = random.Random(seed)
    reservoir = []
    seen = 0

    for chunk in pd.read_csv(GENIUS_CSV, usecols=USE_COLUMNS, chunksize=READ_CHUNKSIZE, low_memory=False):
        en_rows = chunk[chunk["language"] == TARGET_LANGUAGE].to_dict("records")
        for row in en_rows:
            seen += 1
            if len(reservoir) < target_count:
                reservoir.append(row)
            else:
                j = rng.randint(0, seen - 1)
                if j < target_count:
                    reservoir[j] = row
        print(f"  {seen} englische Zeilen durchsucht, Reservoir {len(reservoir)}/{target_count} ...", flush=True)

    return reservoir


def calibrate_throughput(model):
    print(f"Kalibriere Durchsatz mit {CALIBRATION_SONGS} Beispiel-Songs ...", flush=True)
    sample_rows = []
    for chunk in pd.read_csv(GENIUS_CSV, usecols=USE_COLUMNS, chunksize=READ_CHUNKSIZE, low_memory=False):
        en = chunk[chunk["language"] == TARGET_LANGUAGE]
        sample_rows.extend(en.to_dict("records"))
        if len(sample_rows) >= CALIBRATION_SONGS:
            break
    sample_rows = sample_rows[:CALIBRATION_SONGS]

    all_chunks = []
    for row in sample_rows:
        all_chunks.extend(chunk_text(str(row.get("lyrics") or "")))

    t0 = time.time()
    if all_chunks:
        model.encode(all_chunks, batch_size=128, show_progress_bar=False)
    elapsed = time.time() - t0

    songs_per_second = (len(sample_rows) / elapsed) if elapsed > 0 else 0.1
    print(
        f"  Kalibrierung: {songs_per_second:.2f} Songs/s "
        f"({elapsed:.1f}s fuer {len(sample_rows)} Songs, {len(all_chunks)} Chunks)",
        flush=True,
    )
    return songs_per_second


def process_song_batch(song_batch, model, mongo_col, milvus_client):
    mongo_docs = []
    per_song = []  # (mongo_id, artist, title)
    flat_chunks = []
    flat_owner_idx = []

    for row in song_batch:
        title = str(row.get("title") or "").strip()
        artist = str(row.get("artist") or "").strip()
        lyric = row.get("lyrics")
        if not title or not artist or not lyric or pd.isna(lyric):
            continue

        chunks = chunk_text(str(lyric))
        if not chunks:
            continue

        object_id = ObjectId()
        mongo_docs.append(
            {
                "_id": object_id,
                "title": title,
                "artist_name": artist,
                "release": None,
                "duration": None,
                "artist_familiarity": None,
                "artist_hotttnesss": None,
                "year": float(row["year"]) if pd.notna(row.get("year")) else None,
                "release_date": None,
                "views": int(row["views"]) if pd.notna(row.get("views")) else None,
                "genre_tag": row.get("tag"),
                "source": "genius_dataset",
                "lyric_embedded": True,
                "chunk_count": len(chunks),
            }
        )
        song_idx = len(per_song)
        per_song.append((str(object_id), artist, title))
        flat_chunks.extend(chunks)
        flat_owner_idx.extend([song_idx] * len(chunks))

    if not mongo_docs:
        return 0, 0

    mongo_col.insert_many(mongo_docs)

    embeddings = model.encode(flat_chunks, batch_size=128, show_progress_bar=False)

    milvus_records = []
    chunk_counters = {}
    for chunk_txt, vector, song_idx in zip(flat_chunks, embeddings, flat_owner_idx):
        mongo_id, artist, title = per_song[song_idx]
        chunk_index = chunk_counters.get(song_idx, 0)
        chunk_counters[song_idx] = chunk_index + 1
        milvus_records.append(
            {
                "embedding": vector.tolist(),
                "mongo_id": mongo_id,
                "chunk_index": chunk_index,
                "artist": artist[:256],
                "title": title[:512],
                "chunk_text": chunk_txt[:3000],
            }
        )

    milvus_client.insert(collection_name=MILVUS_COLLECTION, data=milvus_records)
    return len(mongo_docs), len(flat_chunks)


def process_rows(rows_iterable, total_hint, model, mongo_col, milvus_client):
    processed = 0
    total_chunks = 0
    start = time.time()
    last_report = start
    song_batch = []

    def flush(batch):
        nonlocal processed, total_chunks
        if not batch:
            return
        p, c = process_song_batch(batch, model, mongo_col, milvus_client)
        processed += p
        total_chunks += c

    def maybe_report():
        nonlocal last_report
        now = time.time()
        if now - last_report < REPORT_INTERVAL_SECONDS:
            return
        elapsed = now - start
        rate = processed / elapsed if elapsed > 0 else 0
        eta = ""
        if total_hint and rate > 0:
            remaining = max(total_hint - processed, 0)
            eta = f", ETA ~{(remaining / rate) / 60:.1f} min"
        total_str = f"/{total_hint}" if total_hint else ""
        print(
            f"  [{elapsed / 60:.1f} min] {processed}{total_str} Songs, {total_chunks} Chunks, "
            f"{rate:.2f} Songs/s{eta}",
            flush=True,
        )
        last_report = now

    for row in rows_iterable:
        song_batch.append(row)
        if len(song_batch) >= SONGS_PER_BATCH:
            flush(song_batch)
            song_batch = []
            maybe_report()

    flush(song_batch)
    maybe_report()

    return processed, total_chunks


def main():
    print("Pruefe GPU-Verfuegbarkeit ...", flush=True)
    has_gpu = detect_gpu()
    print(f"GPU verfuegbar: {has_gpu}", flush=True)

    from sentence_transformers import SentenceTransformer

    print(f"Lade Embedding-Modell '{EMBEDDING_MODEL}' ({'GPU' if has_gpu else 'CPU'}) ...", flush=True)
    model = SentenceTransformer(EMBEDDING_MODEL, device="cuda" if has_gpu else "cpu")

    mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    mongo_col = mongo_client[MONGO_DB][MONGO_COLLECTION]

    milvus_client = MilvusClient(uri=MILVUS_URI)
    if not milvus_client.has_collection(MILVUS_COLLECTION):
        raise RuntimeError(
            f"Milvus-Collection '{MILVUS_COLLECTION}' existiert nicht. "
            "Zuerst embed_lyrics_milvus.py laufen lassen (legt Schema + Basisdaten an)."
        )

    if has_gpu:
        print("GPU-Modus: importiere ALLE englischen Songs, Fortschritt alle 60s.", flush=True)
        rows_iter = read_english_rows_stream()
        processed, total_chunks = process_rows(rows_iter, KNOWN_ENGLISH_COUNT, model, mongo_col, milvus_client)
    else:
        print(
            f"Keine GPU gefunden -- kalibriere Zielgroesse fuer max. "
            f"{CPU_TIME_BUDGET_SECONDS / 60:.0f} Minuten Laufzeit.",
            flush=True,
        )
        songs_per_second = calibrate_throughput(model)
        remaining_budget = max(CPU_TIME_BUDGET_SECONDS - CPU_SAFETY_MARGIN_SECONDS, 60)
        target_count = max(int(remaining_budget * songs_per_second), 1)
        print(
            f"Zielgroesse: {target_count} Songs (Zufallsstichprobe, "
            "verteilt sich proportional ueber alle Kuenstler).",
            flush=True,
        )

        rows = reservoir_sample_english_rows(target_count)
        processed, total_chunks = process_rows(rows, len(rows), model, mongo_col, milvus_client)

    print(f"Fertig: {processed} Songs importiert, {total_chunks} Chunks in Milvus (Quelle: genius_dataset).")


if __name__ == "__main__":
    main()
