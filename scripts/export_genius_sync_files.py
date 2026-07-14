import os
import unicodedata

import pandas as pd
from pymongo import MongoClient

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv")
SYNC_DIR = os.path.join(CSV_DIR, "genius_sync")

MONGO_URI = "mongodb://localhost:27017"
MONGO_DB = "lyric_similarity"
MONGO_COLLECTION = "songs"
PROGRESS_COLLECTION = "genius_import_progress"

MSD_KEYS_FILE = os.path.join(SYNC_DIR, "msd_keys_pending.parquet")
PROCESSED_IDS_FILE = os.path.join(SYNC_DIR, "processed_genius_ids.parquet")
EXISTING_KEYS_FILE = os.path.join(SYNC_DIR, "existing_keys.parquet")


def normalize_str(s):
    if s is None:
        return ""
    nfkd = unicodedata.normalize("NFKD", str(s))
    ascii_str = nfkd.encode("ascii", "ignore").decode("ascii")
    return ascii_str.strip().lower()


def main():
    os.makedirs(SYNC_DIR, exist_ok=True)

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    db = client[MONGO_DB]
    songs_col = db[MONGO_COLLECTION]
    progress_col = db[PROGRESS_COLLECTION]

    print("Exportiere MSD-Songs ohne Lyrics ...")
    pending = list(
        songs_col.find(
            {
                "lyric_embedded": {"$ne": True},
                "artist_name": {"$nin": [None, ""]},
                "title": {"$nin": [None, ""]},
            },
            {"_id": 1, "artist_name": 1, "title": 1},
        )
    )
    rows = [
        {
            "mongo_id": str(doc["_id"]),
            "artist_norm": normalize_str(doc["artist_name"]),
            "title_norm": normalize_str(doc["title"]),
        }
        for doc in pending
    ]
    keys_df = pd.DataFrame(rows, columns=["mongo_id", "artist_norm", "title_norm"])
    keys_df.to_parquet(MSD_KEYS_FILE, index=False)
    print(f"  {len(keys_df)} MSD-Songs ohne Lyrics -> {MSD_KEYS_FILE}")

    print("Exportiere bereits verarbeitete Genius-IDs ...")
    processed_ids = [doc["_id"] for doc in progress_col.find({}, {"_id": 1})]
    ids_df = pd.DataFrame({"genius_id": processed_ids})
    ids_df.to_parquet(PROCESSED_IDS_FILE, index=False)
    print(f"  {len(ids_df)} bereits verarbeitete Genius-Zeilen -> {PROCESSED_IDS_FILE}")

    print("Exportiere Keys bereits vorhandener Lyrics (Original-21-Kuenstler-Korpus) fuer Dedup ...")
    existing = list(
        songs_col.find(
            {
                "lyric_embedded": True,
                "source": {"$nin": ["genius_dataset", "genius_dataset_matched"]},
                "artist_name": {"$nin": [None, ""]},
                "title": {"$nin": [None, ""]},
            },
            {"artist_name": 1, "title": 1},
        )
    )
    existing_rows = [
        {"artist_norm": normalize_str(doc["artist_name"]), "title_norm": normalize_str(doc["title"])}
        for doc in existing
    ]
    existing_df = pd.DataFrame(existing_rows, columns=["artist_norm", "title_norm"]).drop_duplicates()
    existing_df.to_parquet(EXISTING_KEYS_FILE, index=False)
    print(f"  {len(existing_df)} bereits vorhandene Songs (Original-Korpus) -> {EXISTING_KEYS_FILE}")

    print("Fertig.")


if __name__ == "__main__":
    main()
