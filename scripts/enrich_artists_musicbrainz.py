import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import requests
from pymongo import MongoClient

MONGO_URI = "mongodb://localhost:27017"
MONGO_DB = "lyric_similarity"
ARTISTS_COLLECTION = "artists"

MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2/artist/"
USER_AGENT = "LyricsSimilarity/1.0 ( f.butera@web.de )"
RATE_LIMIT_SECONDS = 1.1
MAX_RETRIES = 3
ARTIST_SCORE_THRESHOLD = 90

ARTIST_NAMES = [
    "Ariana Grande",
    "BTS",
    "Beyoncé",
    "Billie Eilish",
    "Cardi B",
    "Charlie Puth",
    "Coldplay",
    "Drake",
    "Dua Lipa",
    "Ed Sheeran",
    "Eminem",
    "Justin Bieber",
    "Katy Perry",
    "Khalid",
    "Lady Gaga",
    "Maroon 5",
    "Nicki Minaj",
    "Post Malone",
    "Rihanna",
    "Selena Gomez",
    "Taylor Swift",
]


def _get_json(url, params):
    headers = {"User-Agent": USER_AGENT}
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=10)
        except requests.exceptions.RequestException as e:
            wait = RATE_LIMIT_SECONDS * attempt * 2
            print(f"    Netzwerkfehler ({e.__class__.__name__}), warte {wait:.1f}s (Versuch {attempt}) ...")
            time.sleep(wait)
            continue
        if response.status_code == 503:
            wait = RATE_LIMIT_SECONDS * attempt * 2
            print(f"    Rate-Limit getroffen, warte {wait:.1f}s (Versuch {attempt}) ...")
            time.sleep(wait)
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError(f"MusicBrainz-Anfrage an {url} nach {MAX_RETRIES} Versuchen fehlgeschlagen.")


def search_artist(name):
    data = _get_json(MUSICBRAINZ_BASE, {"query": f'artist:"{name}"', "fmt": "json", "limit": 5})
    candidates = data.get("artists", [])
    if not candidates:
        return None, 0
    best = candidates[0]
    return best.get("id"), int(best.get("score", 0))


def lookup_artist_details(mbid):
    data = _get_json(f"{MUSICBRAINZ_BASE}{mbid}", {"fmt": "json", "inc": "genres+tags"})
    genres = [g["name"] for g in data.get("genres", [])]
    tags = [t["name"] for t in data.get("tags", [])]
    return genres, tags, data.get("country")


def build_artist_doc(name):
    mbid, score = search_artist(name)
    time.sleep(RATE_LIMIT_SECONDS)

    if mbid is None:
        return {
            "artist_name": name,
            "mbid": None,
            "genres": [],
            "tags": [],
            "country": None,
            "lookup_status": "not_found",
            "source": "musicbrainz",
        }

    genres, tags, country = lookup_artist_details(mbid)
    time.sleep(RATE_LIMIT_SECONDS)

    return {
        "artist_name": name,
        "mbid": mbid,
        "genres": genres,
        "tags": tags,
        "country": country,
        "lookup_status": "found" if score >= ARTIST_SCORE_THRESHOLD else "ambiguous",
        "source": "musicbrainz",
    }


def main():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    collection = client[MONGO_DB][ARTISTS_COLLECTION]

    for i, name in enumerate(ARTIST_NAMES, start=1):
        print(f"[{i}/{len(ARTIST_NAMES)}] '{name}' ...")
        doc = build_artist_doc(name)
        collection.update_one({"artist_name": name}, {"$set": doc}, upsert=True)
        print(f"  -> status={doc['lookup_status']} genres={doc['genres']} country={doc['country']}")

    print(f"Fertig: {len(ARTIST_NAMES)} Kuenstler in {MONGO_DB}.{ARTISTS_COLLECTION}.")


if __name__ == "__main__":
    main()
