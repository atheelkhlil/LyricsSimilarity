"""Baut die Vektoren des urspruenglichen 21-Kuenstler-Korpus (merged.csv) neu auf und fuegt sie
IN DIE BESTEHENDE Milvus-Collection ein (kein drop_collection wie im normalen
embed_lyrics_milvus.py). Noetig, weil der Notfall-Rebuild der Collection (Duplikat-Krise) diese
5.983 Songs komplett aus Milvus entfernt hat, obwohl MongoDB sie weiterhin als
lyric_embedded=True fuehrt (Bug-Symptom: "Goodbyes" von Post Malone u.a. nicht mehr auffindbar).

Ueberspringt Songs, die (per mongo_id) schon Zeilen in Milvus haben -- idempotent bei Wiederholung.
"""

import sys

from pymilvus import MilvusClient
from pymongo import MongoClient

from embed_lyrics_milvus import (
    FLUSH_SIZE,
    MILVUS_COLLECTION,
    MILVUS_URI,
    MONGO_COLLECTION,
    MONGO_DB,
    MONGO_URI,
    chunk_text,
    load_lyric_rows,
)
from sentence_transformers import SentenceTransformer

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXISTENCE_CHECK_BATCH = 200


def find_already_embedded(milvus_client, mongo_ids):
    already = set()
    ids = list(mongo_ids)
    for i in range(0, len(ids), EXISTENCE_CHECK_BATCH):
        batch = ids[i : i + EXISTENCE_CHECK_BATCH]
        quoted = ", ".join(f'"{mid}"' for mid in batch)
        rows = milvus_client.query(
            collection_name=MILVUS_COLLECTION,
            filter=f"mongo_id in [{quoted}]",
            output_fields=["mongo_id"],
        )
        already.update(r["mongo_id"] for r in rows)
        if (i // EXISTENCE_CHECK_BATCH) % 5 == 0:
            print(f"  Existenz-Check {i}/{len(ids)} ...", flush=True)
    return already


def main():
    print("Lade Lyrics-Zeilen aus merged.csv ...")
    rows = load_lyric_rows()
    print(f"  {len(rows)} Songs mit Lyrics in merged.csv gefunden.")

    mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    songs_col = mongo_client[MONGO_DB][MONGO_COLLECTION]

    print("Matche gegen MongoDB ...")
    matched_rows = []
    for row in rows:
        doc = songs_col.find_one({"title": row["title"], "artist_name": row["artist_name"]})
        if doc is not None:
            matched_rows.append((doc["_id"], row))
    print(f"  {len(matched_rows)} von {len(rows)} gegen MongoDB gematcht.")

    milvus_client = MilvusClient(uri=MILVUS_URI, timeout=30)
    print("Pruefe, welche davon schon Vektoren in Milvus haben ...")
    already = find_already_embedded(milvus_client, (str(doc_id) for doc_id, _ in matched_rows))
    todo = [(doc_id, row) for doc_id, row in matched_rows if str(doc_id) not in already]
    print(f"  {len(already)} bereits vorhanden, {len(todo)} muessen neu eingebettet werden.")

    if not todo:
        print("Nichts zu tun. Fertig.")
        return

    print("Lade Embedding-Modell ...")
    model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")

    buffer = []
    embedded = 0
    total_chunks = 0
    for i, (doc_id, row) in enumerate(todo, start=1):
        chunks = chunk_text(row["lyric"])
        if not chunks:
            continue

        embeddings = model.encode(chunks, batch_size=32, show_progress_bar=False)
        mongo_id = str(doc_id)

        for idx, (chunk_txt, vector) in enumerate(zip(chunks, embeddings)):
            buffer.append(
                {
                    "embedding": vector.tolist(),
                    "mongo_id": mongo_id,
                    "chunk_index": idx,
                    "artist": str(row["artist_name"])[:256],
                    "title": str(row["title"])[:512],
                    "chunk_text": chunk_txt[:3000],
                }
            )

        songs_col.update_one({"_id": doc_id}, {"$set": {"lyric_embedded": True, "chunk_count": len(chunks)}})
        embedded += 1
        total_chunks += len(chunks)

        if len(buffer) >= FLUSH_SIZE:
            milvus_client.insert(collection_name=MILVUS_COLLECTION, data=buffer)
            buffer = []

        if i % 200 == 0:
            print(f"  {i}/{len(todo)} verarbeitet, {embedded} eingebettet, {total_chunks} Chunks bisher ...", flush=True)

    if buffer:
        milvus_client.insert(collection_name=MILVUS_COLLECTION, data=buffer)

    print(f"Fertig: {embedded} Songs neu eingebettet, {total_chunks} neue Chunks in Milvus.")


if __name__ == "__main__":
    main()
