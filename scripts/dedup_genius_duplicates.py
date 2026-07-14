"""Bereinigt die Duplikate, die durch den versehentlichen Doppel-Import des Scheduled Tasks
(kaggle_fetch_results.py) waehrend der Docker/Milvus-Wartung entstanden sind: 194.255 doppelte
MongoDB-Dokumente mit source=genius_dataset (501.097 Dokumente, aber nur 306.842 eindeutige
genius_id). Behaelt pro genius_id die aelteste (zuerst importierte) Kopie, loescht den Rest --
sowohl in MongoDB als auch die zugehoerigen Chunks in Milvus.
"""

import sys

from pymilvus import MilvusClient
from pymongo import MongoClient

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MONGO_URI = "mongodb://localhost:27017"
MONGO_DB = "lyric_similarity"
MILVUS_URI = "http://localhost:19530"
MILVUS_COLLECTION = "lyric_chunks"

DELETE_BATCH = 500


def main():
    mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    songs_col = mongo_client[MONGO_DB]["songs"]

    print("Suche Duplikat-Gruppen (source=genius_dataset, gleiche genius_id) ...", flush=True)
    pipeline = [
        {"$match": {"source": "genius_dataset"}},
        {"$group": {"_id": "$genius_id", "ids": {"$push": "$_id"}, "count": {"$sum": 1}}},
        {"$match": {"count": {"$gt": 1}}},
    ]
    groups = list(songs_col.aggregate(pipeline, allowDiskUse=True))
    print(f"  {len(groups)} genius_ids mit Duplikaten gefunden.", flush=True)

    to_delete = []
    for g in groups:
        ids = sorted(g["ids"])  # kleinste ObjectId = zuerst erzeugt = behalten
        to_delete.extend(ids[1:])
    print(f"  {len(to_delete)} doppelte Mongo-Dokumente zum Loeschen markiert.", flush=True)

    if not to_delete:
        print("Keine Duplikate gefunden. Fertig.")
        return

    milvus_client = MilvusClient(uri=MILVUS_URI, timeout=30)
    mongo_ids_to_delete = [str(i) for i in to_delete]

    print("Loesche zugehoerige Milvus-Chunks (batchweise) ...", flush=True)
    for i in range(0, len(mongo_ids_to_delete), DELETE_BATCH):
        batch = mongo_ids_to_delete[i : i + DELETE_BATCH]
        quoted = ", ".join(f'"{m}"' for m in batch)
        milvus_client.delete(collection_name=MILVUS_COLLECTION, filter=f"mongo_id in [{quoted}]")
        if (i // DELETE_BATCH) % 10 == 0:
            print(f"  {i}/{len(mongo_ids_to_delete)} Mongo-IDs Milvus-seitig bearbeitet ...", flush=True)

    print("Loesche doppelte MongoDB-Dokumente ...", flush=True)
    result = songs_col.delete_many({"_id": {"$in": to_delete}})

    print(
        f"Fertig: {result.deleted_count} Mongo-Duplikate geloescht, "
        f"Milvus-Deletes fuer {len(mongo_ids_to_delete)} mongo_ids ausgefuehrt."
    )


if __name__ == "__main__":
    main()
