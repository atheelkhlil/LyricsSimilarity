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

### Stufe 6: `app/main.py` + `app/static/index.html` — Web-UI

FastAPI-Backend plus eine einzelne HTML-Datei als Frontend (Tailwind per CDN, Vanilla JS, **kein**
Node/Vite-Build-Setup — bewusste Kurskorrektur gegenüber der ursprünglich besprochenen
React+Vite+Tailwind-Idee, weil das für den Zeitrahmen des Praktikums unnötig viel Tooling-Overhead bedeutet
hätte und ein einfaches HTML/JS/Tailwind-CDN-Setup optisch genauso "schön" wirkt).

- **Neue Abhängigkeiten:** `fastapi`, `uvicorn` (in `requirements.txt` ergänzt, im `.venv` installiert).
- Backend importiert die bestehende Logik direkt aus `scripts/embed_lyrics_milvus.py` und
  `scripts/query_similarity.py` (kein Code-Duplikat) — dafür wird `scripts/` zur Laufzeit auf `sys.path`
  gesetzt (`app/main.py`, oben im File). Das Embedding-Modell wird beim ersten `/api/search`-Aufruf einmal
  geladen und danach im Prozess wiederverwendet (Singleton via Modul-globaler `_model`), nicht wie im
  CLI-Skript bei jedem Aufruf neu geladen.
- **Endpoints:** `GET /api/songs?q=&artist=` (Song-Suche/Autocomplete, s.u. Filter), `GET /api/artists` (die
  21 Künstler inkl. Genres/Land aus Stufe 5), `GET /api/search?text=&top_k=` (Freitext-Ähnlichkeitssuche),
  `GET /api/songs/{song_id}/similar?top_k=` (Song-basierte Ähnlichkeitssuche, holt die gespeicherten
  Chunk-Vektoren direkt aus Milvus, kein Re-Embedding), `GET /api/embedding-map` (2D-t-SNE-Projektion aller
  26.706 Chunk-Vektoren, s.u.).

- **Redesign (Kurskorrektur):** die erste UI-Version (zwei Tabs, manueller Freitext/Song-Vergleich-Umschalter)
  wurde vom Nutzer als "low functionality und nicht intuitiv" abgelehnt. Kompletter Rebuild mit:
  - **Eine Suchleiste statt Modus-Umschalter**: Autocomplete-Dropdown beim Tippen (Song ausgewählt →
    Song-Ähnlichkeitssuche), Enter ohne Auswahl → Freitext-Lyric-Suche. Kein manuelles Umschalten mehr.
  - **Genre-Filter-Chips** (Top-14 nach Häufigkeit über die `artists`-Collection) filtern die aktuell
    angezeigten Ergebnisse client-seitig.
  - **Künstler-Chips/-Karten sind klickbar** → Browse-Modus (`/api/songs?artist=...`), zeigt alle Songs
    dieses Künstlers.
  - **Song-Detail-Modal** statt Sackgasse: Klick auf eine Karte öffnet ein Modal mit voller Metadaten-Anzeige
    + einer eigenen "Ähnliche Songs"-Liste, deren Einträge wiederum anklickbar sind (Ketten-Navigation durch
    den Ähnlichkeitsraum).
  - **Neuer Tab "Karte"**: Plotly-Scatterplot (per CDN, `scattergl` wegen 26.706 Punkten) der t-SNE-Projektion,
    farblich nach Künstler gruppiert, lazy geladen beim ersten Öffnen des Tabs.
  - Kein Node/Vite — weiterhin reines HTML/JS + Tailwind-CDN, wie in der vorherigen Iteration entschieden.

