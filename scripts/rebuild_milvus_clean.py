"""
Baut die Milvus-Collection lyric_chunks sauber neu auf -- nachdem sie durch versehentliche
Doppel-Importe (zwei parallele Prozesse) auf ~15 Mio. Zeilen (doppelt so viele wie noetig)
angewachsen und dadurch nicht mehr ladbar war (Speicherlimit beim Laden ueberschritten).

Strategie: komplett neu aufbauen statt zu deduplizieren (Loeschen erfordert eine geladene
Collection -- genau das scheiterte). Die Embeddings liegen alle in den lokalen Parquet-Dateien
(csv/genius_results/), es ist also KEIN erneutes GPU-Embedding noetig, nur ein sauberer,
einmaliger Re-Insert. Bewusst auf eine begrenzte Anzahl Songs gedeckelt (MAX_FILES), damit die
Collection zuverlaessig ins Speicherbudget passt und beim Laden nie wieder abstuerzt.

Ablauf:
  1. MongoDB bereinigen (alle Genius-Importe rueckgaengig machen: genius_dataset loeschen,
     genius_dataset_matched zuruecksetzen, Progress-Collection leeren)
  2. Milvus-Collection droppen und mit korrektem Schema + mmap frisch neu anlegen
  3. Die ersten MAX_FILES Parquet-Dateien importieren (Single-Process, kein Kaggle-Download)
"""

import glob
import os
import sys

import pandas as pd
from bson import ObjectId
from pymilvus import DataType, MilvusClient
from pymongo import MongoClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from embed_lyrics_milvus import MILVUS_COLLECTION, MILVUS_URI, MONGO_COLLECTION, MONGO_DB, MONGO_URI  # noqa: E402

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv", "genius_results")
PROGRESS_COLLECTION = "genius_import_progress"

MAX_FILES = 600  # Deckelung: nur die ersten N Parquet-Dateien importieren (~300k Songs, ~3 Mio Chunks)
EMBED_DIM = 384
INSERT_BATCH = 512


def clean_mongo(db):
    print("1/3: MongoDB bereinigen ...", flush=True)
    r1 = db[MONGO_COLLECTION].delete_many({"source": "genius_dataset"})
    print(f"  {r1.deleted_count} genius_dataset-Docs geloescht.", flush=True)
    r2 = db[MONGO_COLLECTION].update_many(
        {"source": "genius_dataset_matched"},
        {"$unset": {"genius_id": "", "genius_views": "", "genius_tag": "", "chunk_count": "", "lyric_embedded": "", "source": ""}},
    )
    print(f"  {r2.modified_count} genius_dataset_matched-Docs zurueckgesetzt.", flush=True)
    r3 = db[PROGRESS_COLLECTION].delete_many({})
    print(f"  {r3.deleted_count} Progress-Eintraege geloescht.", flush=True)


def recreate_collection(client):
    print("2/3: Milvus-Collection frisch anlegen ...", flush=True)
    if client.has_collection(MILVUS_COLLECTION):
        client.drop_collection(MILVUS_COLLECTION)
        print("  Alte Collection gedroppt.", flush=True)

    schema = client.create_schema(auto_id=True, enable_dynamic_field=False)
    schema.add_field(field_name="id", datatype=DataType.INT64, is_primary=True, auto_id=True)
    schema.add_field(field_name="embedding", datatype=DataType.FLOAT_VECTOR, dim=EMBED_DIM)
    schema.add_field(field_name="mongo_id", datatype=DataType.VARCHAR, max_length=24)
    schema.add_field(field_name="chunk_index", datatype=DataType.INT16)
    schema.add_field(field_name="artist", datatype=DataType.VARCHAR, max_length=256)
    schema.add_field(field_name="title", datatype=DataType.VARCHAR, max_length=512)
    schema.add_field(field_name="chunk_text", datatype=DataType.VARCHAR, max_length=6000)

    index_params = client.prepare_index_params()
    index_params.add_index(
        field_name="embedding",
        index_type="HNSW",
        metric_type="COSINE",
        params={"M": 16, "efConstruction": 200},
    )
    client.create_collection(collection_name=MILVUS_COLLECTION, schema=schema, index_params=index_params)

    # mmap sofort aktivieren (Feld + Index), damit die Collection auch bei Wachstum ladbar bleibt
    client.release_collection(collection_name=MILVUS_COLLECTION)
    client.alter_collection_field(collection_name=MILVUS_COLLECTION, field_name="embedding", field_params={"mmap.enabled": True})
    client.alter_collection_field(collection_name=MILVUS_COLLECTION, field_name="chunk_text", field_params={"mmap.enabled": True})
    client.alter_index_properties(collection_name=MILVUS_COLLECTION, index_name="embedding", properties={"mmap.enabled": True})
    client.load_collection(collection_name=MILVUS_COLLECTION)
    print("  Neue Collection mit mmap angelegt und geladen.", flush=True)


def import_capped(mongo_col, milvus_client):
    files = sorted(glob.glob(os.path.join(RESULTS_DIR, "genius_result_*.parquet")))[:MAX_FILES]
    print(f"3/3: Importiere {len(files)} Parquet-Dateien (gedeckelt auf {MAX_FILES}) ...", flush=True)

    total_songs = 0
    total_chunks = 0
    milvus_buffer = []

    def flush():
        nonlocal milvus_buffer
        if milvus_buffer:
            milvus_client.insert(collection_name=MILVUS_COLLECTION, data=milvus_buffer)
            milvus_buffer = []

    for fi, path in enumerate(files):
        try:
            df = pd.read_parquet(path)
        except Exception as e:
            print(f"  UEBERSPRINGE {os.path.basename(path)} (nicht lesbar: {e})", flush=True)
            continue

        for genius_id, group in df.groupby("genius_id"):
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
            total_songs += 1
            total_chunks += len(group)

        if (fi + 1) % 25 == 0:
            print(f"  ... {fi+1}/{len(files)} Dateien, {total_songs} Songs, {total_chunks} Chunks", flush=True)

    flush()
    print(f"Fertig: {total_songs} Songs, {total_chunks} Chunks importiert.", flush=True)


def main():
    mongo = MongoClient(MONGO_URI, serverSelectionTimeoutMS=10000)
    db = mongo[MONGO_DB]
    milvus = MilvusClient(uri=MILVUS_URI)

    clean_mongo(db)
    recreate_collection(milvus)
    import_capped(db[MONGO_COLLECTION], milvus)


if __name__ == "__main__":
    main()
