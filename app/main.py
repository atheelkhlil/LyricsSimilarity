import os
import subprocess
import sys
import threading
from datetime import datetime, timezone

SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
sys.path.insert(0, os.path.abspath(SCRIPTS_DIR))

from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pymilvus import MilvusClient
from pymongo import MongoClient

from embed_lyrics_milvus import (  # noqa: E402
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
from query_similarity import SEARCH_LIMIT_PER_CHUNK, aggregate_hits, get_song_vectors  # noqa: E402

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

app = FastAPI(title="LyricsSimilarity API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
songs_col = mongo_client[MONGO_DB][MONGO_COLLECTION]
artists_col = mongo_client[MONGO_DB]["artists"]
milvus_client = MilvusClient(uri=MILVUS_URI)

_model = None


def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(EMBEDDING_MODEL)
    return _model


def serialize_song(doc):
    doc["id"] = str(doc.pop("_id"))
    return doc


def rank(best, top_k):
    ranked = sorted(best.items(), key=lambda kv: kv[1]["score"], reverse=True)[:top_k]
    return [{"mongo_id": mongo_id, **info} for mongo_id, info in ranked]


@app.get("/api/songs")
def search_songs(q: Optional[str] = None, artist: Optional[str] = None, limit: int = 20):
    # Nur Songs mit vorhandenem Lyric-Embedding sind fuer die Aehnlichkeitssuche relevant
    # (die anderen ~1 Mio. songs.csv-Zeilen ohne Lyrics wuerden sonst Autocomplete/Browse verrauschen).
    query = {"lyric_embedded": True}
    if q:
        query["title"] = {"$regex": q, "$options": "i"}
    if artist:
        query["artist_name"] = {"$regex": artist, "$options": "i"}
    docs = list(songs_col.find(query).limit(limit))
    return [serialize_song(d) for d in docs]


@app.get("/api/artists")
def list_artists():
    return list(artists_col.find({}, {"_id": 0}))


@app.get("/api/search")
def search_text(text: str, top_k: int = 10):
    model = get_model()
    chunks = chunk_text(text, size=CHUNK_SIZE_WORDS, overlap=CHUNK_OVERLAP_WORDS) or [text]
    vectors = [v.tolist() for v in model.encode(chunks, show_progress_bar=False)]

    results = milvus_client.search(
        collection_name=MILVUS_COLLECTION,
        data=vectors,
        limit=SEARCH_LIMIT_PER_CHUNK,
        output_fields=["mongo_id", "chunk_index", "artist", "title", "chunk_text"],
    )
    best = aggregate_hits(results)
    return rank(best, top_k)


_embedding_map_cache = None


def fetch_all_chunks():
    iterator = milvus_client.query_iterator(
        collection_name=MILVUS_COLLECTION,
        filter="chunk_index >= 0",
        output_fields=["embedding", "mongo_id", "chunk_index", "artist", "title"],
        batch_size=4000,
    )
    rows = []
    while True:
        batch = iterator.next()
        if not batch:
            break
        rows.extend(batch)
    iterator.close()
    return rows


def find_primary_genre(artist_name, artists_list):
    if not artist_name:
        return None
    lower = artist_name.lower()
    for a in artists_list:
        name = a["artist_name"].lower()
        if lower in name or name in lower:
            genres = a.get("genres") or []
            return genres[0] if genres else None
    return None


def collision_probability(labels):
    """P(zwei zufaellig gezogene Labels aus dieser Verteilung sind gleich) -- die Zufalls-Baseline."""
    import numpy as np

    labels = np.asarray(labels)
    if len(labels) == 0:
        return None
    _, counts = np.unique(labels, return_counts=True)
    n = counts.sum()
    return float(((counts / n) ** 2).sum())


def compute_purity(vectors, rows, genres_per_row, sample_size=2000, k=10, seed=42):
    import numpy as np

    n = len(rows)
    rng = np.random.default_rng(seed)
    sample_idx = rng.choice(n, size=min(sample_size, n), replace=False)

    norm = vectors / (np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9)
    mongo_ids = np.array([r["mongo_id"] for r in rows])
    artists = np.array([r["artist"] for r in rows])
    genres = np.array([g or "" for g in genres_per_row])

    genre_hits = genre_total = artist_hits = artist_total = 0
    batch = 200

    for start in range(0, len(sample_idx), batch):
        idx_batch = sample_idx[start : start + batch]
        sims = norm[idx_batch] @ norm.T
        for row_pos, i in enumerate(idx_batch):
            sim_row = sims[row_pos].copy()
            sim_row[mongo_ids == mongo_ids[i]] = -1  # eigene Song-Chunks ausschliessen
            top_k_idx = np.argpartition(-sim_row, k)[:k]

            artist_hits += int((artists[top_k_idx] == artists[i]).sum())
            artist_total += k

            if genres[i]:
                known = genres[top_k_idx] != ""
                genre_total += int(known.sum())
                genre_hits += int((genres[top_k_idx][known] == genres[i]).sum())

    genre_purity = (genre_hits / genre_total) if genre_total else None
    artist_purity = (artist_hits / artist_total) if artist_total else None

    # Zufalls-Baseline: wie oft waeren zwei zufaellig gezogene Chunks ueberhaupt gleich,
    # unabhaengig von Embeddings? Genre hat weniger, groebere Kategorien als Kuenstler,
    # daher ist ein direkter Vergleich der rohen Purity-Werte irrefuehrend -- erst
    # Purity/Baseline ("Lift") macht Genre- und Kuenstler-Aehnlichkeit fair vergleichbar.
    artist_baseline = collision_probability(artists)
    genre_baseline = collision_probability(genres[genres != ""])

    return {
        "genre_purity": genre_purity,
        "artist_purity": artist_purity,
        "genre_baseline": genre_baseline,
        "artist_baseline": artist_baseline,
        "genre_lift": (genre_purity / genre_baseline) if genre_purity and genre_baseline else None,
        "artist_lift": (artist_purity / artist_baseline) if artist_purity and artist_baseline else None,
        "sample_size": int(len(sample_idx)),
        "k": k,
    }


@app.get("/api/embedding-map")
def embedding_map():
    global _embedding_map_cache
    if _embedding_map_cache is None:
        import numpy as np
        from sklearn.decomposition import PCA
        from sklearn.manifold import TSNE

        rows = fetch_all_chunks()
        vectors = np.array([row["embedding"] for row in rows], dtype=np.float32)

        artists_list = list(artists_col.find({}, {"_id": 0}))
        genres_per_row = [find_primary_genre(row["artist"], artists_list) for row in rows]

        reduced = PCA(n_components=50, random_state=42).fit_transform(vectors)
        coords = TSNE(n_components=2, init="pca", random_state=42, perplexity=30).fit_transform(reduced)

        points = [
            {
                "x": float(coords[i][0]),
                "y": float(coords[i][1]),
                "mongo_id": rows[i]["mongo_id"],
                "artist": rows[i]["artist"],
                "title": rows[i]["title"],
                "genre": genres_per_row[i],
            }
            for i in range(len(rows))
        ]
        purity = compute_purity(vectors, rows, genres_per_row)
        _embedding_map_cache = {"points": points, **purity}
    return _embedding_map_cache


@app.get("/api/songs/{song_id}/similar")
def similar_to_song(song_id: str, top_k: int = 10):
    try:
        object_id = ObjectId(song_id)
    except InvalidId:
        raise HTTPException(status_code=400, detail="Ungueltige song_id")

    doc = songs_col.find_one({"_id": object_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="Song nicht gefunden")

    vectors = get_song_vectors(milvus_client, song_id)
    if not vectors:
        raise HTTPException(status_code=404, detail="Keine Lyric-Embeddings fuer diesen Song vorhanden")

    results = milvus_client.search(
        collection_name=MILVUS_COLLECTION,
        data=vectors,
        limit=SEARCH_LIMIT_PER_CHUNK,
        output_fields=["mongo_id", "chunk_index", "artist", "title", "chunk_text"],
    )
    best = aggregate_hits(results, exclude_mongo_id=song_id)
    return {"reference": serialize_song(doc), "similar": rank(best, top_k)}


PIPELINE_STEPS = [
    "merge_csv.py",
    "import_mongo.py",
    "embed_lyrics_milvus.py",
    "enrich_artists_musicbrainz.py",
    "import_genius_dataset.py",
]

pipeline_state = {
    "status": "idle",  # idle | running | success | failed | stopped
    "steps": [{"name": name, "status": "pending", "log": ""} for name in PIPELINE_STEPS],
    "started_at": None,
    "finished_at": None,
}
pipeline_lock = threading.Lock()
current_process = None
stop_requested = threading.Event()


def run_pipeline(selected_steps=None):
    global _embedding_map_cache, current_process

    selected = set(selected_steps) if selected_steps else set(PIPELINE_STEPS)

    stop_requested.clear()
    for step in pipeline_state["steps"]:
        step["status"] = "pending" if step["name"] in selected else "skipped"
        step["log"] = ""
    pipeline_state["status"] = "running"
    pipeline_state["started_at"] = datetime.now(timezone.utc).isoformat()
    pipeline_state["finished_at"] = None

    env = {**os.environ, "PYTHONUNBUFFERED": "1"}

    for i, script_name in enumerate(PIPELINE_STEPS):
        if script_name not in selected:
            continue

        if stop_requested.is_set():
            pipeline_state["steps"][i]["status"] = "cancelled"
            pipeline_state["status"] = "stopped"
            pipeline_state["finished_at"] = datetime.now(timezone.utc).isoformat()
            return

        pipeline_state["steps"][i]["status"] = "running"
        script_path = os.path.join(SCRIPTS_DIR, script_name)

        process = subprocess.Popen(
            [sys.executable, script_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
        )
        current_process = process
        log_lines = []
        for line in process.stdout:
            log_lines.append(line.rstrip())
            pipeline_state["steps"][i]["log"] = "\n".join(log_lines[-300:])
        process.wait()
        current_process = None

        if stop_requested.is_set():
            pipeline_state["steps"][i]["status"] = "cancelled"
            pipeline_state["status"] = "stopped"
            pipeline_state["finished_at"] = datetime.now(timezone.utc).isoformat()
            return

        if process.returncode != 0:
            pipeline_state["steps"][i]["status"] = "failed"
            pipeline_state["status"] = "failed"
            pipeline_state["finished_at"] = datetime.now(timezone.utc).isoformat()
            return

        pipeline_state["steps"][i]["status"] = "success"

    _embedding_map_cache = None  # naechster Aufruf berechnet mit den neuen Daten neu
    pipeline_state["status"] = "success"
    pipeline_state["finished_at"] = datetime.now(timezone.utc).isoformat()


@app.post("/api/pipeline/start")
def start_pipeline(steps: Optional[list[str]] = Body(default=None, embed=True)):
    if steps:
        unknown = set(steps) - set(PIPELINE_STEPS)
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unbekannte Schritte: {sorted(unknown)}")
    with pipeline_lock:
        if pipeline_state["status"] == "running":
            raise HTTPException(status_code=409, detail="Pipeline laeuft bereits")
        thread = threading.Thread(target=run_pipeline, args=(steps,), daemon=True)
        thread.start()
    return {"status": "started", "steps": steps or PIPELINE_STEPS}


@app.post("/api/pipeline/stop")
def stop_pipeline():
    if pipeline_state["status"] != "running":
        raise HTTPException(status_code=409, detail="Es laeuft gerade keine Pipeline")
    stop_requested.set()
    if current_process is not None:
        current_process.terminate()
    return {"status": "stopping"}


@app.get("/api/pipeline/status")
def get_pipeline_status():
    return pipeline_state


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
