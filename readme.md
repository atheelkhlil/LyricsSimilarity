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

## Mehr Lyrics über Kaggle-GPU (kostenlos)

Zusätzlich zu den 21 Künstler-CSVs kann Lyrics-Material aus dem Kaggle-Dataset
[`carlosgdcj/genius-song-lyrics-with-language-information`](https://www.kaggle.com/datasets/carlosgdcj/genius-song-lyrics-with-language-information)
(9GB, ~5,1 Mio. Songs) importiert werden — per kostenloser Kaggle-GPU, nicht auf der eigenen Maschine.
Details/Architektur: [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md), Stufe 11.

**Einmaliges Setup:**
1. `song_lyrics.csv` von Kaggle herunterladen und nach `csv/song_lyrics.csv` legen (per `kagglehub` oder manuell).
2. Kaggle-API-Zugang einrichten: kaggle.com → Settings → API → "Create New Token" (bzw. bei neueren,
   scope-begrenzten Tokens: Token-Wert kopieren). Datei `~/.kaggle/access_token` anlegen mit **nur dem
   rohen Token** als Inhalt (keine JSON-Struktur — das unterscheidet sich vom klassischen `kaggle.json`).
   Account muss für GPU/Internet in Kernels telefonverifiziert sein (kaggle.com/settings).

**Ablauf** (auch als Schritte im Pipeline-Tab der Web-UI verfügbar):
```
.venv\Scripts\python.exe scripts\kaggle_start_run.py      # exportiert Sync-Dateien, startet GPU-Lauf auf Kaggle
# ... warten (läuft unabhängig auf Kaggles Servern, Rechner kann in der Zwischenzeit aus sein) ...
.venv\Scripts\python.exe scripts\kaggle_fetch_results.py  # holt Ergebnisse ab, sobald fertig; bei "läuft noch" einfach später erneut ausführen
```
Verarbeitet zuerst Genius-Songs, die zu bestehenden MSD-Songs ohne Lyrics passen, danach (bei genug Zeit
im selben Lauf oder in einem weiteren Durchlauf) zusätzliche neue Songs. Bereits verarbeitete Songs werden
bei erneuten Läufen automatisch übersprungen.
