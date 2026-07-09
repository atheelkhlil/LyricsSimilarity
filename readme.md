# LyricsSimilarity

Ähnlichkeitssuche für Songtexte auf Basis von Sentence-Embeddings, kombiniert mit Song-Metadaten aus dem
Million Song Dataset. MongoDB speichert Metadaten, Milvus speichert die Lyric-Embeddings.

Ausführlicher Projekt-Hintergrund, alle Entscheidungen und offene Punkte: siehe [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md).

## Voraussetzungen

- Docker Desktop (für MongoDB, Milvus, etcd, minio)
- Python 3.12 (neuere Versionen wie 3.14 können mit `torch`/`sentence-transformers` Probleme machen)

## Einmaliges Setup

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt      # Windows
# bzw. .venv/bin/python -m pip install -r requirements.txt        # macOS/Linux
```

## Projekt starten

Ein Befehl startet den kompletten Stack (Docker-Container + Server):

```
.venv\Scripts\python.exe start.py      # Windows
.venv/bin/python start.py              # macOS/Linux
```

Das startet Docker (Mongo/Milvus/etcd/minio), wartet bis Milvus bereit ist, und startet danach den
FastAPI-Server. Danach im Browser öffnen: **http://127.0.0.1:8000**

Mit `Strg+C` beenden stoppt den Server; die Docker-Container laufen weiter im Hintergrund (mit
`docker-compose down` stoppen, falls gewünscht — die Daten bleiben dabei erhalten).

## Daten komplett neu aufbauen

Nur nötig, wenn sich die Rohdaten ändern oder die Docker-Volumes gelöscht wurden. Reihenfolge und Details
dazu stehen in [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md), Abschnitt "Reproduktions-Reihenfolge".