- **Zwei echte Bugs beim Testen gefunden und gefixt (nicht nur Kosmetik):**
  1. `GET /api/songs?artist=Drake` matchte ursprünglich gegen **alle** 1.005.731 Mongo-Dokumente (auch die
     reinen songs.csv-Metadaten-Zeilen ohne Lyrics), lieferte dadurch Rauschen wie "Gabrielle Drake" oder
     "Hamid Drake" aus unabhängigen Klassik/Jazz-Alben. Fix: `search_songs()` filtert jetzt zusätzlich immer
     auf `lyric_embedded: True` — das schränkt korrekt auf die 6.177 relevanten Songs ein, für die die
     Ähnlichkeitssuche überhaupt Daten hat (behebt nebenbei auch einen zweiten Bug: Autocomplete konnte vorher
     Songs ohne Embeddings vorschlagen, was beim Anklicken zu einem 404 in `/similar` geführt hätte).
  2. `/api/embedding-map`: `milvus_client.query()` mit `offset`/`limit`-Pagination schlägt bei Milvus mit
     `invalid max query result window, (offset+limit) should be in range [1, 16384]` fehl, sobald man über
     16.384 Zeilen hinaus paginieren will (wir haben 26.706 Chunks) — das Fenster ist eine feste
     Server-Grenze, nicht konfigurierbar über simple offset-Schleifen. Fix: `milvus_client.query_iterator()`
     verwenden (dafür gedacht, umgeht das Fenster-Limit). Ergebnis geprüft: exakt 26.706 Punkte, keine
     Duplikate/fehlende Zeilen. Berechnung (PCA→50 Dim, dann t-SNE→2D) dauert beim ersten Aufruf ca. 2 Minuten,
     wird danach im Prozessspeicher gecacht (`_embedding_map_cache`, Folgeaufrufe < 1s).
- **XSS-Absicherung nachgezogen:** die erste Frontend-Version hat Song-Titel/Künstlernamen/Fehlermeldungen
  ungeschützt per Template-Literal in `innerHTML` eingefügt (klassisches Self-XSS-Muster, z.B. über einen
  Songtitel mit `<`/`>` oder die Freitext-Sucheingabe). Ergänzt: `esc()`-Hilfsfunktion (HTML-Escaping), auf
  alle dynamischen Werte angewendet, die in `innerHTML` landen. Werte, die nur per `textContent` gesetzt
  werden (z.B. der Ergebnis-Header-Text), brauchen kein Escaping — dort *nicht* escapen, sonst werden
  Sonderzeichen doppelt kodiert und falsch angezeigt.
- **Verifikation:** alle Endpoints per `curl` end-to-end getestet (inkl. der beiden Bugfixes und der
  Embedding-Map mit realer Punktzahl-Prüfung). JS-Syntax des Frontends per `node --check` validiert. Ein
  echter visueller Browser-Test (Screenshot) wurde NICHT durchgeführt — auf dieser Windows-Maschine ist kein
  `chromium-cli` verfügbar, und ein volles Playwright-Setup nur für einen UI-Check wurde vom Nutzer explizit
  als unverhältnismäßig abgelehnt ("ich dachte voll die simple dings ohne node.js"). Nutzer wurde gebeten,
  `http://127.0.0.1:8000` selbst im Browser zu öffnen — **Stand: visuelle Rückmeldung steht noch aus.**
- **Start:** `.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` (aus dem
  Projektroot, damit die relativen Pfade in `app/main.py` stimmen). Bei Codeänderungen in `app/main.py` muss
  der Server-Prozess neu gestartet werden (kein `--reload`); `app/static/index.html` wird dagegen bei jedem
  Request frisch von der Platte gelesen, braucht keinen Neustart. Auf Windows zeigt `netstat -ano | grep 8000`
  den Status auf Deutsch als `ABHÖREN` statt `LISTENING` — falls man nach einem blockierten Port sucht, mit
  `grep ":8000"` ohne Status-Filter suchen und die PID per `taskkill //PID <id> //F` beenden.

### Stufe 7: Baseline/Lift-Analyse + `chunk_text` in Milvus (Antwort auf "wie pruefe ich ob Ergebnisse richtig sind?")

Ausgangspunkt: Nutzer bemaengelte, dass man bei einem Similarity-Treffer nur einen Score sieht, aber nicht
*warum* zwei Songs als aehnlich gelten, und dass die erste Genre-vs-Kuenstler-Aussage aus Stufe 6
("Genre hat leicht hoehere Purity als Kuenstler") ohne Baseline-Korrektur irrefuehrend war (Genre hat mit
nur 12 Kategorien eine viel hoehere Zufalls-Trefferchance als Kuenstler mit 21 Kategorien).

