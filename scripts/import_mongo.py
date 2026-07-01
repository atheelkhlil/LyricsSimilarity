import os

import pandas as pd
from pymongo import MongoClient

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv")
MERGED_CSV = os.path.join(CSV_DIR, "merged.csv")

MONGO_URI = "mongodb://localhost:27017"
MONGO_DB = "lyric_similarity"
MONGO_COLLECTION = "songs"

CHUNK_SIZE = 50_000
USE_COLUMNS = [
    "title",
    "Title",
    "release",
    "artist_name",
    "Artist",
    "duration",
    "artist_familiarity",
    "artist_hotttnesss",
    "year",
    "Year",
    "Date",
]


def build_records(chunk):
    title = chunk["title"].combine_first(chunk["Title"])
    artist_name = chunk["artist_name"].combine_first(chunk["Artist"])

    year = chunk["year"].where(chunk["year"] != 0)
    year = year.combine_first(chunk["Year"])

    out = pd.DataFrame(
        {
            "title": title,
            "release": chunk["release"],
            "artist_name": artist_name,
            "duration": chunk["duration"],
            "artist_familiarity": chunk["artist_familiarity"],
            "artist_hotttnesss": chunk["artist_hotttnesss"],
            "year": year,
            "release_date": chunk["Date"],
        }
    )
    out = out.astype(object).where(pd.notna(out), None)
    return out.to_dict("records")


def main():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    db = client[MONGO_DB]
    collection = db[MONGO_COLLECTION]

    collection.drop()
    print(f"Collection '{MONGO_COLLECTION}' geleert/neu angelegt.")

    total_inserted = 0
    for chunk in pd.read_csv(MERGED_CSV, usecols=USE_COLUMNS, chunksize=CHUNK_SIZE, low_memory=False):
        records = build_records(chunk)
        if records:
            collection.insert_many(records, ordered=False)
            total_inserted += len(records)
        print(f"  {total_inserted} Dokumente importiert ...")

    collection.create_index("artist_name")
    collection.create_index("title")
    print(f"Fertig: {total_inserted} Dokumente in {MONGO_DB}.{MONGO_COLLECTION}.")


if __name__ == "__main__":
    main()
