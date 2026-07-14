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

### Stufe 9: Pipeline-UI (Start/Stop/Einzelschritt-Auswahl)

Der Nutzer wollte die komplette Datenbank-Pipeline auch aus der Web-UI heraus steuern koennen,
nicht nur per CLI. Umgesetzt in `app/main.py` + `app/static/index.html`, neuer Tab "Pipeline":

- **Backend:** `POST /api/pipeline/start` (optional mit `{"steps": [...]}` im Body, sonst alle),
  `POST /api/pipeline/stop`, `GET /api/pipeline/status`. Jeder Pipeline-Schritt laeuft als eigener
  Subprozess (`subprocess.Popen`, `PYTHONUNBUFFERED=1` gegen das bekannte Output-Puffer-Problem) in
  einem Hintergrund-Thread, sequenziell nacheinander. Ein `stop_requested`-Event + Referenz auf den
  aktuell laufenden Prozess erlauben sauberes Abbrechen mitten im Lauf.
- **Wichtig fuer die Reihenfolge:** `import_mongo.py` und `embed_lyrics_milvus.py` droppen ihre
  Ziel-Collections komplett und bauen sie neu auf. Alle additiven Schritte (die in bestehende
  Collections nur einfuegen, z.B. der Genius-Import) muessen deshalb zwingend NACH diesen beiden
  laufen, sonst werden ihre Daten beim naechsten Drop-and-Rebuild wieder geloescht.
- **Frontend:** Checkboxen pro Schritt (nicht nur "alles starten"), Live-Log-Anzeige mit 2s-Polling,
  Bestaetigungsdialog vor dem Start (destruktive/lange Aktion).

### Stufe 10: Genius-Lyrics-Datensatz — Skalierung, Benchmark, erster Ansatz

Ausgangsproblem: nur 6.177 von 1.005.731 MSD-Songs haben Lyrics (siehe Abschnitt 3/7). Nutzer wollte
mehr Lyrics fuer den Big-Data-Aspekt des Moduls sammeln. **Prof hat das urheberrechtliche Bedenken als
nicht kritisch eingestuft, da nicht deployed wird** — das nimmt Druck von der in Stufe 7/Abschnitt 7
diskutierten Copyright-Frage.

- **Datenquelle:** Kaggle-Dataset `carlosgdcj/genius-song-lyrics-with-language-information`
  (`song_lyrics.csv`, manuell heruntergeladen und in `csv/` abgelegt, 9,07 GB, gitignored).
  Spalten: `title, tag, artist, year, views, features, lyrics, id, language_cld3, language_ft, language`.
  **Echte Analyse ergab:** 5.134.856 Zeilen gesamt, davon 3.374.198 Englisch (66%). Genres (`tag`):
  pop 2.138.587, rap 1.724.816, rock 793.220, r&b 196.462, misc 181.455, country 100.316 (deckt exakt
  die Gesamtmenge ab).
- **Durchsatz-Benchmark (echt gemessen, nicht geschaetzt):** 5.000 englische Songs -> 77.960 Chunks,
  2,31 Songs/s auf der lokalen CPU (Modell-Ladezeit 72s separat). Hochgerechnet: alle 3,37 Mio.
  englischen Songs auf CPU ~17 Tage. Installiertes PyTorch ist **CPU-only** (`2.12.1+cpu`), keine
  GPU-Nutzung ohne CUDA-Neuinstallation moeglich. Mit der GTX 1070 des Nutzers (Pascal, keine
  Tensor-Cores) geschaetzt ~8-10x Speedup -> ~1,7-2 Tage fuer alle englischen Songs.
- **Erster Ansatz (noch vorhanden, aber durch Stufe 11 ueberholt):** `scripts/import_genius_dataset.py`
  — erkennt automatisch GPU via `torch.cuda.is_available()`. Mit GPU: importiert alle englischen Songs.
  Ohne GPU: kalibriert echten Durchsatz auf 200 Beispiel-Songs, berechnet daraus die maximale
  Zielgroesse fuer eine Stunde Laufzeit, zieht dann per **Reservoir-Sampling** (Ein-Pass-Algorithmus,
  Algorithmus R) eine echte Zufallsstichprobe ueber den kompletten englischen Datensatz -- verteilt
  sich dadurch automatisch proportional ueber alle Kuenstler, ohne die 9GB-Datei komplett im Speicher
  zu halten. War als Pipeline-Schritt eingebunden (Stufe 9), bleibt als lokale/GPU-freie Option
  bestehen, wird aber fuer den eigentlichen Massenimport durch Stufe 11 ersetzt.

### Stufe 11: Kaggle-GPU-Automatisierung (kostenlose Cloud-Compute statt eigener Hardware)

Kurskorrektur gegenueber Stufe 10: der Nutzer wollte **kostenlose Cloud-GPU-Rechenleistung** nutzen
(eigene GTX 1070 zu schwach/nicht immer verfuegbar; sollte auch vom Laptop aus anstossbar sein, ohne
dass der Laptop waehrend der Stunden dauernden Rechenzeit durchgehend an bleiben muss) und **explizit
die volle Automatisierung** statt der manuellen Kaggle-Notebook-Bedienung (siehe Diskussion in
Abschnitt 7/Stufe 11-Kontext: Kaggle bietet eine echte Kernel-API, die das erlaubt).

- **Warum Kaggle statt Google Colab:** der Genius-Datensatz ist selbst ein Kaggle-Dataset -- in einem
  Kaggle-Notebook als Input angehaengt, ganz ohne die 9GB hoch-/runterzuladen. Kaggle gibt 30 Std./Woche
  kostenlose GPU-Zeit (T4/P100).
- **Bewusst KEIN Tunnel (Tailscale/ngrok) zur lokalen DB:** waere ein echtes Sicherheitsrisiko, da
  MongoDB/Milvus hier ohne Authentifizierung laufen. Stattdessen: **kleine Dateien rein, grosse
  Ergebnis-Dateien raus** -- keine Live-Verbindung zwischen Kaggle und der lokalen Maschine noetig.
