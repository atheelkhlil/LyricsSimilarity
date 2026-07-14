"""
Setzt den gedeckelten Import aus rebuild_milvus_clean.py fort, falls der abgebrochen ist --
OHNE die Collection erneut zu droppen oder MongoDB nochmal zu bereinigen. Ueberspringt bereits
importierte genius_ids (erkannt an vorhandenen MongoDB-Dokumenten mit source=genius_dataset).
"""

import glob
import os
import sys
import time

import pandas as pd
from bson import ObjectId
from pymilvus import MilvusClient
from pymongo import MongoClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from embed_lyrics_milvus import MILVUS_COLLECTION, MILVUS_URI, MONGO_COLLECTION, MONGO_DB, MONGO_URI  # noqa: E402

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv", "genius_results")

MAX_FILES = 600
INSERT_BATCH = 512
MAX_RETRIES = 8


def with_retry(fn, *args, **kwargs):
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if attempt == MAX_RETRIES:
                raise
            print(f"  Milvus-Fehler (Versuch {attempt}/{MAX_RETRIES}): {e} -- warte und versuche erneut ...", flush=True)
            time.sleep(10)


def main():
    mongo = MongoClient(MONGO_URI, serverSelectionTimeoutMS=10000)
    mongo_col = mongo[MONGO_DB][MONGO_COLLECTION]
    milvus_client = MilvusClient(uri=MILVUS_URI)

    already_ids = {doc["genius_id"] for doc in mongo_col.find({"source": "genius_dataset"}, {"genius_id": 1})}
    print(f"Bereits importiert: {len(already_ids)} Songs -- werden uebersprungen.", flush=True)

    files = sorted(glob.glob(os.path.join(RESULTS_DIR, "genius_result_*.parquet")))[:MAX_FILES]
    print(f"Setze Import fort ({len(files)} Dateien gesamt gedeckelt) ...", flush=True)

    total_songs = 0
    total_skipped = 0
    milvus_buffer = []

    def flush():
        nonlocal milvus_buffer
        if milvus_buffer:
            with_retry(milvus_client.insert, collection_name=MILVUS_COLLECTION, data=milvus_buffer)
            milvus_buffer = []

    for fi, path in enumerate(files):
        try:
            df = pd.read_parquet(path)
        except Exception as e:
            print(f"  UEBERSPRINGE {os.path.basename(path)} (nicht lesbar: {e})", flush=True)
            continue

        for genius_id, group in df.groupby("genius_id"):
            if int(genius_id) in already_ids:
                total_skipped += 1
                continue

            first = group.iloc[0]
            object_id = ObjectId()
            mongo_col.insert_one({
                "_id": object_id,
                "title": first["title"],
                "artist_name": first["artist"],
                "release": None,
                "duration": None,
                "artist_familiarity": None,
                "artist_hotttnesss": None,
                "year": float(first["year"]) if pd.notna(first["year"]) else None,
                "release_date": None,
                "views": int(first["views"]) if pd.notna(first["views"]) else None,
                "genre_tag": first["genre_tag"],
                "genius_id": int(genius_id),
                "source": "genius_dataset",
                "lyric_embedded": True,
                "chunk_count": len(group),
            })
            mongo_id_str = str(object_id)
            for _, row in group.iterrows():
                milvus_buffer.append({
                    "embedding": list(row["embedding"]),
                    "mongo_id": mongo_id_str,
                    "chunk_index": int(row["chunk_index"]),
                    "artist": str(row["artist"])[:256],
                    "title": str(row["title"])[:512],
                    "chunk_text": str(row["chunk_text"])[:3000],
                })
            if len(milvus_buffer) >= INSERT_BATCH:
                flush()
            already_ids.add(int(genius_id))
            total_songs += 1

        if (fi + 1) % 25 == 0:
            print(f"  ... {fi+1}/{len(files)} Dateien, {total_songs} neu importiert, {total_skipped} uebersprungen", flush=True)

    flush()
    print(f"Fertig: {total_songs} neu importiert, {total_skipped} uebersprungen (schon vorhanden).", flush=True)


if __name__ == "__main__":
    main()
