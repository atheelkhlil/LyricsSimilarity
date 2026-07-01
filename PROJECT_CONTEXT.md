# LyricsSimilarity — Projekt-Kontext

Diese Datei dokumentiert den bisherigen Verlauf, die getroffenen Entscheidungen (und deren Begründungen)
und die offenen Punkte des Projekts. Ziel: eine neue Claude-Session (oder ein neues Gruppenmitglied)
soll hier den vollen Kontext bekommen, ohne den kompletten Chatverlauf lesen zu müssen.

> **Konvention für alle Claude-Sessions in diesem Projekt:**
> - **Am Anfang jeder Session diese Datei komplett lesen**, bevor mit der eigentlichen Aufgabe begonnen wird.
> - **Nach jeder wichtigen Entscheidung oder Änderung** (neue Architektur-Entscheidung, Kurskorrektur,
>   neues Skript/neue Pipeline-Stufe, geänderte Datenquelle, etc.) den entsprechenden Abschnitt hier
>   **sofort aktualisieren** — nicht erst am Ende der Session. Neue Punkte unter der passenden Überschrift
>   ergänzen (Abschnitt 4 für Pipeline-Stufen, Abschnitt 5 für sonstige Entscheidungen, Abschnitt 6 für
>   offene Punkte aktuell halten: Erledigtes raus, Neues rein).
> - Kleine, offensichtliche Implementierungsdetails (die aus dem Code selbst hervorgehen) gehören NICHT
>   hierher — nur Entscheidungen, Begründungen ("warum"), Kurskorrekturen und der aktuelle Stand offener
>   Punkte.

## 1. Hintergrund / Auftrag

Das Projekt ist die Abschlussaufgabe ("Aufgabe 12 — Ihr Lieblingsprojekt") eines Big-Data/NoSQL-Praktikums.
Vorgaben aus dem Aufgabenblatt:

- Mindestens **zwei NoSQL-Datenbanken** ODER **eine NoSQL-Datenbank + Kafka** müssen sinnvoll genutzt werden.
- Schwerpunkt: Big Data / NoSQL, idealerweise mit **heterogenen Daten**.
- Freie Themenwahl.
- Am Ende: 15-minütiger Vortrag vor der Gruppe, Folien vorher in Moodle hochladen.
- LLM-Nutzung ist erlaubt und erwünscht, muss aber deklariert werden (**wichtig für die Doku/den Vortrag**:
  dieses Projekt wurde mit Claude Code geplant und implementiert — das muss im Vortrag erwähnt werden).

**Unsere Entscheidung:** zwei NoSQL-Datenbanken (MongoDB + Milvus) statt Kafka-Variante. Kafka wurde bewusst
NICHT eingebaut, weil die Minimalanforderung mit den zwei NoSQL-DBs bereits erfüllt ist.

**Projektidee:** Ähnlichkeitssuche für Songtexte ("LyricsSimilarity"). Kombination aus:
- Song-Metadaten (Duration, Artist-Familiarity, Artist-Hotness) aus dem *Million Song Dataset*
- Songtexten von 21 bekannten Künstlern (Genius-Scrape, aus einem Kaggle-Datensatz)
- Vektor-Ähnlichkeitssuche über Sentence-Embeddings der Songtexte

## 2. Infrastruktur

`docker-compose.yml` im Projektroot startet:

| Service | Zweck | Port |
|---|---|---|
| `lyrics_mongo` | MongoDB — Song-/Künstler-Metadaten | 27017 |
| `lyrics_milvus` | Milvus — Vektor-Datenbank für Lyric-Embeddings | 19530, 9091 |
| `lyrics_etcd` | Milvus-Abhängigkeit (Metadaten-Store) | intern |
| `lyrics_minio` | Milvus-Abhängigkeit (Objekt-Storage) | 9000-9001 |

MongoDB-Datenbankname: `lyric_similarity`. Bisherige Collections: `songs`, `artists` (Lyrics selbst liegen
**nicht** in Mongo, sondern nur als Vektoren in Milvus, Collection `lyric_chunks`).

