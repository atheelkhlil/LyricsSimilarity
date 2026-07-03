import os

import pandas as pd
from pymilvus import DataType, MilvusClient
from pymongo import MongoClient
from sentence_transformers import SentenceTransformer

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv")
MERGED_CSV = os.path.join(CSV_DIR, "merged.csv")

MONGO_URI = "mongodb://localhost:27017"
MONGO_DB = "lyric_similarity"
MONGO_COLLECTION = "songs"

MILVUS_URI = "http://localhost:19530"
MILVUS_COLLECTION = "lyric_chunks"

EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
CHUNK_SIZE_WORDS = 60
CHUNK_OVERLAP_WORDS = 20
READ_CHUNK_SIZE = 50_000
FLUSH_SIZE = 512

USE_COLUMNS = ["title", "Title", "artist_name", "Artist", "Lyric"]


def load_lyric_rows():
    rows = []
    for chunk in pd.read_csv(MERGED_CSV, usecols=USE_COLUMNS, chunksize=READ_CHUNK_SIZE, low_memory=False):
        chunk = chunk[chunk["Lyric"].notna()]
        if chunk.empty:
            continue
        title = chunk["title"].combine_first(chunk["Title"])
        artist_name = chunk["artist_name"].combine_first(chunk["Artist"])
        for t, a, lyric in zip(title, artist_name, chunk["Lyric"]):
            rows.append({"title": t, "artist_name": a, "lyric": lyric})
    return rows


MIN_CHUNK_WORDS = 15


def chunk_text(text, size=CHUNK_SIZE_WORDS, overlap=CHUNK_OVERLAP_WORDS, min_words=MIN_CHUNK_WORDS):
    words = text.split()
    if not words:
        return []
    step = size - overlap
    chunks = [" ".join(words[i : i + size]) for i in range(0, len(words), step)]
    if len(chunks) > 1:
        # Winzige Rest-Chunks (z.B. 1-5 Woerter durch die Fenster-Modulo-Rechnung) erzeugen
        # degenerierte Embeddings, die geometrisch unvorhersehbar "nah" an vielen Anfragen liegen
        # koennen. Nur droppen wenn es noch andere, laengere Chunks fuer den Song gibt.
        chunks = [c for c in chunks if len(c.split()) >= min_words]
    return chunks


def setup_milvus(embed_dim):
    client = MilvusClient(uri=MILVUS_URI)

    if client.has_collection(MILVUS_COLLECTION):
        client.drop_collection(MILVUS_COLLECTION)

    schema = client.create_schema(auto_id=True, enable_dynamic_field=False)
    schema.add_field(field_name="id", datatype=DataType.INT64, is_primary=True, auto_id=True)
    schema.add_field(field_name="embedding", datatype=DataType.FLOAT_VECTOR, dim=embed_dim)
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
    print(f"Milvus-Collection '{MILVUS_COLLECTION}' angelegt (dim={embed_dim}).")
    return client


def main():
    print("Lade Lyrics-Zeilen aus merged.csv ...")
    rows = load_lyric_rows()
    print(f"  {len(rows)} Songs mit Lyrics gefunden.")

    print(f"Lade Embedding-Modell '{EMBEDDING_MODEL}' ...")
    model = SentenceTransformer(EMBEDDING_MODEL)
    embed_dim = model.get_sentence_embedding_dimension()

    mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    songs_col = mongo_client[MONGO_DB][MONGO_COLLECTION]

    milvus_client = setup_milvus(embed_dim)

    buffer = []
    matched = 0
    unmatched = 0
    total_chunks = 0

    for i, row in enumerate(rows, start=1):
        doc = songs_col.find_one({"title": row["title"], "artist_name": row["artist_name"]})
        if doc is None:
            unmatched += 1
            continue

        chunks = chunk_text(row["lyric"])
        if not chunks:
            continue

        embeddings = model.encode(chunks, batch_size=32, show_progress_bar=False)
        mongo_id = str(doc["_id"])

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

        songs_col.update_one({"_id": doc["_id"]}, {"$set": {"lyric_embedded": True, "chunk_count": len(chunks)}})
        matched += 1
        total_chunks += len(chunks)

        if len(buffer) >= FLUSH_SIZE:
            milvus_client.insert(collection_name=MILVUS_COLLECTION, data=buffer)
            buffer = []

        if i % 200 == 0:
            print(f"  {i}/{len(rows)} verarbeitet, {matched} gematcht, {total_chunks} Chunks bisher ...")

    if buffer:
        milvus_client.insert(collection_name=MILVUS_COLLECTION, data=buffer)

    print(f"Fertig: {matched} Songs eingebettet, {unmatched} ohne Mongo-Treffer, {total_chunks} Chunks in Milvus.")


if __name__ == "__main__":
    main()