- **Baseline/Lift ergaenzt** in `compute_purity()` (`app/main.py`): `collision_probability()` berechnet die
  Zufalls-Trefferwahrscheinlichkeit (Summe der quadrierten Anteile je Kategorie, ein Kollisions-/Gini-Simpson-Mass).
  Lift = Purity / Baseline macht Genre (12 grobe Kategorien) und Kuenstler (21 feine Kategorien) fair vergleichbar.
  **Finales, korrigiertes Ergebnis** (Stichprobe 2000 Chunks, 10 naechste Nachbarn im Original-384-dim-Raum):

  | | Purity | Baseline | **Lift** |
  |---|---|---|---|
  | Genre | 48,7% | 13,3% | 3,65x |
  | Kuenstler | 43,2% | 6,9% | **6,24x** |

  **Die urspruengliche Aussage aus Stufe 6 war falsch** — nicht Genre, sondern **individueller Kuenstler-Stil
  ist das staerkere Signal** im Embedding-Raum (deutlich hoeherer Lift). Genau das Problem, vor dem in der
  Diskussion gewarnt wurde: rohe Prozentzahlen ohne Baseline-Normalisierung waeren fuer den Vortrag falsch
  praesentiert worden. Lift-Werte werden jetzt im Karte-Tab unter der Statistik-Zeile mit Erklaerung angezeigt.
- **`chunk_text` zu Milvus hinzugefuegt**: Milvus-Schema um `chunk_text` (VARCHAR, max_length=6000) erweitert,
  `scripts/embed_lyrics_milvus.py` speichert jetzt den tatsaechlichen Lyric-Ausschnitt pro Chunk (nicht nur
  das Embedding). `scripts/query_similarity.py` (`aggregate_hits`) und `app/main.py` (`search_text`,
  `similar_to_song`) reichen `chunk_text` durch die Ergebnis-Kette. Frontend zeigt den Ausschnitt (gekuerzt,
  in Anfuehrungszeichen, kursiv) unter jedem Suchtreffer/aehnlichen Song an — damit lassen sich Treffer jetzt
  inhaltlich nachvollziehen statt nur der Score-Zahl zu vertrauen. Erfordert **kompletten Re-Embedding-Lauf**
  (Milvus-Schema-Aenderung, Collection wird eh bei jedem Lauf neu angelegt) — Ergebnis nach Re-Lauf identisch
  zu vorher: 6.177 Songs, 26.706 Chunks.
- **Docker-Ausfall waehrend der Arbeit:** der komplette docker-compose-Stack (mongo/milvus/etcd/minio) war
  zwischenzeitlich gestoppt (vermutlich Rechner-Ruhezustand/Neustart, alle Container "Exited" seit 8h).
  MongoDB-Daten ueberlebten problemlos (liegen in benannten Volumes, `songs`- und `artists`-Collections
  waren nach `docker-compose up -d` unveraendert vorhanden), Milvus mmusste dagegen komplett neu befuellt
  werden (Milvus-Collection selbst wird von unserem Skript sowieso bei jedem Lauf gedroppt/neu angelegt,
  war also kein zusaetzlicher Verlust). **Merke:** vor jedem Arbeitsblock kurz `docker ps` pruefen, ob der
  Stack noch laeuft, bevor man sich ueber seltsame Verbindungsfehler wundert.

### Stufe 8: Chunking-Granularitaets-Bug (vom Nutzer gefunden) + Fix

**Bug-Report vom Nutzer:** eine komplette Strophe aus "Goodbyes" (Post Malone) manuell in die Freitext-Suche
eingegeben ergab NICHT "Goodbyes" als Top-Treffer, sondern ein voellig anderes Lied ("Love the Way You Lie",
Eminem). Systematisch nachgestellt und die Ursache gefunden (nicht das erste Mal geraten, sondern empirisch
verifiziert durch mehrere gezielte curl-Tests mit Original-Chunk-Text, User-Formulierung, und Teilausschnitten):