**Python-Umgebung:** Es gab ein Setup-Problem — VS Code nutzte standardmäßig einen anderen Python-Interpreter
(`AppData\Local\Python\bin\python.exe`, Python 3.14, python.org-Installation) als das Terminal
(Miniforge, Python 3.12), wodurch `ModuleNotFoundError: No module named 'pandas'` auftrat, obwohl pandas in
der Miniforge-Umgebung installiert war. Lösung: eigenes `.venv` im Projektroot angelegt, **auf Basis von
Miniforge-Python 3.12** (nicht 3.14), weil Pakete wie `torch`/`sentence-transformers` mit einer brandneuen
Python-Version eher Kompatibilitätsprobleme haben. `.venv` ist in `.gitignore` eingetragen. In VS Code muss
der Interpreter `.venv\Scripts\python.exe` ausgewählt werden (Strg+Shift+P → "Python: Select Interpreter").

## 3. Rohdaten

- `csv/songs.csv` — Export des Million Song Dataset (Metadaten von ca. 1.000.000 Songs). Spalten:
  `track_id, title, song_id, release, artist_id, artist_mbid, artist_name, duration, artist_familiarity,
  artist_hotttnesss, year, track_7digitalid, shs_perf, shs_work`. Cutoff-Zeitraum ca. 2010/2011 (wichtig für
  das Verständnis der späteren Join-Ergebnisse, siehe unten).
- `csv/<Kuenstlername>.csv` — 21 Dateien, eine pro Künstler (Ariana Grande, BTS, Beyoncé, Billie Eilish,
  Cardi B, Charlie Puth, Coldplay, Drake, Dua Lipa, Ed Sheeran, Eminem, Justin Bieber, Katy Perry, Khalid,
  Lady Gaga, Maroon 5, Nicki Minaj, Post Malone, Rihanna, Selena Gomez, Taylor Swift). Enthalten Songtexte
  (Spalte `Lyric`) plus `Artist, Title, Album, Year, Date`. **Schema-Eigenheit:** 20 der 21 Dateien haben eine
  führende unbenannte Index-Spalte (`,Artist,Title,Album,Year,Date,Lyric`), nur `ArianaGrande.csv` nicht
  (`Artist,Title,Album,Date,Lyric,Year`, andere Reihenfolge). Die Artist-Werte in den CSVs matchen nicht
  exakt die Dateinamen (z.B. "Beyoncé" vs. Dateiname "Beyonce", "Lady Gaga" vs. "LadyGaga").
- `csv/` und `json files/` sind komplett in `.gitignore` (Rohdaten werden nicht versioniert).

## 4. Pipeline — Stufen im Detail (chronologische Reihenfolge der Umsetzung)

### Stufe 1: `scripts/merge_csv.py` — CSV-Merge (Full Outer Join)

Liest `songs.csv` und alle 21 Künstler-CSVs, führt einen **Full Outer Join** aus und schreibt das Ergebnis
nach `csv/merged.csv` (alte Datei wird bei jedem Lauf zuerst gelöscht — idempotent, kein Mongo-Zugriff).

- **Join-Key-Entscheidung (wichtig, wurde einmal korrigiert):** Ursprünglich war nur `title`/`Title` als Key
  geplant. Das wurde verworfen, weil gleichnamige Songs unterschiedlicher Künstler (z.B. "Intro") sonst
  fälschlich zusammengeführt worden wären. **Aktueller Key: (artist_norm, title_norm)** — beide Felder
  normalisiert (lowercase, Akzente/Sonderzeichen per `unicodedata`-Trick entfernt, getrimmt).
- Die unbenannte Index-Spalte der Künstler-CSVs wird verworfen (`Unnamed:`-Spalten werden automatisch
  rausgefiltert — das löst nebenbei elegant auch das Schema-Problem der abweichenden Spaltenreihenfolge).