- **Architektur (3 Teile):**
  1. `scripts/export_genius_sync_files.py` -- exportiert lokal zwei kleine Parquet-Dateien: alle
     MSD-Songs ohne Lyrics (Kuenstler/Titel normalisiert + Mongo-ID) und bereits verarbeitete
     Genius-`id`s (fuer Resumability). Getestet: 999.731 MSD-Songs ohne Lyrics gefunden.
  2. `scripts/kaggle_kernel/genius_embed_kernel.py` -- laeuft AUF Kaggle (kein lokaler Code!). **Zwei
     Passes:** Pass 1 embedded ausschliesslich Genius-Songs, die per Kuenstler+Titel zu einem
     MSD-Song ohne Lyrics passen (das ist die vom Nutzer gewuenschte "erste Million" -- real wird die
     Trefferzahl niedriger als 1 Mio. sein, das ist eine Obergrenze, keine Garantie). Erst wenn Pass 1
     durch ist (oder das interne 8h-Zeitlimit greift), startet Pass 2 fuer weitere, neue Songs ("der
     Rest" bei weiteren Durchlaeufen). Bereits verarbeitete Genius-`id`s werden uebersprungen, macht
     einen Re-Run automatisch resumable. Schreibt Ergebnis-Batches als Parquet nach `/kaggle/working/`.
  3. `scripts/kaggle_start_run.py` (Export + Sync-Dataset hochladen + Kernel per `kaggle kernels push`
     anstossen -- dauert Sekunden, danach kann der Rechner aus bleiben, der Kernel laeuft unabhaengig
     auf Kaggles Servern) und `scripts/kaggle_fetch_results.py` (prueft Kernel-Status, laedt bei
     Fertigstellung die Ergebnisse herunter, importiert nach Mongo -- Update bei MSD-Treffern, Insert
     bei neuen Songs -- und Milvus, aktualisiert die Progress-Tracking-Collection
     `genius_import_progress`). **Bewusst getrennt statt eines durchgehenden Prozesses**, der Stunden
     lang auf Fertigstellung wartet -- das wuerde den "Laptop kann aus bleiben"-Wunsch unterlaufen.
  Beide neue Schritte sind in die Pipeline-UI (Stufe 9) eingehaengt.
- **Kaggle-Auth-Fallstrick (fuer kuenftige Sessions wichtig):** der Nutzer hatte einen neueren,
  scope-begrenzten Kaggle-Token (Praefix `KGAT_`). Das klassische `~/.kaggle/kaggle.json` mit
  `{"username":..., "key":...}` funktionierte NICHT fuer die Kernel-API (nur fuer Datasets, mit
  irrefuehrend "erfolgreichem" leeren Ergebnis). Die korrekte Methode fuer diesen Token-Typ: Datei
  `~/.kaggle/access_token` mit NUR dem rohen Token (keine JSON-Struktur), oder Umgebungsvariable
  `KAGGLE_API_TOKEN`. Nachzulesen im Quellcode von `kaggle/api/kaggle_api_extended.py`
  (`_authenticate_with_access_token`). CLI-Version war `Kaggle CLI 2.2.3`.
- **Sicherheitshinweis:** der Nutzer hat den Kaggle-Token im Klartext im Chat gepostet. Ihm wurde
  empfohlen, den Token auf kaggle.com/settings/api zu widerrufen und neu zu erstellen.

### Stufe 12: End-to-End-Testlauf der Kaggle-Automatisierung — mehrere Bugs gefunden und gefixt

Ein kleiner Test-Kernel (`scripts/kaggle_kernel_test/`, hartes Limit 100 Songs/10 Min., eigenes
Test-Dataset `fbutter/lyricssimilarity-sync-test`) wurde gebaut, um den kompletten Kreislauf zu
verifizieren, bevor der echte (potenziell stundenlange) Lauf gestartet wird. Brauchte 5
Kernel-Versionen bis zum Erfolg -- alle Fixes wurden in den echten Kernel (`scripts/kaggle_kernel/`)
zurueckuebertragen:

1. **`kaggle datasets create -p <ordner>` mit relativem Unix-Style-Pfad schlaegt auf Windows fehl**
   (interner Pfad-Mangling-Bug dieser CLI-Version, mischt `\` und `/`). Fix: immer absolute
   Windows-Pfade verwenden.
2. **Metadaten-Datei fuer `datasets create` heisst `dataset-metadata.json` (Singular)**, nicht
   `datasets-metadata.json` wie es die `--help`-Ausgabe suggeriert.
3. **GPU-Inkompatibilitaet:** Kaggle wies eine Tesla P100 zu (CUDA capability sm_60), die vom
   installierten PyTorch-Build nicht mehr unterstuetzt wird ("not compatible... supports sm_70+").
   `torch.cuda.is_available()` meldet trotzdem `True` -- der Fehler faellt erst bei einer echten
   CUDA-Operation auf. Fix: `detect_usable_gpu()` in beiden Kernel-Skripten testet aktiv mit einer
   kleinen Tensor-Operation und faellt sauber auf CPU zurueck, statt zu crashen.
4. **Falsche Annahme ueber die Kaggle-Mount-Struktur:** erwartet war `/kaggle/input/<dataset-slug>/`,
   tatsaechlich ist es `/kaggle/input/datasets/<owner>/<dataset-slug>/` (neuere Konvention, nicht die
   aus alten Kaggle-Docs bekannte). Per `os.listdir`-Diagnose im Kernel-Log gefunden. `GENIUS_CSV` und
   `SYNC_DIR` in beiden Kernel-Skripten entsprechend korrigiert. Der echte Kernel hat jetzt zusaetzlich
   einen Diagnose-Fallback (`debug_walk()`), der bei einem erneuten Pfadproblem automatisch die
   Verzeichnisstruktur ins Log schreibt, statt blind zu crashen.
5. **Windows-Encoding-Bug im `kaggle`-Paket selbst:** `kernels_output()` schreibt die Log-Datei ohne
   explizites Encoding, faellt auf Windows auf `cp1252` zurueck und crasht bei Unicode-Zeichen (z.B.
   Fortschrittsbalken-Symbole im Kernel-Log). Betrifft sowohl die CLI (`kaggle kernels output`) als
   auch die Python-API (`KaggleApi().kernels_output()`). Fix: `PYTHONUTF8=1` muss VOR dem
   Python-Interpreter-Start gesetzt sein. `os.execvpe()` dafuer verursacht einen **Segfault auf
   Windows/Git-Bash** -- stattdessen wird in `kaggle_start_run.py`/`kaggle_fetch_results.py` ein
   Kindprozess mit korrigierter Umgebung gestartet (`subprocess.run([sys.executable] + sys.argv,
   env=...)`), falls die Variable noch nicht gesetzt ist.
6. **`kaggle_fetch_results.py` nutzt jetzt die Python-API direkt** (`KaggleApi`) statt CLI-Subprozess-
   Aufrufen -- robuster und vermeidet eine weitere Schicht moeglicher Encoding-Probleme. Freundliche
   Fehlermeldung ergaenzt, falls der Kernel noch gar nicht existiert (403/Permission-Fehler).

**Testergebnis (erfolgreich verifiziert):** 109 Songs, 1.835 Chunks, davon 9 echte MSD-Treffer
(korrekte bestehende Mongo-ID uebernommen) und 100 neue Songs (kein MSD-Treffer, `mongo_id=None` im
Rohergebnis, wird beim Import per neuer `ObjectId()` versehen). `chunk_text` und 384-dim
`embedding`-Vektoren im Ergebnis sind inhaltlich plausibel.

**Status:** Kompletter Kreislauf (Push -> GPU-Verarbeitung -> Status-Check -> Fetch -> lokale
Parquet-Analyse) ist verifiziert.

### Stufe 13: Import-Test real durchgefuehrt, Deduplizierung ergaenzt, Mount-Pfad-Inkonsistenz gefunden

- **Import-Pfad real verifiziert:** die 109 Testsongs wurden tatsaechlich mit `import_results()` nach
  Mongo/Milvus importiert (9 MSD-Treffer korrekt als Update auf bestehende Docs, 100 neue Songs als
  Insert mit frischer `ObjectId()`). Stichprobe "Amber Pacific - Forever" ueber die echte Such-API
  (`/api/search`) erfolgreich wiedergefunden -- kompletter Kreislauf bis in die App verifiziert.
- **Deduplizierung ergaenzt** (Nutzerfrage: warum embedden wir die 21 Kuenstler separat -- Antwort:
  als geprueftes Referenzkorpus/Ground-Truth sinnvoll, aber ohne Dedup entstehen Fast-Duplikate, wenn
  Genius dieselben Songs nochmal liefert). `scripts/export_genius_sync_files.py` exportiert jetzt
  zusaetzlich `existing_keys.parquet` (Kuenstler+Titel-Keys aller bereits embedded 21-Kuenstler-Songs,
  erkannt an `lyric_embedded: True` UND `source` NICHT `genius_dataset`/`genius_dataset_matched`).
  Der Kernel ueberspringt Genius-Zeilen, deren normalisierter Key dort vorkommt (markiert sie trotzdem
  als "verarbeitet", damit sie bei kuenftigen Laeufen nicht erneut gepruft werden). Ergebnis beim
  ersten Export: 5.981 vorhandene Songs zum Ausschliessen (ggue. 6.177 embedded insgesamt -- kleine
  Diskrepanz von 196 nicht weiter untersucht, vermutlich Duplikat-Keys durch `drop_duplicates()`).
- **Kritischer Bug beim echten (nicht-Test-)Lauf gefunden:** `kaggle_start_run.py` hatte zwei Bugs
  (Metadaten-Datei-Name `datasets-metadata.json` statt `dataset-metadata.json` nie im Skript selbst
  gefixt, nur manuell beim Testen; `dataset_exists()`-Check war ein Substring-Vergleich, der
  `lyricssimilarity-sync-test` faelschlich als Treffer fuer `lyricssimilarity-sync` zaehlte). Beide
  gefixt (exakter Ref-Vergleich pro Zeile statt `in`-Substring-Check).
- **`kaggle datasets create`/`version` kann laenger haengen bleiben, ohne zu antworten**, wenn die
  hochgeladene Datei deutlich groesser ist als im Testlauf (20MB vs. 3,7KB) -- der Kindprozess zeigt
  dabei 0% CPU-Auslastung (wartet auf eine Server-Antwort, die nicht kommt). Bisher kein Fix dafuer
  gefunden, nur beobachtet: ein manueller Direkt-Aufruf mit `timeout` (statt ueber die Pipeline-API,
  die selbst keinen Timeout hat) funktionierte beim zweiten Versuch sauber. **Vorsicht beim Killen
  eines haengenden `current_process` per `/api/pipeline/stop`:** `terminate()` beendet nur den direkten
  Kindprozess, nicht dessen eigene Kindprozesse (z.B. den von `kaggle_start_run.py` gestarteten
  `kaggle`-CLI-Unterprozess) -- ein zusaetzliches `taskkill //PID <id> //F` auf den verwaisten
  Enkelprozess war noetig. Dabei ist einmal der **komplette uvicorn-Server abgestuerzt** (Ursache nicht
  eindeutig geklaert, vermutlich ein Broken-Pipe-Effekt beim harten Beenden waehrend der Server aus dem
  Subprozess-stdout liest) -- Server-Neustart hat das Problem behoben, aber Vorsicht ist geboten.
- **Kaggle mountet Dataset-Inputs nicht konsistent:** im Testlauf lag alles unter
  `/kaggle/input/datasets/<owner>/<slug>/`, im ersten echten Lauf lag das EIGENE Dataset
  (`fbutter/lyricssimilarity-sync`) direkt unter `/kaggle/input/lyricssimilarity-sync/`, waehrend das
  fremde Genius-Dataset weiterhin unter `/kaggle/input/datasets/carlosgdcj/...` lag -- **zwischen zwei
  Laeufen desselben Setups unterschiedlich**, kein verlaesslicher fester Pfad. **Fix:** der Kernel
  sucht die benoetigten Dateien jetzt zur Laufzeit dynamisch (`find_dir_containing()`, rekursiver
  `os.walk` unter `/kaggle/input`) statt einen Pfad hart zu codieren. Dritter erfolgreicher Kernel-Push
  (Version 3) mit diesem Fix laeuft (Stand: RUNNING).
- **Nutzer-Praeferenz:** kein automatisches periodisches Nachfragen/Polling des Kaggle-Status mehr
  (kostet Tokens) -- siehe Claude-Memory `feedback_no_periodic_polling`. Status-Checks nur noch auf
  explizite Nachfrage, Selbstpruef-Anleitung (Kaggle-Webseite + CLI-Befehl) wurde dem Nutzer gegeben.

### Stufe 14: Echter Massen-Import (134.334 Songs), Pagination-Bug, Task Scheduler, Pipeline-UI-Redesign

Nach dem in Stufe 13 gestarteten dritten Kernel-Lauf (Version 3, mit dynamischer Pfadsuche) lief der
Kernel ueber Nacht durch: laut Kaggle-eigenem Log **134.334 verarbeitete Songs (134.334 MSD-Treffer,
766.976 Chunks), 4,67 Songs/s, 479,7 Minuten Laufzeit**. Beim Abholen der Ergebnisse ueber
`kaggle_fetch_results.py` gab es aber zunaechst grosse Diskrepanzen zur tatsaechlich importierten Menge
(erst 3.974, dann 34.535 Songs gefunden -- weit unter den 134.334 aus dem Kaggle-Log).

- **Ursache (schwerwiegender Bug):** `KaggleApi.kernels_output()` ist **paginiert mit Standard-`page_size=20`**
  und gibt bei vielen Output-Dateien (unser Kernel schreibt alle ~5.000 Chunk-Zeilen eine neue
  `genius_result_NNNN.parquet`-Datei) nur die erste Seite zurueck -- **ohne Fehler oder Warnung**, die
  restlichen Dateien wurden beim Download stillschweigend ignoriert. Gefunden durch
  `inspect.signature(api.kernels_output)`, die den Default-Parameter offenlegte.
- **Fix:** `download_output()` in `scripts/kaggle_fetch_results.py` paginiert jetzt explizit ueber
  `page_token`/`next_token` in einer Schleife (`page_size=100`), bis keine weitere Seite mehr existiert.
  Nach dem Fix wurden alle fehlenden Ergebnis-Dateien nachgeladen und importiert.
- **Import-Ergebnis nach Fix (real verifiziert):** **134.334 neue/aktualisierte Songs, 766.976 neue Chunks**
  in MongoDB/Milvus. Das ist der bislang groesste Einzel-Import der gesamten Pipeline (mehr als das
  20-fache der urspruenglichen 6.177 Songs aus Stufe 3).
- **`check_status()` zusaetzlich robuster gemacht:** `str(status)` (das ganze Response-Objekt) lieferte
  teils JSON-aehnliche Strings, teils Enum-Repr-Strings (`"KernelWorkerStatus.COMPLETE"`) -- inkonsistent
  je nach API-Antwortform. Fix: explizit `str(status.status)` (das Attribut, nicht das ganze Objekt)
  verwenden. Selbes Muster war auch im neuen Backend-Endpoint `/api/kaggle/status` noetig (s.u.).
- **Windows Task Scheduler eingerichtet** fuer automatisches periodisches Abholen der Kaggle-Ergebnisse,
  OHNE dass Claude selbst pollen muss (siehe Nutzer-Praeferenz `feedback_no_periodic_polling` aus Stufe 13):
  ```
  schtasks /create /tn "LyricsSimilarity-KaggleFetch" /tr "\"<venv>\python.exe\" \"<repo>\scripts\kaggle_fetch_results.py\"" /sc minute /mo 30 /f
  ```
  Laeuft alle 30 Minuten, Anmeldemodus "Nur interaktiv" (d.h. nur solange der Nutzer eingeloggt ist --
  kein Vollzeit-Hintergrunddienst, aber ausreichend fuer die Nutzungsmuster hier). Skript selbst ist
  bereits idempotent/sicher bei wiederholtem Aufruf (prueft Status, tut nichts falls Kernel noch nicht fertig).
- **Pipeline-Frontend intuitiver gemacht** (Nutzerwunsch: "mach auch den frontend teil der Pipeline
  intuitiver"). Vorher: nur eine flache Liste von Skript-Dateinamen als Checkboxen, ohne Erklaerung was
  sie tun oder in welcher Reihenfolge/Gruppe sie gehoeren. Jetzt:
  - **`PIPELINE_STEP_META`** (`app/main.py`): pro Schritt `label` (nummeriert, lesbar), `group`
    (z.B. "Basis-Pipeline (von Null aufbauen)" vs. "Genius-Datensatz ueber Kaggle (empfohlen)"),
    `description` (was der Schritt tut) und `destructive`-Flag (droppt/ueberschreibt er bestehende Daten?).
    Neuer Endpoint `GET /api/pipeline/meta` liefert das ans Frontend.
  - **Frontend gruppiert die Checkboxen jetzt nach `group`**, zeigt Label + Beschreibung pro Schritt und
    eine "⚠ ueberschreibt Daten"-Warnung bei destruktiven Schritten -- macht die in Stufe 9 dokumentierte
    Reihenfolge-Regel (additive Genius-Schritte muessen NACH den destruktiven Basis-Schritten laufen)
    fuer den Nutzer direkt in der UI sichtbar statt nur in der Doku.
  - **Live-Kaggle-Status-Banner:** neuer Endpoint `GET /api/kaggle/status` (fragt `kernels_status()` mit
    15s-Timeout in einem eigenen Thread ab, damit ein haengender Kaggle-API-Call nicht den ganzen
    FastAPI-Worker blockiert). Frontend zeigt den Status (laeuft/fertig/Fehler/wartet/noch nicht
    gestartet/unbekannt) als farbiges Banner im Pipeline-Tab, aktualisiert per **client-seitigem**
    30-Sekunden-`setInterval`, nur solange der Pipeline-Tab aktiv ist (kein Claude-seitiges Polling,
    also kein Widerspruch zur Nutzer-Praeferenz aus Stufe 13 -- der Browser fragt den eigenen lokalen
    Server, nicht Claude die Kaggle-API).
  - **Bug beim Status-Abgleich gefunden und gefixt:** `str(response.status)` liefert je nach Backend-Pfad
    entweder `"COMPLETE"` oder `"KernelWorkerStatus.COMPLETE"` (Enum-Repr) -- ein exakter
    Dictionary-Key-Lookup im Frontend haette bei letzterem Format keinen Treffer gefunden und immer
    "unbekannt" angezeigt. Fix: Substring-Suche (`lower.includes(key)`) statt exaktem Key-Vergleich in
    `loadKaggleStatus()`.
  - Verifiziert per `curl` gegen den neu gestarteten Server: `/api/kaggle/status` liefert
    `{"slug": "...", "status": "KernelWorkerStatus.COMPLETE"}`, `/api/pipeline/meta` liefert die
    gruppierten Metadaten korrekt. JS-Syntax per `node --check` validiert, `main.py` per `py_compile`.

### Stufe 15: CSV-Filter-Overhead im Kaggle-Kernel optimiert (Vektorisierung)

Anlass: Nutzerfrage, ob wirklich nur das GPU-Embedding der Flaschenhals ist, plus Hinweis aus der
Kaggle-UI ("Turning on GPU T4 x2 will reduce the number of CPUs available") -- da unser Engpass
CPU-seitig lag (siehe Analyse unten), macht weniger CPU-Kapazitaet bei aktivierter GPU das Problem
schlimmer, nicht irrelevant.

- **Analyse:** `process_stream()` in `scripts/kaggle_kernel/genius_embed_kernel.py` wandelte bisher
  ALLE englischen Zeilen (3,37 Mio.) per `to_dict("records")` (bekannt langsame Pandas-Operation) in
  Python-Dicts um und normalisierte Kuenstler/Titel (`normalize_str()`, Unicode-NFKD) **pro Zeile in
  reinem Python**, bevor ueberhaupt geprueft wurde, ob die Zeile zum aktuellen Pass gehoert (Pass 1:
  MSD-Treffer). Das GPU-Embedding selbst (`model.encode(..., batch_size=256)`) war dagegen schon
  sauber gebatcht. Die gemessenen 4,67 Songs/s im echten Lauf (Stufe 14) passen eher zu einem
  CPU-gebundenen als einem GPU-gebundenen Prozess.
- **Fix:** `process_stream()` filtert jetzt vektorisiert auf dem ganzen Pandas-DataFrame (Sprache,
  bereits-verarbeitete IDs via `~chunk["id"].isin(...)`), BEVOR einzelne Zeilen zu Dicts werden.
  Normalisierte (artist, title)-Keys werden nur einmal pro Kandidatenzeile berechnet und ueber ein
  neues `_norm_key`-Feld an `process_batch()` durchgereicht (vorher wurde `normalize_str()` an zwei
  Stellen redundant aufgerufen: einmal im alten `row_filter`, einmal nochmal in `process_batch()` fuer
  den Dedup-Check gegen `existing_key_set`). `process_stream(row_filter, state)` (Lambda-Parameter)
  wurde zu `process_stream(mode, state)` mit `mode="msd"`/`"all"` vereinfacht.
- **Verifikation:**
  1. Lokaler Logik-Test mit synthetischen Daten (6 Zeilen, Faelle: MSD-Treffer, kein Treffer,
     falsche Sprache, Dedup-Treffer, leere Lyrics, Treffer mit Akzenten) -- Ergebnis exakt identisch
     zur alten Logik (matched_msd, skipped_existing, processed, processed_id_set alle deckungsgleich).
  2. Echter Benchmark auf den ersten 500.000 Zeilen der lokal vorhandenen 9GB-`song_lyrics.csv`
     (nur Filter-Overhead gemessen, kein GPU-Embedding): **alt 46,7s vs. neu 34,1s, Faktor 1,37x**.
     Moderater, aber realer und risikofreier Gewinn (Verhalten nachweislich unveraendert) -- der
     verbleibende Zeitanteil steckt im inhaerenten Python-Unicode-Normalisieren pro Kandidatenzeile,
     das sich ohne groessere Umbauten kaum weiter vektorisieren laesst.
- **Nicht angefasst:** `scripts/kaggle_kernel_test/genius_embed_kernel_test.py` (die kleine
  Test-Variante) ist inzwischen ohnehin veraltet (kein `find_dir_containing()`-Fix aus Stufe 12/13
  uebernommen) und wurde nicht mit aktualisiert -- fuer einen erneuten Verifikations-Testlauf muesste
  sie zuerst wieder auf den aktuellen Stand des echten Kernels gebracht werden.
- **GPU-Typ-Empfehlung:** Kaggle weist den GPU-Typ (T4 x2 vs. P100) nicht per API waehlbar zu, nur
  ueber die manuelle Kernel-Session-Einstellung auf der Webseite (Sidebar "Accelerator"). **T4 x2
  empfohlen statt P100** -- P100 hat in Stufe 12 schon einen echten Kompatibilitaetsfehler verursacht
  (sm_60 nicht mehr unterstuetzt vom installierten PyTorch-Build, faellt auf CPU zurueck), T4 (Turing,
  sm_75) ist voll kompatibel und hat zusaetzlich Tensor Cores fuer schnelleres Embedding.

### Stufe 16: Pipeline-Status blieb bei "running" haengen (echter Bug, gefixt)

Beim Start des naechsten Kaggle-Laufs (Fortsetzung von Pass 1, Rest der ~787.000 verbleibenden
moeglichen MSD-Treffer) ueber das Frontend blieb die Pipeline-Status-Anzeige fuer den Schritt
"6. Kaggle-GPU-Lauf starten" dauerhaft bei `"status": "running"` haengen, mit einem unvollstaendigen
Log (endete nach "Upload successful: processed_genius_ids.parquet", die Zeilen "3/3: Stosse
Kaggle-Kernel an ..." und "Fertig." fehlten komplett) -- obwohl der zugehoerige lokale Python-Prozess
laut Prozessliste (`Get-CimInstance Win32_Process`) bereits gar nicht mehr existierte UND der Kernel
laut direkter Kaggle-API-Abfrage (`kernels status`) tatsaechlich erfolgreich auf `RUNNING` gewechselt
war -- der Kernel-Push hatte also geklappt, nur unsere lokale Status-Anzeige nicht.

- **Ursache (rekonstruiert, nicht 100% mit Log belegt, aber alle Symptome passen):**
  `run_pipeline()` in `app/main.py` liest den Subprozess-Output per `subprocess.Popen(..., text=True,
  bufsize=1, ...)` **ohne explizites `encoding=`** -- Python faellt dann auf die
  Locale-Standard-Kodierung des LESENDEN Prozesses zurueck (hier: der uvicorn-Serverprozess selbst,
  unter Windows i.d.R. `cp1252`), unabhaengig vom `PYTHONUTF8=1`, das nur im Kind-Prozess-Environment
  gesetzt wird. Enthaelt die Ausgabe von `kaggle kernels push` (oder einer anderen CLI-Ausgabe) ein
  Zeichen, das sich nicht nach `cp1252` dekodieren laesst, wirft `for line in process.stdout:` einen
  `UnicodeDecodeError` -- und weil dieser Hintergrund-Thread (`threading.Thread(..., daemon=True)`)
  keinerlei Exception-Handling hatte, stirbt der Thread lautlos. `pipeline_state` wird nie mehr
  aktualisiert und bleibt fuer immer bei `"running"` stehen, obwohl der eigentliche Subprozess (und
  ggf. sogar die eigentliche Aktion, hier der Kernel-Push) schon lange durch ist.
- **Fix:** `subprocess.Popen(...)` bekommt jetzt explizit `encoding="utf-8", errors="replace"` --
  kann also nie mehr an einem einzelnen unerwarteten Zeichen crashen. Zusaetzlich der komplette
  Block in `try/except Exception` gepackt: bei einem unerwarteten Fehler wird der Schritt jetzt als
  `"failed"` markiert (inkl. Fehlermeldung im Log) statt den Thread stillschweigend sterben zu lassen
  -- verhindert kuenftig JEDE Art von "haengt fuer immer bei running"-Symptom, nicht nur dieses eine.
- **Wichtig zu wissen (kein Bug, aber leicht verwechselbar):** die Meldung `"Fertig."` in
  `kaggle_start_run.py` bezieht sich NUR auf "Kernel wurde erfolgreich gestartet", NICHT auf
  "Ergebnisse sind importiert" -- das ist absichtlich so (siehe Stufe 11), der eigentliche Import
  passiert separat und viel spaeter in `kaggle_fetch_results.py`, sobald der (potenziell 8h lange)
  GPU-Lauf auf Kaggle selbst fertig ist.
- **Kaggle-API liefert keine Zwischen-Logs waehrend ein Kernel noch `RUNNING` ist** (getestet:
  `kernels_output()` mitten im Lauf aufgerufen -> leeres Ergebnis, kein Fehler). Das ist eine
  Kaggle-API-Einschraenkung, kein Problem unsererseits -- Logs sind erst nach `COMPLETE` (oder
  eventuell verzoegert auf der Kaggle-Webseite selbst) abrufbar.
- **Verifiziert:** Server neu gestartet, `/api/pipeline/status` zeigt wieder sauber `"idle"`, der
  laufende Kaggle-Kernel-Lauf selbst (unabhaengig vom lokalen Server) laeuft unbeeinflusst weiter
  (per `kernels status` bestaetigt: weiterhin `RUNNING`, sowohl vor als auch nach dem Server-Neustart).

### Stufe 17: Doppel-Import-Luecke bei wiederholtem Abholen gefunden und gefixt

Nutzerfrage: was passiert, wenn man einmal manuell importiert (Schritt 7) UND kurz danach der
automatische 30-Min.-Task denselben (immer noch als `COMPLETE` gemeldeten) Kernel nochmal abholt --
importiert das dann doppelt?

- **Antwort war: teilweise ja, echter Bug.** Kaggle behaelt fertige Ergebnis-Dateien serverseitig,
  auch nachdem sie einmal heruntergeladen wurden -- `kernels_output()` liefert bei jedem Aufruf
  erneut ALLE aktuell verfuegbaren Dateien, unabhaengig davon, ob wir sie schon mal hatten. Lokal
  werden verarbeitete Parquet-Dateien nach dem Import geloescht (`os.remove(path)`), das verhindert
  aber nur einen Doppel-Import INNERHALB eines Laufs, nicht einen komplett neuen Skript-Aufruf, der
  dieselben Dateien einfach erneut von Kaggle herunterlaedt.
  - **MSD-Treffer sind unkritisch:** `mongo_col.update_one({"_id": object_id}, ...)` auf eine feste,
    bereits bekannte `_id` ist idempotent -- zweimal ausfuehren aendert nichts.
  - **Neue Songs (kein MSD-Treffer) waren NICHT sicher:** `object_id = ObjectId(); insert_one(...)`
    erzeugt bei jedem Aufruf ein komplett neues Dokument mit zufaelliger `_id`, ohne vorher zu
    pruefen, ob dieser Song (per `genius_id`) schon importiert wurde -- ein zweiter Abholvorgang
    haette ein Duplikat-Dokument in Mongo UND doppelte Chunk-Vektoren in Milvus erzeugt.
- **Fix in `scripts/kaggle_fetch_results.py` (`import_results()`):** vor der Verarbeitung wird
  einmal die Menge aller bereits als "neuer Song" importierten `genius_id`s aus MongoDB geladen
  (`source: "genius_dataset"`). Songs ohne MSD-Treffer, deren `genius_id` schon in dieser Menge
  steht, werden jetzt uebersprungen (mit Zaehler `total_skipped_duplicates`, am Ende geloggt) statt
  erneut per `insert_one()` eingefuegt zu werden.
- **Verifiziert mit lokalem Test** (temporaere Mongo-Test-Collection, Fake-Milvus-Client, gleiche
  Parquet-Datei zweimal "importiert"): erster Lauf legt 1 Dokument an, zweiter Lauf (simulierter
  Re-Fetch) importiert 0 Songs und meldet "1 bereits importierte neue Songs ... uebersprungen" --
  am Ende genau 1 Dokument in der DB, kein Duplikat.

### Stufe 18: Dritter Kernel-Lauf komplett (CPU-Fallback, Pass 2 erstmals erreicht), Download-Resilienz-Fix, GPU-Typ-Vergleich

- **Dritter Kernel-Lauf lief komplett auf CPU** (`GPU verfuegbar und nutzbar: False` im Log --
  Kaggle wies wieder eine P100 zu, sm_60-Inkompatibilitaet wie in Stufe 12, `detect_usable_gpu()`
  hat korrekt auf CPU umgeschaltet). Trotzdem lief er in ca. 481 Minuten komplett durch **und
  erreichte zum ersten Mal ueberhaupt Pass 2** (Stufe 11/14 kamen nie ueber Pass 1 hinaus).
  Ergebnis: 29.443 neue MSD-Treffer + 37.517 komplett neue Songs (kein MSD-Bezug) = 66.960 Songs,
  164.961 (Pass 1) + weitere Chunks aus Pass 2.
- **Empirischer Fund (fuer den Vortrag interessant):** die tatsaechliche Schnittmenge zwischen
  MSD (Million Song Dataset) und dem oeffentlichen Genius-Lyrics-Datensatz ist ueberraschend klein
  -- bisher insgesamt nur ~163.986 von urspruenglich bis zu ~922.000 moeglichen MSD-Songs ohne
  Lyrics wurden im Genius-Datensatz gefunden (~17-18%). Bestaetigt dieselbe Beobachtung wie in
  Stufe 1 (490 von 1.005.731 mit dem kleinen 21-Kuenstler-Korpus), nur jetzt am grossen Datensatz.
- **Pass-2-Songs haben im Schnitt 2,6x so viele Chunks wie Pass-1-Songs** (5,69 vs. 14,67
  Chunks/Song, per MongoDB-Aggregation verifiziert) -- erklaert die niedrigere Pass-2-Durchsatzrate
  (Songs/s haengt an Chunk-Anzahl, nicht an Song-Anzahl). Kein Bug, Pass 2 nimmt unkuratierte
  Genius-Eintraege (Mixtapes, lange Tracks), waehrend Pass 1 nur "normale" MSD-Songs matched.
  Bewusst NICHT begrenzt/gekappt -- mehr Chunks = mehr inhaltliche Abdeckung, das ist gewollt.
- **Kritischer Bug im Abhol-Skript gefunden: einzelne beschaedigte Parquet-Dateien (0 Bytes)
  legten den KOMPLETTEN Import lahm.** Beim automatischen 30-Min.-Abholen (und bei zwei manuellen
  Wiederholungsversuchen) kamen wiederholt, aber an JEWEILS ANDERER Stelle (Datei 0019, dann 0115,
  dann 0088 in aufeinanderfolgenden Versuchen), einzelne 0-Byte-Dateien an -- vermutlich durch
  Unterbrechungen waehrend des Downloads (z.B. Laptop-Ruhezustand mitten im ~20-minuetigen
  Download). `pd.read_parquet()` auf einer solchen Datei wirft eine ungefangene Exception, die
  bisher den GESAMTEN Import abbrach und ALLE NACHFOLGENDEN (eigentlich guten) Dateien
  unverarbeitet liegen liess. **Fix:** `import_results()` in `scripts/kaggle_fetch_results.py`
  faengt Lese-Fehler pro Datei jetzt ab, druckt eine Warnung, und macht mit der naechsten Datei
  weiter -- betroffene Dateien werden NICHT geloescht, damit der naechste Aufruf sie automatisch
  per `force=True`-Redownload neu holt (Selbstheilung). Mit synthetischem Test verifiziert (gute
  Dateien vor UND nach einer kaputten werden weiterhin korrekt verarbeitet).
- **Wichtige Erkenntnis zur Effizienz:** `download_output()` laedt bei JEDEM Aufruf ALLE Dateien
  komplett neu (`force=True`, kein Resume) -- bei einem Fehlschlag mitten im Import muss der
  gesamte Download (~20 Min. fuer ~126 Dateien a 14MB) erneut von vorne laufen, nicht nur die
  fehlenden Dateien. Nicht behoben (Zeitdruck), aber dokumentiert als bekannte Ineffizienz.
- **Verifiziert nach dem Fix:** MongoDB-Zahlen (`matched + new == progress-Collection`) blieben nach
  mehreren Wiederholungsversuchen stabil bei 163.986 + 37.617 = 201.603, **0 doppelte `genius_id`s**
  per Aggregation bestaetigt -- der Duplikat-Schutz aus Stufe 17 UND der neue Resilienz-Fix greifen
  zusammen korrekt.
- **GPU-Typ-Empfehlung bestaetigt:** T4 x2 (Turing, Tensor Cores, voll kompatibel) ist P100 (Pascal,
  bereits zweimal inkompatibel aufgetreten) klar vorzuziehen -- Kaggle waehlt den Typ aber
  automatisch, nicht per API steuerbar, nur ueber die manuelle Kernel-Session-Einstellung auf der
  Webseite (nicht garantiert, dass das bei API-Pushes beruecksichtigt wird).
- **Vierter Kernel-Lauf gestartet (Version 5), transienter Kaggle-Server-Fehler dabei aufgetreten:**
  `kaggle datasets version` schlug einmal mit `400 Bad Request` bei
  `CreateDatasetVersion` fehl (Dateien waren bereits hochgeladen, nur der abschliessende
  Versions-Erstellen-Call wurde von Kaggles Server abgelehnt) -- beim direkten manuellen Retry
  (exakt derselbe Befehl) hat es sofort geklappt, war also ein einmaliger, voruebergehender
  Kaggle-Server-Haenger, kein reproduzierbarer Bug unsererseits. `kaggle kernels push` danach manuell
  nachgeholt (Version 5 erfolgreich), Status per API auf `RUNNING` verifiziert.

### Stufe 19: Kritischer Milvus-Duplikat-Bug gefunden und behoben (1,2 Mio. doppelte Vektoren)

Nutzerfrage "hat der Import in Milvus geklappt?" fuehrte zu einem systematischen Abgleich
Milvus-Zeilenzahl vs. MongoDB-`chunk_count`-Summe -- grosse Diskrepanz gefunden: Milvus hatte
**2.756.037 Zeilen**, MongoDB erwartete nur **1.542.267**. Stichprobe an einem bekannten
MSD-Treffer-Song bestaetigte: jeder `chunk_index` kam exakt **2x** vor.

- **Ursache:** Der Duplikat-Schutz aus Stufe 17 deckte nur den Mongo-`insert_one()`-Fall (neue
  Songs ohne MSD-Treffer) ab. Fuer MSD-Treffer ist `mongo_col.update_one()` zwar idempotent, aber
  der direkt danach folgende Milvus-Insert war es NICHT -- bei jedem erneuten Verarbeiten
  derselben Ergebnis-Datei (z.B. durch die wiederholten Fetch-Versuche in Stufe 18, ausgeloest
  durch die beschaedigten Dateien) wurden die Chunks eines bereits importierten MSD-Treffers
  jedes Mal erneut als komplett neue Zeilen in Milvus eingefuegt, ohne jegliche Pruefung.
- **Fix:** `import_results()` in `scripts/kaggle_fetch_results.py` nutzt jetzt EINE einheitliche
  Ausschluss-Menge (`already_processed_ids`, geladen aus der `genius_import_progress`-Collection,
  die BEIDE Faelle -- Treffer und neue Songs -- abdeckt) und ueberspringt bereits verarbeitete
  `genius_id`s komplett, VOR jeglichem Mongo- ODER Milvus-Schreibzugriff. Vorher wurde nur der
  Mongo-Insert-Fall separat abgesichert (`already_imported_new_ids`), das war zu eng gefasst.
- **Verifiziert mit synthetischem Test:** ein MSD-Treffer-Song wird beim zweiten Import-Aufruf
  jetzt korrekt komplett uebersprungen (0 Songs, 0 Chunks, keine neuen Milvus-Zeilen) statt wie
  vorher erneut alle Chunks einzufuegen.
- **Bereinigung der bereits entstandenen Duplikate:** Einmaliges Aufraeum-Skript (per
  `query_iterator`, da >16.384 Zeilen) gruppiert alle Zeilen nach `(mongo_id, chunk_index)` und
  loescht alles ausser der ersten Zeile pro Gruppe. Ergebnis: **exakt 1.213.770 doppelte Zeilen
  gefunden und geloescht** -- passt exakt zur vorher berechneten Diskrepanz (2.756.037 -
  1.542.267 = 1.213.770). Nach Bereinigung per `query_iterator`-Durchzaehlung verifiziert:
  **1.542.267 abfragbare Zeilen, exakt passend zur MongoDB-Erwartung.**
- **Nebenbefund:** `get_collection_stats()`/`describe_index()` zeigen nach einer Loeschung
  weiterhin die ALTE (zu hohe) `row_count` an, auch nach explizitem `flush()` -- Milvus loescht
  Zeilen zunaechst nur "weich" (Delete-Marker), echte Abfragen (`query()`/`query_iterator()`)
  filtern geloeschte Zeilen aber schon korrekt raus. Die Statistik-Funktionen aktualisieren sich
  erst nach einer (automatischen, nicht manuell ausgeloesten) Kompaktierung. **Merke fuer
  kuenftige Sessions:** bei Zweifeln an der Milvus-Zeilenzahl immer per `query_iterator()`
  durchzaehlen, nicht auf `get_collection_stats()` verlassen.

### Stufe 20: GPU-Typ jetzt tatsaechlich erzwingbar (`--accelerator NvidiaTeslaT4`)

Nach drei Laeufen in Folge mit P100-Zuweisung (CPU-Fallback) wurde nach einem Weg gesucht, den
GPU-Typ doch zu steuern -- entgegen der urspruenglichen Annahme aus Stufe 15/18 gibt es dafuer
tatsaechlich einen (undokumentierten) Hebel:

- `kaggle kernels push` hat ein verstecktes `--accelerator`-Flag (setzt intern ein `machine_shape`-
  Feld auf der API-Anfrage), das in `kernel-metadata.json` NICHT dokumentiert ist und in der
  lokalen `kaggle`-Paket-Hilfe auch keine gueltigen Werte auflistet ("allowed names are in an enum
  that is not currently included in kagglesdk").
- **Zwei Rateversuche fehlgeschlagen** (`GPU_T4X2`, `GpuT4x2`) -- beide wurden vom Server
  stillschweigend ignoriert (kein Fehler, aber auch keine Wirkung, `machine_shape` blieb beim
  generischen `"Gpu"`, weiterhin P100-Zuweisung).
- **Per Websuche gefunden und verifiziert:** der korrekte Wert ist **`NvidiaTeslaT4`**
  (dokumentiert in `github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md`, nicht im
  Python-`kaggle`-Paket selbst). Am Test-Kernel bestaetigt: `kernels pull` zeigt zwar weiterhin nur
  generisch `"machine_shape": "Gpu"` (die Metadaten-Ruecklese-Funktion scheint den spezifischen
  Sub-Typ nicht widerzuspiegeln, unzuverlaessiger Test), aber der TATSAECHLICHE Lauf zeigte im Log
  `"GPU verfuegbar und nutzbar: True"` **ohne** die sonst uebliche "Tesla P100 ... not compatible"-
  Warnung -- klarer Beweis, dass diesmal eine kompatible GPU (T4) zugewiesen wurde.
- **Fix:** `push_kernel()` in `scripts/kaggle_start_run.py` haengt jetzt automatisch
  `--accelerator NvidiaTeslaT4` an jeden `kernels push`-Aufruf an. Gilt ab sofort fuer jeden
  kuenftigen Lauf ueber unsere Automatisierung (Frontend-Pipeline UND manuelle CLI-Aufrufe ueber
  dieses Skript).
- **Erwarteter Effekt:** GPU-Embedding statt CPU-Fallback -- sollte den Durchsatz deutlich anheben
  (T4 hat Tensor Cores, war in fruehreren Analysen als klar ueberlegen gegenueber P100 identifiziert,
  siehe Stufe 15). Noch nicht an einem vollen 8h-Lauf verifiziert, nur am kurzen Test-Kernel.

### Stufe 21: T4-Fix funktioniert am echten Lauf, aber neues Problem: Festplatte auf Kaggle voll

Nach dem T4-Fix (Stufe 20) lief der naechste echte 8h-Lauf tatsaechlich auf einer T4 --
Durchsatz stieg von ~1,7-2,4 Songs/s (CPU) auf anfangs ueber 27 Songs/s, dann stabil auf
ca. 15-17 Songs/s (vermutlich Kaggle-typisches Burst-dann-Fair-Share-Verhalten bei kostenlosen
GPUs). Ergebnis bis zum Absturz: **1.014.884 Songs verarbeitet** (0 MSD-Treffer -- Pass 1 ist nach
4 Laeufen praktisch ausgeschoepft, alles Pass 2), verteilt auf ca. 1341 Ergebnis-Dateien.

- **Neuer Absturz-Grund (noch nie zuvor aufgetreten):** `OSError: [Errno 28] No space left on
  device` bei Minute 313 (nicht das 8h-Zeitlimit!). Weil die GPU so viel schneller ist, entsteht
  in derselben Zeit viel mehr Ausgabedaten als vorher -- `/kaggle/working/` hat ein Speicherlimit,
  das bei den langsameren CPU-Laeufen nie relevant war. Kernel-Status danach: `ERROR`.
- **Fix 1 -- `check_status()`/`main()` in `kaggle_fetch_results.py` akzeptiert jetzt auch
  `ERROR`-Status zum Abholen** (nicht nur `COMPLETE`): ein Absturz bedeutet nicht, dass keine
  Ergebnisse existieren -- alle vor dem Crash erfolgreich geschriebenen Dateien bleiben bei
  Kaggle abrufbar. Ohne diesen Fix waeren 1 Mio. Songs schlicht nie abgeholt worden.
- **Fix 2 -- Netzwerk-Resilienz beim Download:** bei ~1341 Dateien (mehrere GB) trat ein
  `ChunkedEncodingError`/`IncompleteRead` mitten im Download auf und hat den KOMPLETTEN
  bisherigen Fortschritt weggeworfen (kein Retry vorher). `download_output()` versucht jetzt
  pro Seite bis zu 5x mit 5s Pause, bevor aufgegeben wird.
- **Fix 3 -- `force=False` statt `force=True`:** bei so vielen Dateien waere ein Wiederholungs-
  versuch nach Fix 2 trotzdem sehr teuer gewesen, weil `force=True` bisher IMMER alles neu
  herunterlud, auch bereits erfolgreich geladene Dateien. Jetzt: 0-Byte-Dateien (von einem
  vorherigen Abbruch) werden vorher gezielt geloescht (damit sie neu geholt werden), alle
  anderen bereits vorhandenen Dateien werden per `force=False` uebersprungen -- macht
  Wiederholungsversuche bei grossen Downloads viel schneller (Resume statt Neustart).
- **Bekannte Grenze, noch nicht behoben:** der Kernel selbst hat noch keine Logik, um VOR dem
  Erreichen des Festplattenlimits sauber zu stoppen (nur das 8h-Zeitlimit wird geprueft, kein
  Diskspace-Check). Bei zukuenftigen T4-Laeufen mit noch mehr gefundenen Songs koennte das erneut
  auftreten -- Kandidat fuer einen kuenftigen Fix (`OUTPUT_FLUSH_SONGS` erhoehen hilft NICHT gegen
  das Speicherlimit selbst, nur gegen die Anzahl der Dateien).

### Stufe 22: Kritischer Milvus-Massen-Duplikat-Bug durch parallel laufende Fetch-Prozesse (Mio. doppelte Vektoren)

Deutlich schwerwiegendere Wiederholung des Stufe-19-Problems, mit anderer Ursache:

- **Ursache:** zwei Instanzen von `scripts/kaggle_fetch_results.py` liefen gleichzeitig (ein manueller
  Aufruf + der Windows-Task-Scheduler-Lauf aus Stufe 14, oder zwei ueberlappende manuelle Neustarts).
  Jede Instanz haelt ihre eigene In-Memory-Momentaufnahme der bereits verarbeiteten `genius_id`s (siehe
  Stufe 17/19-Fix) -- lief eine zweite Instanz parallel, sah sie diese Menge nicht aktualisiert und
  importierte dieselben "neuen" Songs unabhaengig nochmal. Der Stufe-19-Fix (Ausschlussmenge aus der
  DB laden) schuetzt nur INNERHALB eines einzelnen Skriptlaufs, nicht gegen zwei gleichzeitige Laeufe.
- **Fix:** Datei-Lock-Mutex ergaenzt (PID-Datei-basiert). `LOCK_FILE = .kaggle_fetch_results.lock`,
  `_pid_is_alive(pid)` (prueft ueber `tasklist /FI "PID eq {pid}"`, ob der Prozess der gespeicherten
  PID noch laeuft), `acquire_lock_or_exit()`/`release_lock()` umschliessen jetzt den kompletten
  `main()`-Ablauf. Eine zweite Instanz beendet sich sofort, statt parallel zu importieren.
- **Ausmass:** die Collection wuchs dadurch auf **15+ Mio. Zeilen** (statt der erwarteten ca. 2-4 Mio.)
  -- deutlich groesser als der Stufe-19-Vorfall, und die eigentliche Ursache fuer die Speicherkrise in
  Stufe 23.

### Stufe 23: Milvus-Speicherkrise — Collection wegen Groesse nicht mehr ladbar, vier gescheiterte Fixversuche, Rebuild-Entscheidung

Durch den Duplikat-Bug aus Stufe 22 war die Milvus-Collection auf 15+ Mio. Zeilen angewachsen. Symptom:
die Collection liess sich nicht mehr laden (`"load segment failed, OOM if load, ... thresholdFactor =
0.9"` -- der Query-Node verweigert das Laden, wenn der geschaetzte Speicherbedarf 90% des konfigurierten
Limits ueberschreitet). Kritisch: **sowohl Suche ALS AUCH Loeschen erfordern zwingend den `Loaded`-Status**
(per Test verifiziert: `delete` auf eine ungeladene Collection gibt `code=101 "collection not loaded"`)
-- ein gezieltes "einfach mal 500k Songs zufaellig loeschen ohne alles zu laden" (Nutzerfrage) war damit
technisch nicht moeglich.

- **Nutzer-Prioritaetsentscheidung (wichtig fuer kuenftige Sessions):** semantische Suche IST die
  Abschlussleistung fuer die Praktikums-Abgabe, keine Nebensache -- der Nutzer hat explizit angewiesen,
  dieses Problem sofort zu loesen statt es zu verschieben oder nur MongoDB-seitig weiterzuarbeiten.
- **Vier gescheiterte Fixversuche in Folge** (jeweils ueberprueft, dann verworfen):
  1. `mmap.enabled=True` nur auf dem Index gesetzt (`alter_index_properties`) -- reichte nicht,
     Abstuerze bei neuen Schreibzugriffen gingen weiter.
  2. WSL2-Speicherlimit von 8GB auf 10GB erhoeht (`.wslconfig`, `wsl --shutdown`) -- reichte nicht;
     der von Milvus geschaetzte Speicherbedarf skalierte proportional MIT dem verfuegbaren Speicher
     mit (von ca. 8300MB/7946MB-Limit auf ca. 10850MB/9950MB-Limit) -- Hinweis darauf, dass Milvus bei
     mehr verfuegbarem Speicher mehr Lade-Parallelitaet nutzt, nicht dass ein fester Bedarf existiert.
  3. HNSW-Index gedroppt, FLAT-Index (Brute-Force, sollte leichter sein) neu angelegt -- stuerzte
     trotzdem mit demselben OOM-Muster ab, bewies, dass die Roh-Datenmenge das Problem war, nicht die
     Index-Komplexitaet.
  4. `mmap.enabled=True` zusaetzlich auch auf dem FLAT-Index gesetzt (fehlte vorher) -- stuerzte
     ebenfalls weiter ab.
- **Finale Entscheidung:** Laden/Deduplizieren der aufgeblaehten Collection aufgegeben. Stattdessen
  kompletter sauberer Neuaufbau: Collection droppen, MongoDB bereinigen (alle `genius_dataset`-Docs
  loeschen, `genius_dataset_matched`-Docs auf "braucht wieder Lyrics" zuruecksetzen), Collection neu
  anlegen (mmap von Anfang an auf Feld- UND Index-Ebene gesetzt), **mit expliziter Nutzer-Vorgabe: diesmal
  weniger Songs insgesamt laden, um das Problem nicht erneut zu provozieren** -- feste Obergrenze
  `MAX_FILES = 600` Parquet-Dateien (~300k Songs Zielgroesse) in `scripts/rebuild_milvus_clean.py`.

### Stufe 24: Rebuild durchgefuehrt — gedeckelter Reimport, Resume-Skript mit Retry-Logik, erfolgreich abgeschlossen

- `scripts/rebuild_milvus_clean.py`: `clean_mongo()` (loeschte 1.691.777 `genius_dataset`-Docs, setzte
  163.986 `genius_dataset_matched`-Docs zurueck, leerte 1.272.197 Eintraege der Progress-Collection),
  `recreate_collection()` (Collection gedroppt, mit identischem Schema wie `embed_lyrics_milvus.py` neu
  angelegt, `mmap.enabled=True` sofort auf `embedding`- und `chunk_text`-Feld UND Index gesetzt, geladen).
  Lief durch `clean_mongo()` und `recreate_collection()`, stuerzte dann in `import_capped()` bei ca.
  275-300/600 Dateien mit einem nicht abgefangenen Milvus-RPC-Fehler ("Proxy is not ready yet" / Stream
  removed) ab -- dieses Skript hatte noch keine Retry-Logik.
- **`scripts/resume_capped_import.py` ergaenzt** (statt komplett neu zu starten und die bereits sicher
  importierten ~2,24 Mio. Zeilen zu verlieren): ueberspringt bereits importierte `genius_id`s (per
  MongoDB-Abfrage ermittelt), `with_retry()`-Wrapper (8 Versuche, 10s Pause) um jeden
  Milvus-`insert()`-Aufruf. Selbstheilte danach mehrfach durch transiente RPC-Fehler
  (`DeadlineExceeded`, "Proxy is not ready yet") ohne abzustuerzen.
- **Ein Lauf des Resume-Skripts stoppte trotzdem einmal ganz** (bei 575/600 Dateien): ein
  `grpc._channel._InactiveRpcError` ("Stream removed") liess den gRPC-Kanal des Clients dauerhaft
  ungueltig werden ("Cannot invoke RPC on closed channel!") -- das ist NICHT durch Retries auf demselben
  Client-Objekt behebbar, da der Kanal selbst kaputt ist, nicht nur der einzelne Request. Ursache war
  keine echte Beschaedigung des Milvus-Containers (kein OOM-Kill, `RestartCount` blieb stabil bei 13,
  Container lief durchgehend weiter) -- vermutlich eine kurzzeitige Proxy-Ueberlastung durch die hohe
  CPU-Last (135%) waehrend des Imports. **Fix war simpel: das (unveraendert idempotente) Resume-Skript
  einfach erneut gestartet** -- ein frischer `MilvusClient` verbindet sich neu, bereits importierte
  Songs werden uebersprungen (298.200 in < 1 Minute), die restlichen 25 Dateien liefen sauber durch.
- **Endergebnis:** **4.256.659 Zeilen in Milvus**, **306.842 `genius_dataset`-Songs in MongoDB**
  (298.200 aus dem ersten Teil-Lauf + 8.642 aus dem abschliessenden Nachlauf). Milvus stabil, keine
  weiteren OOM-Abstuerze seit dem Rebuild.
- **Bekannter, noch nicht behobener Datenverlust:** die 163.986 vorher MSD-gematchten Songs wurden durch
  `clean_mongo()` auf "braucht wieder Lyrics" zurueckgesetzt (Erwartung: werden beim gedeckelten Reimport
  automatisch neu markiert). Das aktuell lokal vorhandene Parquet-Datenmaterial (aus dem juengsten
  Kaggle-Lauf) besteht aber zu 100% aus Pass-2-Songs (0 MSD-Treffer durchgehend, per Kernel-Log
  bestaetigt) -- die Original-Parquet-Dateien der ersten beiden Kaggle-Laeufe (die die MSD-Treffer
  enthielten) sind lokal bereits geloescht (vermutlich durch die alte Version von
  `kaggle_fetch_results.py`, vor dem "Dateien nach Verarbeitung nicht mehr loeschen"-Fix aus Stufe 18/21).
  **Stand: 0 von 163.986 vorher gematchten Songs haben aktuell wieder Lyrics/Embeddings.** MongoDB
  verfolgt sie korrekt als "brauchen Lyrics", ein kuenftiger Kaggle-Pass-1-Lauf wuerde sie automatisch
  wieder finden -- **noch nicht gestartet, kein Termin dafuer festgelegt.** Semantische Suche selbst
  funktioniert vollstaendig fuer die 306.842 aktuell vorhandenen Songs (per curl verifiziert, s.u.).

### Stufe 25: Genius-Style-Frontend-Redesign (Lyrics-Detailansicht)

Nutzerwunsch: die Song-Detailansicht soll wie auf genius.com aussehen -- Lyrics prominent im
Hauptbereich, rechts eine vertikale Liste aehnlicher Songs mit den naechstliegenden Lyric-Ausschnitten.

- **Backend (`app/main.py`):** `get_song_chunks()` (holt alle Chunks eines Songs per
  `milvus_client.query(filter='mongo_id == "..."')`, sortiert nach `chunk_index`), `reconstruct_lyrics()`
  (fuegt die ueberlappenden Chunks zu einem lesbaren Volltext zusammen -- schneidet dabei die ersten
  `CHUNK_OVERLAP_WORDS` Woerter jedes Folge-Chunks ab, da Chunks sich um diese Anzahl Woerter
  ueberlappen, siehe Chunking-Strategie aus Stufe 8). `similar_to_song()` liefert jetzt zusaetzlich ein
  `lyrics`-Feld im Response.
- **Frontend (`app/static/index.html`):** Detail-Modal auf 2-Spalten-Grid umgebaut (`max-w-6xl` statt
  `max-w-lg`) -- links Titel/Metadaten/Genre-Badges + voller Lyrics-Text (`textContent`, kein
  `innerHTML`, siehe XSS-Konvention aus Stufe 6), rechts eine scrollbare, vertikale Karten-Liste
  aehnlicher Songs mit Score + Lyric-Ausschnitt pro Karte.
  **Suche als Erklaerung fuer die Verzoegerung:** die Suche und der Detail-Endpoint waren beim ersten
  Test nach dem Server-(Neu-)Start langsam (Modell-Kaltstart), NICHT wegen eines Codefehlers -- direkter
  Test der zugrundeliegenden Milvus-Query (ohne Modell-Overhead) zeigte 0,07s fuer 17 Chunks.
- **Verifiziert per curl** nach Abschluss des Rebuilds (Stufe 24): `/api/search?text=...` liefert
  semantisch sinnvolle Treffer, `/api/songs/{id}/similar` liefert vollstaendigen, korrekt
  rekonstruierten Lyrics-Text sowie die Liste aehnlicher Songs. **Visueller Browser-Test durch den
  Nutzer steht noch aus** (bekannte Einschraenkung, siehe Abschnitt 7B: kein automatisierter
  Screenshot-Test auf dieser Maschine moeglich).

### Stufe 26: Laptop-Krise — fremder Hadoop-Stack, Docker-VHDX-Speicherplatz, zweiter Milvus-Duplikat-Vorfall

Nutzer meldete "Laptop stirbt, RAM voll" + "Festplatte fast voll" kurz nach den Docker/Milvus-Arbeiten
aus Stufe 22-25. Mehrere unabhaengige Ursachen gefunden und behoben:

- **Fremder `auf11-hadoop`-Stack** (5 Hadoop-Container einer anderen Aufgabe) kam automatisch mit hoch,
  weil `wsl --shutdown` (fuer eine `.wslconfig`-Aenderung) beim Neustart ALLE Container mit
  `restart: unless-stopped` projektuebergreifend resumed, nicht nur die eigenen. Wiederholt aufgetreten
  bei jedem weiteren `wsl --shutdown`/Docker-Desktop-Neustart in dieser Session -- **muss jedes Mal
  manuell erneut geprueft und gestoppt werden** (`docker ps`, Spalte `com.docker.compose.project`).
- **Docker-VHDX-Datei (`docker_data.vhdx`) waechst dynamisch und schrumpft nie von selbst:** war auf
  564GB angewachsen bei nur ~283GB echter Docker-Nutzung (Rest = Blaehung durch Milvus-Neuladen/
  -Kompaktierung nach dem Rebuild aus Stufe 24). Fix: Docker/WSL stoppen, `diskpart` (`select vdisk` /
  `attach vdisk readonly` / `compact vdisk` / `detach vdisk`) als Administrator -- braucht UAC-Bestaetigung,
  nicht automatisierbar ohne Nutzerinteraktion. **Wichtige Erkenntnis:** ein einzelner Kompaktierungs-
  Durchgang reicht nicht, wenn vorher kein `fstrim` im WSL-Dateisystem lief -- Windows kann nur Bloecke
  zurueckholen, die Linux als "frei" markiert hat. Erster Durchgang (nur die kleine, fast leere
  Docker-Utility-Distro getrimmt) brachte nur 564GB->477GB. Erst ein zweiter Durchgang, bei dem VORHER
  `wsl -d docker-desktop -- fstrim -av` bei laufendem Docker Desktop ausgefuehrt wurde (trimmt die echte
  Datenplatte unter `/mnt/docker-desktop-disk`, nicht nur die kleine Utility-Distro), brachte die Datei
  auf 309GB runter (283GB frei -> 236GB nach erneutem Wachstum durch weitere Milvus-Aktivitaet -> 236GB
  frei final). Jeder Kompaktierungs-Durchgang dauert bei grossen Dateien 20-70+ Minuten (I/O-gebunden,
  Fortschritt ueber "X Prozent bearbeitet" im diskpart-Log verfolgbar, Dateigroesse aendert sich erst
  bei 100%, kann zwischenzeitlich sogar WACHSEN durch Umsortierungs-Scratch-Space).
  **Fuer die Zukunft empfohlen (noch nicht eingerichtet):** WSL's "Sparse VHD"-Feature
  (`wsl --manage <distro> --set-sparse true`) schrumpft die Datei laufend automatisch waehrend der
  Nutzung -- wuerde manuelles Kompaktieren kuenftig ueberfluessig machen. Nutzer wollte das spaeter in
  Ruhe einrichten, noch nicht umgesetzt.
- **Zweiter Milvus/Mongo-Duplikat-Vorfall (unabhaengig von Stufe 22):** der Windows-Scheduled-Task
  `LyricsSimilarity-KaggleFetch` (30-Min.-Automatik aus Stufe 14) lief die ganze Zeit ueber im
  Hintergrund weiter, waehrend an Docker/VHDX gearbeitet wurde. Da die lokalen Genius-Parquet-Dateien
  unveraendert vorhanden sind, aber die `genius_import_progress`-Collection durch den Notfall-Rebuild
  (Stufe 24) geleert wurde OHNE dass die dortigen Custom-Skripte (`resume_capped_import.py`) sie
  nachgepflegt haetten, sah der Task alle 600 Dateien faelschlich als "noch nicht verarbeitet" an und
  importierte alle 306.842 Songs ein zweites Mal (501.097 Mongo-Dokumente, nur 306.842 eindeutige
  `genius_id`, 194.255 Duplikate; Milvus entsprechend auf ~7,5 statt ~4,26 Mio. Zeilen aufgeblaeht).
  **Fix:** Scheduled Task gestoppt UND deaktiviert (`Disable-ScheduledTask`), zwei noch laufende
  `kaggle_fetch_results.py`-Prozesse manuell beendet, Lock-Datei aufgeraeumt. **Der Task bleibt bewusst
  deaktiviert**, bis entweder die Progress-Collection-Pflege in Custom-Rebuild-Skripten nachgezogen wird
  ODER der Nutzer ihn gezielt fuer einen neuen Kaggle-Lauf wieder aktiviert.
- **Nutzer-Entscheidung (wichtig fuer alle kuenftigen Sessions):** die aktuelle Datenbankgroesse ist die
  Obergrenze fuer diesen Laptop (nur 15,7GB RAM total, 10GB an WSL2 vergeben). Neue Daten duerfen nur
  noch im Austausch gegen das Loeschen alter Daten hinzugefuegt werden, nicht mehr unbegrenzt --
  siehe Claude-Memory `project_db_size_at_laptop_limit`.

### Stufe 27: Duplikate aus Stufe 26 bereinigt + fehlender 21-Kuenstler-Korpus wiederhergestellt

Zwei getrennte, aber zusammenhaengende Bugs vom Nutzer gemeldet und behoben:

- **`scripts/dedup_genius_duplicates.py`** (neu): findet Duplikat-Gruppen (`source=genius_dataset`,
  gleiche `genius_id`, `count>1`) per Aggregation, behaelt pro Gruppe die aelteste ObjectId (zuerst
  importierte Kopie), loescht den Rest sowohl in MongoDB (`delete_many`) als auch die zugehoerigen
  Milvus-Chunks (batchweise `mongo_id in [...]`-Filter, 500er-Batches). **Ergebnis: 194.255 Duplikate
  entfernt**, MongoDB `genius_dataset` danach exakt 306.842 Dokumente = 306.842 eindeutige `genius_id`
  (verifiziert). Milvus `get_collection_stats()` zeigt danach weiterhin kurzzeitig die alte, zu hohe
  Zahl (bekanntes Soft-Delete-Verhalten, siehe Stufe 19) -- echte Abfragen filtern schon korrekt.
- **Nutzer-Bugreport: Strophe aus "Goodbyes" (Post Malone) liefert wieder keinen Treffer** -- derselbe
  Song, der schon in Stufe 8 als Testfall diente. **Ursache diesmal ganz anders:** der komplette
  urspruengliche 21-Kuenstler-Korpus (5.983-6.177 Songs) hat in Milvus **0 Zeilen mehr** (Stichprobe:
  50/50 Songs ohne jegliche Chunks), obwohl MongoDB sie weiterhin als `lyric_embedded: True` fuehrt.
  Grund: der Notfall-Rebuild in Stufe 23/24 hat die komplette Milvus-Collection gedroppt und nur den
  gedeckelten Genius-Import zurueckgespielt -- der urspruengliche, mit `embed_lyrics_milvus.py`
  eingebettete 21-Kuenstler-Korpus wurde dabei nie wieder eingespielt.
  **Fix -- `scripts/reembed_curated21.py`** (neu): laedt `merged.csv` wie das Original-Skript, matched
  gegen MongoDB, prueft aber vorher batchweise (per `mongo_id in [...]`), welche Songs schon Vektoren
  in Milvus haben (idempotent bei Wiederholung), und fuegt nur die fehlenden neu ein -- **OHNE** die
  Collection zu droppen (im Gegensatz zum Original-Skript, das das bei jedem Lauf tut). **Ergebnis:
  6.124 Songs neu eingebettet, 59.345 neue Chunks.** Verifiziert: "Goodbyes" liefert jetzt Score 0,81
  als Top-Treffer fuer die exakte gemeldete Strophe.
- **Lyrics-Rekonstruktions-Bug gefunden und gefixt** (Nebenfund beim Debuggen des Goodbyes-Falls,
  Nutzer meldete verdoppelten Text am Ende eines kurzen Lincoln-Briefs): `reconstruct_lyrics()` in
  `app/main.py` schnitt die Ueberlappung (`CHUNK_OVERLAP_WORDS`) nur ab, wenn ein Folge-Chunk MEHR
  Woerter als die Ueberlappung hatte (`len(words) > CHUNK_OVERLAP_WORDS`). Ist der letzte Chunk eines
  kurzen Songs KUERZER ODER GLEICH der Ueberlappung (haeufig bei kurzen Texten), bestand er komplett
  aus bereits vorhandenem Text, wurde aber trotzdem UNGESCHNITTEN angehaengt -> die letzten ~20 Woerter
  erschienen doppelt. Fix: Ueberlappung wird jetzt IMMER abgeschnitten; wird der Rest dadurch leer,
  wird der Chunk komplett uebersprungen statt dupliziert angehaengt.
- **Fehldiagnose beim Debuggen (Lehre fuer kuenftige Sessions):** waehrend des Re-Embed-Laufs erschienen
  zwei `python.exe`-Prozesse mit identischer Kommandozeile (`.venv`- und System-Python), was faelschlich
  als "zweiter, konkurrierender Lauf" (analog zu Stufe 22) interpretiert und einer davon gekillt wurde --
  das killte tatsaechlich den eigenen laufenden Job (ein bekanntes Windows-Multiprocessing-Artefakt bei
  torch/sentence-transformers, kein echtes Duplikat). Musste neu gestartet werden. Siehe Claude-Memory
  `feedback_torch_multiproc_lookalike` fuer die Unterscheidungsregel.

### Stufe 28: Kuenstler-Tab und Song-Detailansicht grundlegend ueberarbeitet

Nutzer-Klarstellung zum Redesign aus Stufe 25: Song-Detail sollte KEIN Popup/Modal sein, sondern wie
eine normale Website-Seite aussehen; Kuenstler-Tab sollte ALLE Kuenstler mit Lyrics zeigen (aktuell
49.214), nicht nur die 21 kuratierten oder nur bei aktiver Suche.

- **Neuer Endpoint `GET /api/artists/all`** (`app/main.py`): durchsucht/blaettert durch ALLE Kuenstler
  mit `lyric_embedded: True` per Aggregation (`$group` nach `artist_name`, `song_count`), Standard-
  sortierung nach Song-Anzahl absteigend (`$sort: {song_count: -1, _id: 1}`), Praefix-Regex (`^...`)
  bei aktiver Suche (nutzt den bestehenden `artist_name`-Index), `offset`/`limit` fuer Pagination.
  Genre/Land aus der `artists`-Collection (die 21 kuratierten) werden per Namens-Lookup gemerged, wo
  vorhanden. **Bug gefunden:** Kuenstlernamen mit Sonderzeichen (`!!! (Chk Chk Chk)`, `"Big" Mac
  McCann`) lieferten beim Anklicken keine Songs, weil `/api/songs?artist=...` den Namen ungeschuetzt
  in eine Mongo-Regex einsetzte -- Klammern/Anfuehrungszeichen wurden als Regex-Syntax interpretiert.
  Fix: `re.escape()` auf `q` (Titel) UND `artist` in `search_songs()` angewendet.
  **Datenqualitaets-Beobachtung:** nach Sortierung nach Song-Anzahl stehen Autoren/Dichter (Lincoln,
  Tolstoi, Dickens, Emily Dickinson) ganz oben, weil der Genius-Datensatz auch Literatur/Gedichte
  enthaelt (Kategorie `misc`, ~26% aller Songs) und einzelne Werke in sehr viele "Song"-Kapitel
  zerstueckelt sind (z.B. "War and Peace" = 1.887 Eintraege). Kein Bug, aber optisch auffaellig --
  Genre-Verteilung insgesamt: rap 34%, misc 26%, rock 18%, pop 15%, country 4%, r&b 2%. Nutzer wollte
  vorerst nichts filtern.
- **Frontend (`app/static/index.html`):**
  - Kuenstler-Tab: Suchfeld + `artists-grid` + Zurueck/Weiter-Pagination (60 pro Seite,
    `loadArtistsPage()`), ersetzt die statische 21-Kuenstler-Karte.
  - **Detail-Modal komplett entfernt** (`#modal-backdrop`/`#modal-panel` geloescht), ersetzt durch
    eine echte Seiten-Section `#panel-song` (wie `panel-search`/`panel-artists`/etc.), die per
    `setTab("song")` ein-/ausgeblendet wird -- kein Overlay/Backdrop mehr, "← Zurueck"-Button navigiert
    zum vorherigen Tab (`tabBeforeSong`-Statusvariable, per `currentTab()`-Helper ermittelt). Inhalt
    (Titel/Metadaten/Lyrics links, vertikale Liste aehnlicher Songs rechts) unveraendert aus Stufe 25
    uebernommen, nur der Container getauscht.
- **Verifiziert per curl:** `/api/artists/all` liefert sortierte/gefilterte Listen korrekt, Sonderzeichen-
  Kuenstler liefern jetzt ihre Songs. JS-Syntax per `node --check` validiert.

### Stufe 29: Race-Condition-Bug in der Freitext-Suche gefunden und gefixt

**Nutzer-Beobachtung:** bei schnell aufeinanderfolgenden Suchanfragen unterschiedlicher Laenge (z.B.
erst eine lange Strophe, dann eine kuerzere Zeile) blieb manchmal ein "veraltetes" Ergebnis stehen,
unabhaengig davon ob die neue Eingabe laenger oder kuerzer war.

- **Ursache:** `/api/search` embedded den Query-Text serverseitig (`model.encode()`), wobei laengere
  Texte in mehrere 60-Wort-Chunks zerlegt werden (mehr Embedding-/Milvus-Suchvorgaenge = messbar
  laengere Serverzeit). Der Enter-Such-Handler im Frontend (`searchInput.addEventListener("keydown")`)
  hatte keinerlei Schutz gegen ueberlappende Anfragen: startete der Nutzer eine zweite (kuerzere,
  schnellere) Anfrage, waehrend die erste (laengere, langsamere) noch lief, konnte die spaeter
  eintreffende, aber zu einer AELTEREN Eingabe gehoerende Antwort das bereits angezeigte, aktuellere
  Ergebnis ueberschreiben -- klassische Out-of-Order-Response-Race-Condition.
- **Fix:** Sequenz-Zaehler (`searchRequestId`) in `app/static/index.html` -- jede Anfrage bekommt beim
  Start eine ID, die Antwort wird nur noch gerendert, wenn diese ID beim Eintreffen weiterhin die
  aktuellste ist (kein neuerer Request wurde zwischenzeitlich gestartet). Sonst wird die Antwort
  stillschweigend verworfen.

### Stufe 30: Systematische Genauigkeits-Analyse der Freitext-Suche + verifizierte Demo-Beispiele fuer den Vortrag

Nutzerwunsch: pruefen, ab welcher Eingabelaenge die Suche ungenau wird, und einschaetzen ob das fuer
die Abgabe vertretbar ist. Systematischer Test mit Praefixen abnehmender Laenge derselben bekannten
Strophe ("Goodbyes", Post Malone, exakter Milvus-Chunk-Text als Ausgangspunkt):

| Laenge | Rang "Goodbyes" | Score |
|---|---|---|
| 40 Woerter | **#1** | 0,816 |
| 30 Woerter | **#1** | 0,773 |
| 25 Woerter und kuerzer | nicht mehr in Top-10 | -- |
| voller 59-Woerter-Text (2 Themen gemischt) | nicht in Top-26 | -- |

- **Kippschwelle liegt bei ca. 25-30 zusammenhaengenden Woertern** zu EINEM Thema. Haengt direkt mit
  der Design-Entscheidung `MIN_CHUNK_WORDS=15` (Stufe 8) zusammen -- kuerzere Chunks existieren im
  Korpus gar nicht als eigenstaendige Eintraege, kurze Anfragen werden also strukturell gegen "zu
  lange" gespeicherte Chunks verglichen.
- **Ueberraschender Nebenbefund:** der VOLLE Strophentext (59 Woerter, deckt zwei unterschiedliche
  Gedanken ab -- Kurt-Cobain-Vergleich + generischer "shut up"-Hook) schnitt schlechter ab als die
  40-Woerter-Teilmenge. Grund: Sentence-Embeddings mitteln ueber den gesamten Text; die generische
  Phrase "don't tell me to shut up" zieht das gemittelte Embedding weg vom spezifischen Inhalt hin zu
  generischen "Shut Up"-Songs (Top-Treffer bei vollem Text: Titel mit "Shut Up" von R. Kelly, Ariana
  Grande, Not Maj, etc.). Kein Bug -- bekanntes Verhalten gemittelter Satz-Embeddings bei
  Mehrthema-Texten, `aggregate_hits()` selbst wurde geprueft und ist korrekt.
- **Einschaetzung: vertretbar fuer die Abgabe.** Das ist normales, erwartbares Verhalten fuer
  *semantische* (nicht Keyword-)Suche und eine gute Erkenntnis fuers Vortrags-Fazit: "Die Suche
  funktioniert zuverlaessig ab einer zusammenhaengenden Strophe (~25-30 Woerter, ein Thema); kuerzere
  oder thematisch gemischte Eingaben liefern zunehmend generische, aber semantisch plausible Treffer."
  Reiht sich gut in die bereits dokumentierte Chunking-Analyse aus Stufe 8 ein.
- **Zwei verifizierte Demo-Beispiele fuer den Vortrag** (echte Umschreibungen OHNE Original-Wörter,
  beide per curl gegen `/api/search` bestaetigt):
  1. **Reine Konzept-Verknuepfung, kein Song-Kontext, nur eine Personen-Umschreibung ohne Namen:**
     Umschreibung: *"The lead singer of that famous grunge band from Seattle who took his own life in
     1994."* (kein "Kurt", kein "Cobain", kein "Nirvana" im Text) → findet **"Kurt Cobain - Rolling
     Stone Interview 10/25/93"** auf **Platz 1** (Score 0,581) -- ein echtes Interview-Transkript im
     Korpus, rein ueber die inhaltliche Beschreibung der Person gefunden. Sauberster Beleg fuer
     Konzeptverstaendnis statt Keyword-Matching, weil die Umschreibung nicht mal aus einem Songtext
     stammt, sondern komplett frei formuliert ist.
  2. **Exakter Song-Rueckfund per Umschreibung:** Original (Taylor Swift, "Forever & Always"): *"And I
     stare at the phone, he still hasn't called and then you feel so low you can't feel nothing at
     all"*. Umschreibung: *"I keep looking at my phone, waiting, but he never calls. That silence
     makes me feel completely numb inside, like I can't feel anything at all anymore."* → findet
     **"Forever & Always"** (alle 3 im Korpus vorhandenen Versionen) auf den Plaetzen 2, 4 und 5 --
     ganz ohne ein einziges Original-Wort. Empfehlung: dieses Beispiel live im Vortrag vorfuehren, es
     ist der ueberzeugendste Beleg fuer echte Semantik statt Keyword-Matching.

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

1. **163.986 vorher MSD-gematchte Songs haben aktuell keine Lyrics/Embeddings mehr** (Datenverlust durch
   den Milvus-Rebuild in Stufe 23/24). MongoDB verfolgt sie korrekt als "brauchen wieder Lyrics", aber die
   noetigen Original-Parquet-Quelldateien sind lokal geloescht. Einzige Wiederherstellungsoption: ein neuer
   Kaggle-**Pass-1**-Lauf (findet gezielt MSD-Treffer, siehe Stufe 11) — **noch nicht gestartet, kein Termin
   festgelegt.** Semantische Suche selbst ist davon nicht beeintraechtigt (funktioniert vollstaendig fuer die
   aktuell vorhandenen ~306.000 Songs), nur diese Teilmenge fehlt im Korpus. Der automatische
   Kaggle-Fetch-Scheduled-Task ist seit Stufe 26 **bewusst deaktiviert** — muss vor einem neuen Kaggle-Lauf
   erst wieder aktiviert werden (`Enable-ScheduledTask -TaskName "LyricsSimilarity-KaggleFetch"`), und die
   Progress-Collection-Pflege muesste dafuer erst nachgezogen werden (siehe Stufe 26/27, sonst droht erneut
   ein Doppel-Import).
2. **WSL Sparse-VHD-Feature noch nicht eingerichtet** (`wsl --manage docker-desktop --set-sparse true`) —
   wuerde das manuelle `diskpart compact`-Prozedere aus Stufe 26 (dauert 20-70+ Min., braucht UAC) kuenftig
   ueberfluessig machen, indem die Docker-VHDX-Datei laufend automatisch schrumpft. Nutzer wollte das in
   Ruhe nachholen, noch nicht umgesetzt.
3. **Genius-Style-Frontend (Stufe 25/28, Song-Detailseite + paginierter Kuenstler-Tab) noch nicht vom
   Nutzer im Browser visuell final bestaetigt** — alle Endpoints/JS-Syntax verifiziert, aber kein
   Screenshot-Test (kein `chromium-cli` auf dieser Maschine, vom Nutzer als unverhaeltnismaessig abgelehnt).
4. **Datenqualitaet "misc"-Kategorie im Kuenstler-Tab:** nach Sortierung nach Song-Anzahl (Stufe 28) stehen
   Autoren/Dichter (Lincoln, Tolstoi, Dickens) ganz oben, weil der Genius-Datensatz auch Literatur/Gedichte
   enthaelt und einzelne Werke in sehr viele "Song"-Kapitel zerstueckelt sind. **Nutzer wollte vorerst nichts
   filtern** — als Option offen: `genre_tag != "misc"` als Default-Filter im Kuenstler-Tab.
5. **Reddit-Anbindung** (dritte heterogene Datenquelle, Poller ueber `praw`) — Nutzer will das umsetzen,
   gerade in Planung. `praw` ist noch nicht installiert, kein Code existiert bisher.
6. **Vortrag (15 Min.) + Folien fuer Moodle** — noch nicht begonnen. Zwei verifizierte Demo-Beispiele fuer
   die semantische Suche liegen bereit (siehe Stufe 30). LLM-Nutzung (Claude Code) muss laut Aufgabenstellung
   im Vortrag deklariert werden.
7. **Kaggle-Token-Rotation** (Sicherheitshinweis aus Stufe 11, Token war im Klartext im Chat gepostet) —
   **Stand: nicht bestaetigt, ob das schon erfolgt ist.**
8. Kleinere, nie explizit entschiedene Detailfragen: Deduplizierung von Mehrfachtreffern beim
   Full-Outer-Join (aktuell: alle Kombinationen behalten); ob `merged.csv` durch einen direkten
   Mongo-Aggregation-Ansatz ersetzt werden soll (aktuell bewusst nicht, siehe Stufe 1); Force-Directed-Graph
   aehnlicher Songs (nie konkret geplant, nur als Idee erwaehnt).

**Wiederkehrender Stolperstein (kein offener Punkt, aber jedes Mal neu pruefen):** der fremde
`auf11-hadoop`-Docker-Compose-Stack (5 Hadoop-Container einer anderen Aufgabe) kommt nach jedem
`wsl --shutdown`/Docker-Desktop-Neustart automatisch wieder hoch (`restart: unless-stopped`,
projektuebergreifend) und zieht unnoetig RAM/CPU. Immer pruefen (`docker ps`, Spalte
`com.docker.compose.project`) und bei Bedarf stoppen.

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
| 11 | Kaggle-Ergebnis-Download fand nur einen Bruchteil der laut Kaggle-Log verarbeiteten Songs (z.B. 34.535 statt 134.334) | `KaggleApi.kernels_output()` ist standardmäßig auf `page_size=20` paginiert, weitere Seiten wurden stillschweigend nicht abgeholt | `download_output()` paginiert jetzt explizit über `page_token`/`next_token`, bis alle Seiten geladen sind | Stufe 14 |
| 12 | Kaggle-Status im Frontend zeigte immer "unbekannt" | `str(response.status)` liefert je nach API-Pfad `"COMPLETE"` oder `"KernelWorkerStatus.COMPLETE"` (Enum-Repr) — exakter Key-Lookup im Frontend fand nie einen Treffer | Substring-Suche (`lower.includes(key)`) statt exaktem Key-Vergleich in `loadKaggleStatus()` | Stufe 14 |
| 13 | Massen-Duplikate in Milvus (15+ Mio. Zeilen statt ~2-4 Mio.) | Zwei Instanzen von `kaggle_fetch_results.py` liefen gleichzeitig (manuell + Task Scheduler), jede mit eigener In-Memory-Ausschlussmenge | Datei-Lock-Mutex (PID-Datei, `tasklist`-Liveness-Check) verhindert parallele Laeufe | Stufe 22 |
| 14 | Milvus-Collection liess sich wegen Groesse nicht mehr laden (OOM beim Laden), Suche UND Delete dadurch blockiert | Duplikat-Bug (#13) blaehte die Collection weit ueber das Speicherlimit auf; vier Fixversuche (mmap-Index, mehr RAM, FLAT-Index, mmap-FLAT) scheiterten alle | Kompletter Rebuild: Collection+Mongo bereinigt, neu angelegt (mmap von Anfang an), Reimport mit fester Obergrenze (`MAX_FILES=600`, ~300k Songs) statt unbegrenzt | Stufe 23/24 |
| 15 | Scheduled Task importierte 306.842 Genius-Songs ein zweites Mal (194.255 Duplikate) | Notfall-Rebuild (#14) leerte die `genius_import_progress`-Collection, ohne dass die Custom-Rebuild-Skripte sie nachpflegten -- der 30-Min.-Task sah alle Songs faelschlich als unverarbeitet | `dedup_genius_duplicates.py` (neu) entfernt Duplikate in Mongo+Milvus, Scheduled Task deaktiviert | Stufe 26/27 |
| 16 | Kompletter urspruenglicher 21-Kuenstler-Korpus (u.a. "Goodbyes") in Milvus verschwunden, MongoDB zeigte trotzdem `lyric_embedded: True` | Notfall-Rebuild (#14) droppte die komplette Milvus-Collection und spielte nur den gedeckelten Genius-Import zurueck, nie den urspruenglichen Korpus | `reembed_curated21.py` (neu) embedded die 6.124 fehlenden Songs neu, OHNE die Collection zu droppen (im Gegensatz zum Original-Skript) | Stufe 27 |
| 17 | Rekonstruierte Lyrics zeigten am Ende kurzer Songs wiederholten Text (z.B. Lincoln-Brief) | `reconstruct_lyrics()` schnitt die Chunk-Ueberlappung nur ab wenn der Folge-Chunk LAENGER als die Ueberlappung war -- bei kurzen letzten Chunks (komplett im Ueberlappungsbereich) wurde ungeschnitten angehaengt | Ueberlappung wird jetzt immer abgeschnitten; wird der Rest leer, wird der Chunk komplett uebersprungen | Stufe 27 |
| 18 | Kuenstler mit Sonderzeichen im Namen (`!!! (Chk Chk Chk)`, `"Big" Mac McCann`) lieferten beim Anklicken keine Songs | `/api/songs?artist=...`/`?q=...` steckte den Namen ungeschuetzt in eine Mongo-Regex, Klammern/Anfuehrungszeichen wurden als Regex-Syntax interpretiert | `re.escape()` auf `q` und `artist` in `search_songs()` | Stufe 28 |
| 19 | Bei schnell aufeinanderfolgenden Suchanfragen unterschiedlicher Laenge blieb manchmal ein veraltetes Ergebnis stehen | Laengere Anfragen brauchen serverseitig messbar laenger (mehr Chunks zu embedden) -- eine spaeter gestartete, aber schnellere Anfrage konnte von der Antwort einer aelteren, langsameren Anfrage ueberschrieben werden (Out-of-Order-Response) | Sequenz-Zaehler (`searchRequestId`) im Frontend verwirft veraltete Antworten | Stufe 29 |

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