- **Ursache:** `chunk_text()` schneidet Lyrics in **festen 120-Wort-Fenstern ohne Ruecksicht auf Strophen-
  grenzen**. Der gespeicherte Chunk enthielt daher eine Intro-Zeile VOR der Strophe, die der Nutzer eingegeben
  hatte, zusammengemischt in einem Chunk. Ein User, der nur die reine Strophe eingibt (natuerliches Verhalten),
  erzeugt eine Query, die nicht mehr gut zum laengeren, inhaltlich vermischten gespeicherten Chunk passt.
  Verifiziert: exakter Chunk-Text -> Score 0.97 (Platz 1, korrekt). Nur die Strophe ohne Intro-Zeile -> Score
  faellt so weit, dass ein komplett anderer Song vorne liegt. Mit vollem Chunk-Text (inkl. Intro-Zeile) wieder
  korrekt Platz 1.
- **Fix-Versuch 1:** `CHUNK_SIZE_WORDS` von 120 auf 60 reduziert (Overlap bleibt 20, `scripts/embed_lyrics_milvus.py`),
  damit natuerliche Verszeilen eher in eines der kleineren Fenster passen. Re-Embedding lief durch: 61.892 Chunks
  (vorher 26.706).
- **Dabei neuer Bug entdeckt (Nebenwirkung von Fix 1):** kleinere Chunk-Groesse fuehrt dazu, dass der letzte
  "Rest-Chunk" pro Song (durch die Fenster-Modulo-Rechnung) viel haeufiger nur noch 1-5 Woerter lang ist
  (z.B. blosse Ad-Libs/Interjektionen wie "johb" oder "얼쑤"). Solche extrem kurzen, semantisch fast leeren
  Chunks erzeugen degenerierte Embeddings, die geometrisch unvorhersehbar "nah" an vielen unterschiedlichen
  Anfragen liegen koennen — Testergebnis danach: Top-Treffer fuer eine normale Liebes-Songtext-Anfrage waren
  nur noch bedeutungslose 1-Wort-Fragmente.
- **Fix 2:** `MIN_CHUNK_WORDS = 15` in `chunk_text()` ergaenzt — Chunks unter dieser Laenge werden verworfen,
  ABER NUR wenn es fuer den Song noch andere (laengere) Chunks gibt (sehr kurze Songs mit insgesamt nur einem
  Chunk verlieren dadurch nicht ihren einzigen Chunk und fallen nicht ganz aus dem Korpus).
- **Finales Ergebnis nach beiden Fixes:** 6.177 Songs, **59.859 Chunks** (Chunk-Groesse 60/Overlap 20/Min-Laenge
  15, statt urspruenglich 26.706 Chunks bei 120/20 ohne Min-Laenge). Bug-Repro-Fall UND allgemeiner
  Gesundheitscheck ("i love you baby" -> saubere, thematisch passende Liebeslieder-Treffer) beide verifiziert.
- **Lehre fuer die Doku/den Vortrag:** gutes Beispiel fuer "Big Data Data Quality"-Iteration — ein Nutzer-
  Bugreport fuehrte zu einer echten methodischen Verbesserung (chunking-Strategie), deren erster Fix-Versuch
  selbst einen neuen, subtileren Fehler einfuehrte, der erst durch systematisches Nachtesten (nicht nur den
  urspruenglichen Fall, sondern auch einen allgemeinen Gesundheitscheck) aufgefallen ist.
- **Workflow-Hinweis:** der Nutzer hat in dieser Stufe explizit angewiesen, lang laufende Prozesse (Server,
  Embedding-Skripte) kuenftig NICHT mehr selbst zu starten, sondern nur noch Anweisungen dafuer zu geben
  (siehe Claude-Memory `feedback_dont_run_long_processes`) — fuer diesen konkreten Fix-Vorgang aber explizit
  eine Ausnahme gemacht ("mach du das doch bitte... ich will dass du kein mal nach Erlaubnis fragst").

## 5. Sonstige Entscheidungen / Diskussionen (ohne Code-Konsequenz)

- **Kafka wurde diskutiert, aber bewusst nicht umgesetzt** — siehe Abschnitt 1. Falls später doch gewünscht:
  Idee wäre gewesen, Stufe 2+3 als Producer/Consumer-Kette über Kafka-Topics zu entkoppeln
  (`songs.raw` → Metadaten-Consumer → `songs.with-lyrics` → Embedding-Consumer), um zusätzlich die
  "DB+Kafka"-Variante der Aufgabe zu demonstrieren. Nicht notwendig, da 2 NoSQL-DBs die Anforderung erfüllen.
