import argparse
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from pymilvus import MilvusClient
from pymongo import MongoClient

from embed_lyrics_milvus import (
    CHUNK_OVERLAP_WORDS,
    CHUNK_SIZE_WORDS,
    EMBEDDING_MODEL,
    MILVUS_COLLECTION,
    MILVUS_URI,
    MONGO_COLLECTION,
    MONGO_DB,
    MONGO_URI,
    chunk_text,
)

SEARCH_LIMIT_PER_CHUNK = 50


def find_song(songs_col, artist, title):
    return songs_col.find_one(
        {
            "artist_name": {"$regex": f"^{artist}$", "$options": "i"},
            "title": {"$regex": f"^{title}$", "$options": "i"},
        }
    )


def get_song_vectors(milvus_client, mongo_id):
    rows = milvus_client.query(
        collection_name=MILVUS_COLLECTION,
        filter=f'mongo_id == "{mongo_id}"',
        output_fields=["embedding"],
    )
    return [row["embedding"] for row in rows]


def aggregate_hits(search_results, exclude_mongo_id=None):
    best = {}
    for hits in search_results:
        for hit in hits:
            entity = hit["entity"]
            mongo_id = entity["mongo_id"]
            if exclude_mongo_id and mongo_id == exclude_mongo_id:
                continue
            score = hit["distance"]
            if mongo_id not in best or score > best[mongo_id]["score"]:
                best[mongo_id] = {
                    "score": score,
                    "artist": entity["artist"],
                    "title": entity["title"],
                    "chunk_text": entity.get("chunk_text"),
                }
    return best


def print_ranking(best, top_k):
    ranked = sorted(best.items(), key=lambda kv: kv[1]["score"], reverse=True)[:top_k]
    print(f"{'Rang':<5}{'Kuenstler':<30}{'Titel':<40}{'Score':>8}")
    for rank, (_, info) in enumerate(ranked, start=1):
        print(f"{rank:<5}{info['artist'][:29]:<30}{info['title'][:39]:<40}{info['score']:>8.4f}")


def main():
    parser = argparse.ArgumentParser(description="Findet aehnliche Songs ueber Lyric-Embeddings")
    parser.add_argument("--artist")
    parser.add_argument("--title")
    parser.add_argument("--text")
    parser.add_argument("--top-k", type=int, default=10)
    args = parser.parse_args()

    if args.text is None and (not args.artist or not args.title):
        parser.error("Entweder --text ODER beide --artist und --title angeben.")

    mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    songs_col = mongo_client[MONGO_DB][MONGO_COLLECTION]
    milvus_client = MilvusClient(uri=MILVUS_URI)

    exclude_mongo_id = None

    if args.text is not None:
        print("Embedde Freitext-Query ...")
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(EMBEDDING_MODEL)
        chunks = chunk_text(args.text, size=CHUNK_SIZE_WORDS, overlap=CHUNK_OVERLAP_WORDS) or [args.text]
        vectors = [v.tolist() for v in model.encode(chunks, show_progress_bar=False)]
    else:
        doc = find_song(songs_col, args.artist, args.title)
        if doc is None:
            print(f"Kein Song gefunden fuer Artist='{args.artist}' Title='{args.title}'.")
            sys.exit(1)
        exclude_mongo_id = str(doc["_id"])
        vectors = get_song_vectors(milvus_client, exclude_mongo_id)
        if not vectors:
            print(f"Song gefunden, aber keine Lyric-Chunks in Milvus vorhanden (mongo_id={exclude_mongo_id}).")
            sys.exit(1)
        print(f"Referenzsong: {doc['artist_name']} - {doc['title']} ({len(vectors)} Chunks)")

    results = milvus_client.search(
        collection_name=MILVUS_COLLECTION,
        data=vectors,
        limit=SEARCH_LIMIT_PER_CHUNK,
        output_fields=["mongo_id", "chunk_index", "artist", "title", "chunk_text"],
    )

    best = aggregate_hits(results, exclude_mongo_id=exclude_mongo_id)
    if not best:
        print("Keine aehnlichen Songs gefunden.")
        return

    print_ranking(best, args.top_k)


if __name__ == "__main__":
    main()