- Alle Original-Spalten aus beiden Quellen bleiben in `merged.csv` erhalten (auf expliziten Wunsch — "nimm
  alle Spalten"), plus eine zusätzliche `source_file`-Spalte (welche Künstler-CSV die Zeile geliefert hat).
- **Ergebnis:** 1.005.731 Zeilen gesamt. Davon 1.000.000 mit songs.csv-Metadaten, 6.177 mit Lyric-Text, aber
  nur **490 Zeilen mit echtem Treffer auf beiden Seiten**. Grund: songs.csv (Million Song Dataset) hat einen
  Cutoff um 2010/2011, viele Songs der 21 Künstler sind neuer (z.B. Ariana Grande hat 0 Treffer in songs.csv,
  da ihre Karriere erst 2013 begann). Das ist **kein Bug**, sondern korrektes Full-Outer-Join-Verhalten bei
  zwei zeitlich unterschiedlichen Datenquellen.

### Stufe 2: `scripts/import_mongo.py` — Metadaten-Import nach MongoDB

Liest `merged.csv` chunked (50.000 Zeilen/Chunk, um Speicher zu sparen — die riesige `Lyric`-Spalte wird
dabei über `usecols` gar nicht erst geladen) und importiert **nur ausgewählte Metadatenfelder** in die
Collection `lyric_similarity.songs`:

```
title, release, artist_name, duration, artist_familiarity, artist_hotttnesss, year, release_date
```

- **Explizite Nutzerentscheidung:** Lyrics-Text wird NICHT in MongoDB gespeichert, nur Metadaten. Das war
  eine bewusste Kurskorrektur (ursprünglich war eine Version mit Lyric-Text in Mongo geplant, dann verworfen).
- `title` und `artist_name` werden per `combine_first` aus beiden Quellspalten zusammengeführt (`title`/`Title`,
  `artist_name`/`Artist`) — je nachdem welche Seite einen Wert hat.
- `year` wird ebenso aus `year` (songs.csv) und `Year` (Künstler-CSV) zusammengeführt, **mit Sonderregel:
  `year == 0` wird als "unbekannt" behandelt** (bekannte Konvention im Million Song Dataset) und nicht als
  echtes Jahr importiert.
- `release_date` kommt ausschließlich aus der Künstler-CSV-Spalte `Date` (songs.csv hat nur Jahresgranularität).
  `year` und `release_date` sind bewusst unabhängige, jeweils optionale Felder — es ist normal und gewollt,
  dass nur eines von beiden (oder auch beide, oder keines) gefüllt ist.
- Collection wird bei jedem Lauf **gedroppt und neu aufgebaut** (idempotent, reproduzierbar).
- Indizes auf `artist_name` und `title` (für spätere Lookups, u.a. in Stufe 3/4 benötigt).
- **Ergebnis:** 1.005.731 Dokumente in `lyric_similarity.songs`.

### Stufe 3: `scripts/embed_lyrics_milvus.py` — Lyric-Embeddings nach Milvus

Für alle Songs mit vorhandenem Lyric-Text (aus `merged.csv`, ca. 6.177 Stück):

1. **Chunking:** feste Wortfenster, 120 Wörter pro Chunk, 20 Wörter Overlap (Fallback-Strategie, weil die
   Genius-Scrape-Lyrics keine verlässliche Interpunktion haben und eingestreute Section-Marker wie "pre",
   "hook" nicht zuverlässig als Trennzeichen nutzbar sind).
2. **Embedding-Modell:** `paraphrase-multilingual-MiniLM-L12-v2` (Dimension wird zur Laufzeit über
   `model.get_sentence_embedding_dimension()` abgefragt, nicht hart codiert). **Bewusst mehrsprachig gewählt**,
   weil BTS-Lyrics teilweise koreanisch sind — ein English-only-Modell hätte dort schlechte Embeddings erzeugt.
3. Für jeden Song wird per `title`+`artist_name` (identische Coalesce-Logik wie in Stufe 2) das passende
   MongoDB-Dokument gesucht, um die `_id` (ObjectId) als Referenz zu bekommen.
4. **Milvus-Collection `lyric_chunks`** (wird bei jedem Lauf neu angelegt): Felder `id` (auto-pk),
   `embedding` (FLOAT_VECTOR, dim=384), `mongo_id` (VARCHAR — die Rückreferenz zur MongoDB-ObjectId als
   String), `chunk_index` (INT16), `artist`, `title` (VARCHAR, denormalisiert für schnelle Anzeige ohne
   Mongo-Join). Index: HNSW, Metrik: COSINE.
5. Nach erfolgreichem Embedding wird das MongoDB-Dokument mit `lyric_embedded: true` und `chunk_count`
   markiert (Fortschritts-Tracking, falls der Lauf mal unterbrochen wird).
- **Ergebnis:** alle 6.177 Songs erfolgreich embedded (0 ohne Mongo-Treffer), **26.706 Chunks** in Milvus.

### Stufe 4: `scripts/query_similarity.py` — Ähnlichkeitssuche (CLI)

Zwei Suchmodi:

- **Song-basiert** (`--artist "..." --title "..."`): Song wird per Regex (case-insensitive) in MongoDB
  gesucht, dessen `mongo_id` ermittelt, dann werden **die schon gespeicherten Chunk-Vektoren direkt aus
  Milvus geholt** (`MilvusClient.query(filter='mongo_id == "..."')` — kein erneutes Embedding nötig!). Mit
  diesen Vektoren wird eine Ähnlichkeitssuche durchgeführt, Treffer mit derselben `mongo_id` (Selbst-Treffer)
  werden ausgeschlossen.
- **Freitext** (`--text "..."`): beliebiger Text wird direkt mit demselben Modell embedded.
- **Aggregation:** alle Treffer über alle Query-Chunks hinweg werden nach `mongo_id` gruppiert, pro Song der
  beste (höchste Cosine-)Score genommen, absteigend sortiert, Top-`k` ausgegeben.
- Metadaten für die Ausgabe werden aus MongoDB nachgeladen.
- **Windows-Encoding-Fix:** `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` am Skriptanfang,
  weil Windows-Konsolen standardmäßig `cp1252` nutzen und bei Sonderzeichen in Titeln/Künstlernamen sonst
  ein `UnicodeEncodeError` auftritt (ist in `enrich_artists_musicbrainz.py` aus demselben Grund ergänzt).
- **Getestet und funktioniert:** Beispiel `--artist "Ariana Grande" --title "7 rings"` liefert als
  Top-Treffer andere Versionen/Remixe/Medleys desselben Songs (Score ~0.93-0.98), danach thematisch ähnliche
  Songs anderer Künstler (Score ~0.7).

### Stufe 5: `scripts/enrich_artists_musicbrainz.py` — Genre-Anreicherung (heterogene Datenquelle)

Umsetzung des "heterogene Daten"-Kriteriums der Aufgabenstellung. Reichert die 21 Künstler mit Genre/Tag/Land
von der kostenlosen **MusicBrainz-API** an (kein API-Key nötig, aber Pflicht-`User-Agent`-Header und Rate-Limit
1 Request/Sekunde).

- **Scope bewusst auf die 21 relevanten Künstler begrenzt** (nicht alle Künstler aus songs.csv, das wären
  zehntausende und für das Projekt irrelevant, da nur diese 21 in der Similarity-Pipeline embedded wurden).
- **Zwei-Schritt-Lookup:** (1) Namenssuche `ws/2/artist/?query=artist:"NAME"` liefert `mbid` + Score,
  (2) Detail-Lookup `ws/2/artist/{mbid}?inc=genres+tags` liefert die tatsächlichen Genre-/Tag-Daten (zuverlässiger
  als sich auf Felder aus der Suchantwort zu verlassen). Bei Score < 90 wird `lookup_status: "ambiguous"`
  statt "found" gesetzt (Vorsicht bei mehrdeutigen Namen).
- **Eigene Collection `artists`** (nicht redundant in jedem der 1.005.731 Song-Dokumente) mit Feldern
  `artist_name, mbid, genres[], tags[], country, lookup_status, source`.
- **Ergebnis:** alle 21 Künstler mit Status "found" gefunden, z.B. Taylor Swift → Genres u.a.
  `country, country pop, folk pop, pop, singer-songwriter, synth-pop`, Land `US`; BTS → `k-pop, dance, pop`,
  Land `KR`; Coldplay → `alternative rock, britpop, rock`, Land `GB`.
- Warum nicht Spotify für Audio-Features (Tempo/Energy/Danceability) als Alternative: dieser Endpoint ist seit
  Ende 2024 für neue API-Zugänge gesperrt, deshalb verworfen.

## 5. Sonstige Entscheidungen / Diskussionen (ohne Code-Konsequenz)

- **Kafka wurde diskutiert, aber bewusst nicht umgesetzt** — siehe Abschnitt 1. Falls später doch gewünscht:
  Idee wäre gewesen, Stufe 2+3 als Producer/Consumer-Kette über Kafka-Topics zu entkoppeln
  (`songs.raw` → Metadaten-Consumer → `songs.with-lyrics` → Embedding-Consumer), um zusätzlich die
  "DB+Kafka"-Variante der Aufgabe zu demonstrieren. Nicht notwendig, da 2 NoSQL-DBs die Anforderung erfüllen.
- **Reddit-Trend-Daten wurden als zweite Idee für heterogene Daten besprochen**, aber (noch) nicht umgesetzt
  (Poller über `praw`, der Hot-Posts aus Musik-Subreddits holt und mit den 21 Künstlern abgleicht). Falls Zeit
  bleibt, wäre das eine gute Ergänzung für die "Live/Big-Data"-Erzählung im Vortrag.
- **UI-Diskussion:** Nutzer möchte explizit KEIN Streamlit ("soll schön sein"). Empfehlung war ein
  FastAPI-Backend (wrapt die bestehende `query_similarity`-Logik als REST-Endpoints) plus ein
  React+Vite+Tailwind-Frontend. Ideen für Features: Textsuche, Song-Ähnlichkeitssuche, 2D-Embedding-Karte
  (t-SNE/UMAP über die 26.706 Chunk-Vektoren, einfärben nach Künstler oder — jetzt möglich — nach Genre aus
  der neuen `artists`-Collection), Force-Directed-Graph ähnlicher Songs, Song-Detailseite.

## 6. Offene Punkte / To-Do

1. **UI ist noch nicht begonnen.** Entscheidung UI-Stack steht (FastAPI + React/Vite/Tailwind), aber noch
   nichts implementiert.
2. **Reddit-Anbindung** (optionale zweite heterogene Datenquelle) — nur besprochen, nicht umgesetzt.
3. **Genre-Nutzung in der Suche/Anzeige:** `artists`-Collection existiert, wird aber noch nirgends verknüpft
   (z.B. `query_similarity.py` könnte Genre mit ausgeben, UI könnte danach filtern).
4. **Vortrag (15 Min.) + Folien für Moodle** — noch nicht begonnen. LLM-Nutzung (Claude Code) muss laut
   Aufgabenstellung deklariert werden.
5. Kleinere offene Fragen, die nie explizit entschieden wurden: Deduplizierung von Mehrfachtreffern bei
   Full-Outer-Join-Duplikaten (aktuell: alle Kombinationen werden behalten, keine Deduplizierung); ob
   `merged.csv` irgendwann durch einen direkten Mongo-Aggregation-Ansatz ersetzt werden soll (aktuell bewusst
   nicht, siehe Begründung in Abschnitt 4/Stufe 1).

## 7. Reproduktions-Reihenfolge

Falls alles von Null neu aufgebaut werden muss (z.B. nach Datenänderung):

```
docker-compose up -d
.venv\Scripts\python.exe scripts\merge_csv.py
.venv\Scripts\python.exe scripts\import_mongo.py
.venv\Scripts\python.exe scripts\embed_lyrics_milvus.py
.venv\Scripts\python.exe scripts\enrich_artists_musicbrainz.py
.venv\Scripts\python.exe scripts\query_similarity.py --artist "..." --title "..."
```

Alle Skripte sind idempotent (droppen/überschreiben ihre jeweiligen Ziel-Collections/-Dateien bei jedem Lauf).