- **Reddit-Trend-Daten wurden als zweite Idee für heterogene Daten besprochen**, aber (noch) nicht umgesetzt
  (Poller über `praw`, der Hot-Posts aus Musik-Subreddits holt und mit den 21 Künstlern abgleicht). Falls Zeit
  bleibt, wäre das eine gute Ergänzung für die "Live/Big-Data"-Erzählung im Vortrag.
- **UI-Diskussion:** Nutzer möchte explizit KEIN Streamlit ("soll schön sein"). Ursprüngliche Empfehlung war
  FastAPI-Backend + React+Vite+Tailwind-Frontend, das wurde aber vor der Umsetzung noch einmal korrigiert
  auf FastAPI + einfaches HTML/JS/Tailwind-CDN (siehe Stufe 6) — Begründung: kein Node/Vite-Tooling-Overhead
  nötig für den Zeitrahmen des Praktikums. Die erste UI-Iteration (zwei Tabs, manueller Modus-Umschalter)
  wurde vom Nutzer als "low functionality und nicht intuitiv" verworfen und durch ein deutlich
  funktionsreicheres Redesign ersetzt (Details siehe Stufe 6: Suchleiste mit Autocomplete, Genre-Filter,
  klickbare Künstler-Navigation, Song-Detail-Modal mit Ketten-Navigation, Embedding-Karte). Noch nicht
  umgesetzt: Force-Directed-Graph ähnlicher Songs (war eine frühe Idee, aber nie konkret geplant).

## 6. Offene Punkte / To-Do

1. **UI-Redesign (Stufe 6) vom Nutzer visuell bestätigt** ("sieht gut aus"), aber mit zwei Kritikpunkten:
   zu wenig Funktionalität, und keine Möglichkeit zu prüfen ob Ergebnisse inhaltlich richtig sind. Beides in
   **Stufe 7** adressiert (`chunk_text`-Anzeige + Baseline/Lift-Statistik). Feinschliff/weiteres Feedback zur
   Stufe-7-Ergänzung steht noch aus (Server wurde neu gestartet, aber visuelle Bestätigung des Nutzers zu
   den Lyric-Ausschnitten und der Lift-Anzeige im Karte-Tab noch nicht eingegangen).
2. **Reddit-Anbindung** (dritte heterogene Datenquelle) — Nutzer will das umsetzen, gerade in Planung.
   `praw` (Reddit-API-Client) ist noch nicht installiert.
3. **Vortrag (15 Min.) + Folien für Moodle** — noch nicht begonnen, laut Nutzer explizit niedrige Priorität
   (Termin ist erst in ca. 2 Wochen ab dem 2026-07-02, Fokus liegt auf weiterer technischer Vertiefung).
   LLM-Nutzung (Claude Code) muss laut Aufgabenstellung deklariert werden.
4. Kleinere offene Fragen, die nie explizit entschieden wurden: Deduplizierung von Mehrfachtreffern bei
   Full-Outer-Join-Duplikaten (aktuell: alle Kombinationen werden behalten, keine Deduplizierung); ob
   `merged.csv` irgendwann durch einen direkten Mongo-Aggregation-Ansatz ersetzt werden soll (aktuell bewusst
   nicht, siehe Begründung in Abschnitt 4/Stufe 1); Force-Directed-Graph ähnlicher Songs (nie konkret geplant,
   nur als Idee erwähnt).

## 7. Probleme, Lösungen & mögliche Verbesserungen (Übersicht)

Kompakte Referenz aller bisher aufgetretenen Probleme. Volles Detail steht jeweils in der referenzierten
Stufe (Abschnitt 4). Diese Übersicht ist zum schnellen Scannen gedacht, nicht als Ersatz für die Details.

### A. Gefundene Bugs — gelöst

| # | Problem | Ursache | Lösung | Ref. |
|---|---|---|---|---|
| 1 | Full-Outer-Join auf Titel matchte falsche Songs zusammen (z.B. "Intro" verschiedener Künstler) | Join-Key war nur `title` | Join-Key auf (artist_norm, title_norm), beide normalisiert (lowercase, Akzente entfernt) | Stufe 1 |
| 2 | `/api/songs?artist=Drake` lieferte irrelevante Treffer (z.B. "Gabrielle Drake" aus Jazz-Alben) | Filter lief über alle 1.005.731 Mongo-Dokumente, nicht nur die embedded Songs | Query erzwingt zusätzlich `lyric_embedded: True` | Stufe 6 |
| 3 | `/api/embedding-map` crashte mit `invalid max query result window` | Milvus `query()` mit offset/limit ist auf 16.384 begrenzt, wir haben 26k+ Chunks | `milvus_client.query_iterator()` statt offset-Schleife | Stufe 6 |
| 4 | Genre-Badges fehlten für BTS in der UI | Milvus speichert vollen CSV-Wert `"BTS (방탄소년단)"`, `artists`-Collection nur `"BTS"` | Fuzzy-Contains-Match statt Gleichheit (JS `findArtistInfo`, Python `find_primary_genre`) | Stufe 6 |
| 5 | Sonderzeichen (é, 방탄소년단, …) wurden in der Windows-Konsole als `�` angezeigt | Windows-Terminal nutzt `cp1252` statt UTF-8 | `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` in den CLI-Skripten | Stufe 4/5 |
| 6 | Self-XSS-Lücke im Frontend | Song-Titel/Künstler/Fehlermeldungen ungeschützt per Template-Literal in `innerHTML` | `esc()`-Escaping-Helper, konsequent auf alle dynamischen `innerHTML`-Werte angewendet (nicht auf `textContent`-Werte, sonst Doppel-Encoding) | Stufe 6 |
| 7 | Genre-vs-Künstler-Vergleich in der Embedding-Karte war irreführend ("Genre gewinnt") | Rohe Purity-Prozentzahlen ohne Baseline-Korrektur verglichen — Genre hat mit 12 Kategorien eine viel höhere Zufallstrefferchance als Künstler mit 21 | `collision_probability()` + Lift = Purity/Baseline ergänzt. Korrigiertes Ergebnis: **Künstler-Lift (6,24x) > Genre-Lift (3,65x)** — Embeddings erfassen vor allem individuellen Künstler-Stil | Stufe 7 |
| 8 | Suchergebnisse zeigten nur einen Score, keine Nachvollziehbarkeit | `chunk_text` wurde nie in Milvus gespeichert | Milvus-Schema um `chunk_text` (VARCHAR) erweitert, Re-Embedding, Anzeige als Zitat unter jedem Treffer | Stufe 7 |
| 9 | Ganze Strophe aus bekanntem Song eingegeben ergab falschen Top-Treffer (Nutzer-Bugreport, Post Malone "Goodbyes") | Feste 120-Wort-Chunks ignorieren Strophengrenzen, gespeicherter Chunk enthielt zusätzliche Zeilen vor der Strophe | Chunk-Größe auf 60 Wörter reduziert (dichtere Fenster) | Stufe 8 |
| 10 | Nach Fix von #9: Suchergebnisse wurden teils bedeutungsloser Datenmüll (z.B. "johb", "얼쑤") | Kleinere Chunk-Größe erzeugt häufiger winzige 1-5-Wort-Rest-Chunks mit degenerierten Embeddings | `MIN_CHUNK_WORDS = 15`-Filter in `chunk_text()`, kurze Rest-Chunks werden verworfen (außer es ist der einzige Chunk eines Songs) | Stufe 8 |

### B. Akzeptierte Eigenschaften / bewusste Entscheidungen (kein "Fix" nötig, aber gut zu kennen)

- **Nur 490 von 1.005.731 Mongo-Dokumenten haben einen echten Metadaten+Lyrics-Treffer.** Ursache: songs.csv
  (Million Song Dataset) hat einen Cutoff um 2010/2011, die meisten Songs der 21 Künstler sind neuer. Kein
  Bug, korrektes Full-Outer-Join-Verhalten — siehe auch Abschnitt C (musiXmatch als möglicher Ausweg).
- **Docker-Container und der FastAPI-Server sind komplett unabhängig voneinander.** Container stoppen killt
  den `uvicorn`-Prozess nicht, er läuft weiter, aber alle DB-Zugriffe schlagen fehl. Ist einmal live passiert
  (Rechner-Ruhezustand stoppte den ganzen Docker-Stack, siehe Stufe 7-Textblock zu "Docker-Ausfall").
  Mongo/Milvus-Daten überleben das dank benannter Docker-Volumes, aber die Milvus-Collection muss danach neu
  befüllt werden (unser Skript droppt/erstellt sie ohnehin bei jedem Lauf neu) und der Server braucht einen
  manuellen Neustart. **Gelöst:** `start.py` im Projektroot (plattformunabhängig, nutzt `sys.executable`)
  macht `docker-compose up -d` + wartet auf Milvus-Health-Check + startet danach den Server — ein Befehl für
  alle (`<venv>/bin/python start.py` bzw. `.venv\Scripts\python.exe start.py` unter Windows). In der README
  dokumentiert.
- **Kein automatisierter visueller Browser-Test möglich** — auf der Windows-Arbeitsmaschine ist kein
  `chromium-cli`/Playwright verfügbar, ein Setup nur dafür wurde vom Nutzer als unverhältnismäßig abgelehnt.
  Workaround: Nutzer bestätigt UI-Änderungen manuell im eigenen Browser statt automatisiertem Screenshot-Test.

### C. Besprochene, aber (noch) nicht umgesetzte Lösungsideen

- **Mehr Lyrics kostenlos + rechtlich sauber beschaffen** (Nutzerfrage): Lyrics sind primär ein
  Urheberrechts-, kein Datenschutz-Thema. Optionen besprochen:
  - **musiXmatch-Dataset** (offizieller MSD-Begleitdatensatz, nicht-kommerzielle Forschungslizenz, exakt per
    `track_id` mit songs.csv verknüpfbar — würde auch das 490-Treffer-Problem aus Abschnitt B lösen). Haken:
    nur Bag-of-Words (keine Wortreihenfolge), unser Sentence-Embedding-Chunking-Ansatz würde damit nicht
    funktionieren, nur ein alternativer TF-IDF-artiger Ähnlichkeitsansatz.
  - Weitere gescrapte Kaggle-Lyrics-Datasets (gleiches Rechtsprofil wie das aktuell genutzte).
  - Genius-API direkt: liefert keine Volltexte, nur Metadaten — für "mehr Lyrics" ungeeignet.
  - **Noch keine Entscheidung getroffen**, welche Richtung verfolgt wird.
- **Reddit-Anbindung** (dritte heterogene Datenquelle, Poller über `praw`) — in Planung, `praw` noch nicht
  installiert, kein Code existiert bisher.
- **Force-Directed-Graph** ähnlicher Songs in der UI — nur einmal als Idee erwähnt, nie konkret geplant.
- **Deduplizierung von Mehrfachtreffern** beim Full-Outer-Join (aktuell: alle Kombinationen werden behalten).
- **Kafka-Ingestion-Pipeline** — bewusst nicht umgesetzt, da 2 NoSQL-DBs die Aufgabenanforderung bereits
  erfüllen; Konzept (Producer/Consumer-Kette über Topics) steht in Abschnitt 5 falls doch gewünscht.

## 8. Reproduktions-Reihenfolge

**Normaler Start (Daten schon vorhanden):** `.venv\Scripts\python.exe start.py` (siehe README) — startet
Docker-Stack + Server in einem Befehl. Die folgende volle Reihenfolge ist nur nötig, falls alles von Null
neu aufgebaut werden muss (z.B. nach Datenänderung oder gelöschten Docker-Volumes):

```
docker-compose up -d
.venv\Scripts\python.exe scripts\merge_csv.py
.venv\Scripts\python.exe scripts\import_mongo.py
.venv\Scripts\python.exe scripts\embed_lyrics_milvus.py
.venv\Scripts\python.exe scripts\enrich_artists_musicbrainz.py
.venv\Scripts\python.exe scripts\query_similarity.py --artist "..." --title "..."
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # UI unter http://127.0.0.1:8000
```

Alle Skripte sind idempotent (droppen/überschreiben ihre jeweiligen Ziel-Collections/-Dateien bei jedem Lauf).
