"""
Prueft ob der Kaggle-Kernel (gestartet mit scripts/kaggle_start_run.py) fertig ist. Falls ja:
laedt die Ergebnis-Dateien herunter und importiert sie nach MongoDB (Metadaten) und Milvus
(Chunk-Vektoren). Falls noch nicht fertig: meldet den Status und beendet sich, ohne etwas zu
veraendern -- sicher jederzeit erneut aufrufbar.
"""

import os
import subprocess
import sys

# Das kaggle-Paket schreibt Log-Dateien beim Download ohne explizites Encoding -- auf Windows
# faellt das auf cp1252 zurueck und crasht bei Unicode-Zeichen (z.B. Fortschrittsbalken-Symbolen
# im Kernel-Log). PYTHONUTF8=1 muss VOR dem Interpreter-Start gesetzt sein. os.execvpe() dafuer
# zu nutzen fuehrt auf Windows/Git-Bash zu Abstuerzen (Segfault) -- stattdessen ein Kindprozess
# mit korrigierter Umgebung, sauberer und portabler.
if os.environ.get("PYTHONUTF8") != "1":
    _env = {**os.environ, "PYTHONUTF8": "1"}
    _result = subprocess.run([sys.executable] + sys.argv, env=_env)
    sys.exit(_result.returncode)

import glob
import subprocess as _subprocess_for_lock_check
import time

import pandas as pd
from bson import ObjectId
from kaggle.api.kaggle_api_extended import KaggleApi
from pymilvus import MilvusClient
from pymongo import MongoClient, UpdateOne

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from embed_lyrics_milvus import MILVUS_COLLECTION, MILVUS_URI, MONGO_COLLECTION, MONGO_DB, MONGO_URI  # noqa: E402

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOCK_FILE = os.path.join(SCRIPT_DIR, ".kaggle_fetch_results.lock")


def _pid_is_alive(pid):
    result = _subprocess_for_lock_check.run(
        ["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True
    )
    return str(pid) in result.stdout


def acquire_lock_or_exit():
    """Verhindert, dass zwei Instanzen dieses Skripts gleichzeitig laufen -- das ist bereits
    einmal passiert (manueller Start + automatischer Task-Scheduler-Lauf ueberlappten sich) und
    hat zu 580.000+ doppelten MongoDB-Dokumenten gefuehrt, weil jede Instanz ihre eigene, nicht
    synchronisierte Kopie der "schon verarbeitet"-Liste im Speicher hatte."""
    if os.path.exists(LOCK_FILE):
        with open(LOCK_FILE) as f:
            old_pid = f.read().strip()
        if old_pid.isdigit() and _pid_is_alive(int(old_pid)):
            print(f"Ein anderer Lauf (PID {old_pid}) ist bereits aktiv -- beende, um Duplikate zu vermeiden.")
            sys.exit(0)
        print(f"Alte Lock-Datei von PID {old_pid} gefunden, Prozess existiert nicht mehr -- wird ignoriert.")
    with open(LOCK_FILE, "w") as f:
        f.write(str(os.getpid()))


def release_lock():
    if os.path.exists(LOCK_FILE):
        os.remove(LOCK_FILE)
CSV_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "csv")
RESULTS_DIR = os.path.join(CSV_DIR, "genius_results")

PROGRESS_COLLECTION = "genius_import_progress"
KERNEL_SLUG = "fbutter/lyricssimilarity-genius-embed"

INSERT_BATCH = 512


def get_api():
    api = KaggleApi()
    api.authenticate()
    return api


def check_status(api):
    try:
        status = api.kernels_status(KERNEL_SLUG)
    except ValueError as e:
        if "Permission" in str(e) or "denied" in str(e).lower():
            print(
                f"Kernel '{KERNEL_SLUG}' existiert noch nicht oder ist nicht zugreifbar. "
                "Erst scripts/kaggle_start_run.py ausfuehren, um ihn zu starten."
            )
            return "not_found"
        raise
    status_str = str(status.status)
    print(f"Kernel-Status: {status_str}")
    return status_str


MAX_PAGE_RETRIES = 5


def download_output(api):
    os.makedirs(RESULTS_DIR, exist_ok=True)

    # 0-Byte-Dateien von einem vorherigen abgebrochenen Versuch vorher entfernen, damit sie
    # unten (force=False) NICHT als "schon vorhanden" uebersprungen werden, sondern erneut
    # heruntergeladen werden.
    removed = 0
    for path in glob.glob(os.path.join(RESULTS_DIR, "genius_result_*.parquet")):
        if os.path.getsize(path) == 0:
            os.remove(path)
            removed += 1
    if removed:
        print(f"  {removed} leere Datei(en) von einem frueheren Abbruch entfernt (werden neu geladen).", flush=True)

    print(f"Lade Ergebnisse nach {RESULTS_DIR} ...")
    # kernels_output() ist paginiert (Standard page_size=20) -- bei vielen Ergebnisdateien
    # (unser Lauf erzeugt alle ~5000 Chunks eine neue Datei) muessen alle Seiten abgeholt
    # werden, sonst gehen stillschweigend die meisten Ergebnisse verloren.
    #
    # force=False (Standard) ueberspringt Dateien, die lokal schon existieren -- wichtig bei
    # sehr vielen Dateien (z.B. >1000 nach einem schnellen GPU-Lauf, mehrere GB), wo ein
    # Wiederholungsversuch nach einem Netzwerk-Abbruch sonst ALLES nochmal von vorne laden
    # wuerde, auch bereits erfolgreich geladene Dateien. Kaputte/leere Dateien wurden oben
    # bereits entfernt, werden also trotzdem neu geholt.
    #
    # Zusaetzlich: mehrere Versuche pro Seite, falls die Verbindung mitten im Download abbricht
    # (IncompleteRead/ChunkedEncodingError) -- ohne das wuerde ein einzelner Netzwerk-Haenger den
    # gesamten, evtl. schon weit fortgeschrittenen Download abbrechen.
    page_token = None
    total_files = 0
    while True:
        for attempt in range(1, MAX_PAGE_RETRIES + 1):
            try:
                files, next_token = api.kernels_output(
                    KERNEL_SLUG, path=RESULTS_DIR, force=False, page_token=page_token, page_size=100
                )
                break
            except Exception as e:
                if attempt == MAX_PAGE_RETRIES:
                    raise
                print(f"  Netzwerkfehler beim Herunterladen (Versuch {attempt}/{MAX_PAGE_RETRIES}): {e} -- versuche erneut ...", flush=True)
                time.sleep(5)
        total_files += len(files)
        print(f"  ... {total_files} Dateien bisher heruntergeladen.", flush=True)
        if not next_token:
            break
        page_token = next_token
    print(f"  {total_files} Dateien heruntergeladen.")


def import_results(mongo_col, milvus_client, progress_col):
    files = sorted(glob.glob(os.path.join(RESULTS_DIR, "genius_result_*.parquet")))
    if not files:
        print("Keine genius_result_*.parquet Dateien gefunden.")
        return 0, 0

    # Kaggle behaelt fertige Ergebnis-Dateien serverseitig, auch nachdem wir sie einmal
    # heruntergeladen haben -- ein zweiter Aufruf von kaggle_fetch_results.py (z.B. manuell UND
    # kurz danach automatisch per Task Scheduler, oder ein Retry nach einer beschaedigten Datei)
    # wuerde dieselben Dateien erneut herunterladen und verarbeiten, solange der Kernel-Status
    # COMPLETE bleibt. WICHTIG: das ist NICHT nur bei neuen Songs (insert_one mit frischer
    # ObjectId) ein Problem, sondern auch bei MSD-Treffern -- der Mongo-update_one() ist zwar
    # idempotent, aber der Milvus-Insert direkt danach ist es NICHT (jeder Aufruf fuegt die Chunks
    # erneut als komplett neue Zeilen ein, ohne Dedup). Deshalb hier EINMAL vorab alle bereits
    # verarbeiteten genius_ids aus der Progress-Collection laden (die deckt beide Faelle ab) und
    # jede bereits bekannte ID komplett uebersprungen -- kein erneutes Mongo-Update UND kein
    # erneuter Milvus-Insert.
    already_processed_ids = {doc["_id"] for doc in progress_col.find({}, {"_id": 1})}
    total_skipped_duplicates = 0

    total_songs = 0
    total_chunks = 0
    milvus_buffer = []
    progress_ops = []

    def flush_milvus():
        nonlocal milvus_buffer
        if not milvus_buffer:
            return
        # Milvus kann unter Last kurz die Verbindung verlieren (Segment-Neuaufbau/Reconnect),
        # ohne dass der Container selbst neu startet -- ein einzelner solcher Ruckler darf nicht
        # den gesamten, evtl. schon weit fortgeschrittenen Import abbrechen.
        for attempt in range(1, 6):
            try:
                milvus_client.insert(collection_name=MILVUS_COLLECTION, data=milvus_buffer)
                break
            except Exception as e:
                if attempt == 5:
                    raise
                print(f"  Milvus-Verbindungsfehler (Versuch {attempt}/5): {e} -- warte und versuche erneut ...", flush=True)
                time.sleep(10)
        milvus_buffer = []

    def flush_progress():
        nonlocal progress_ops
        if progress_ops:
            progress_col.bulk_write(progress_ops, ordered=False)
            progress_ops = []

    corrupt_files = []
    for path in files:
        try:
            df = pd.read_parquet(path)
        except Exception as e:
            # Vereinzelte Dateien kommen manchmal beschaedigt/leer an (z.B. wenn der Download
            # zwischendurch unterbrochen wurde). Eine einzelne kaputte Datei darf nicht den
            # gesamten Import abbrechen -- sonst bleiben alle NACHFOLGENDEN, eigentlich guten
            # Dateien unverarbeitet liegen. Kaputte Dateien NICHT loeschen: der naechste Aufruf
            # laedt sie per force=True automatisch neu, was den Fehler oft von selbst behebt.
            print(f"  UEBERSPRINGE {os.path.basename(path)} (nicht lesbar: {e}) -- wird beim naechsten Abholen neu versucht.", flush=True)
            corrupt_files.append(os.path.basename(path))
            continue
        print(f"  Verarbeite {os.path.basename(path)}: {len(df)} Chunk-Zeilen ...", flush=True)

        for genius_id, group in df.groupby("genius_id"):
            first = group.iloc[0]
            is_match = bool(first["is_msd_match"]) and pd.notna(first["mongo_id"])

            if int(genius_id) in already_processed_ids:
                total_skipped_duplicates += 1
                continue

            if is_match:
                object_id = ObjectId(first["mongo_id"])
                mongo_col.update_one(
                    {"_id": object_id},
                    {
                        "$set": {
                            "lyric_embedded": True,
                            "chunk_count": len(group),
                            "genius_id": int(genius_id),
                            "genius_views": int(first["views"]) if pd.notna(first["views"]) else None,
                            "genius_tag": first["genre_tag"],
                            "source": "genius_dataset_matched",
                        }
                    },
                )
            else:
                object_id = ObjectId()
                mongo_col.insert_one(
                    {
                        "_id": object_id,
                        "title": first["title"],
                        "artist_name": first["artist"],
                        "release": None,
                        "duration": None,
                        "artist_familiarity": None,
                        "artist_hotttnesss": None,
                        "year": float(first["year"]) if pd.notna(first["year"]) else None,
                        "release_date": None,
                        "views": int(first["views"]) if pd.notna(first["views"]) else None,
                        "genre_tag": first["genre_tag"],
                        "genius_id": int(genius_id),
                        "source": "genius_dataset",
                        "lyric_embedded": True,
                        "chunk_count": len(group),
                    }
                )

            mongo_id_str = str(object_id)
            for _, row in group.iterrows():
                milvus_buffer.append(
                    {
                        "embedding": list(row["embedding"]),
                        "mongo_id": mongo_id_str,
                        "chunk_index": int(row["chunk_index"]),
                        "artist": str(row["artist"])[:256],
                        "title": str(row["title"])[:512],
                        "chunk_text": str(row["chunk_text"])[:3000],
                    }
                )
            if len(milvus_buffer) >= INSERT_BATCH:
                flush_milvus()

            progress_ops.append(
                UpdateOne({"_id": int(genius_id)}, {"$set": {"mongo_id": mongo_id_str}}, upsert=True)
            )
            if len(progress_ops) >= INSERT_BATCH:
                flush_progress()

            already_processed_ids.add(int(genius_id))
            total_songs += 1
            total_chunks += len(group)

        # Datei bewusst NICHT loeschen: der Duplikat-Schutz oben (already_processed_ids, aus der
        # Progress-Collection) verhindert Doppel-Import zuverlässig, unabhaengig davon ob die
        # Datei noch lokal existiert. Wuerde man hier loeschen, laedt download_output() sie bei
        # jedem erneuten Aufruf (force=False) komplett neu von Kaggle herunter, nur um sie dann
        # doch wieder zu ueberspringen -- bei >1000 Dateien kostet das unnoetig viel Zeit.

    flush_milvus()
    flush_progress()
    if corrupt_files:
        print(f"  {len(corrupt_files)} beschaedigte Datei(en) uebersprungen: {', '.join(corrupt_files)}")
    if total_skipped_duplicates:
        print(f"  {total_skipped_duplicates} bereits importierte neue Songs beim erneuten Abholen uebersprungen.")
    return total_songs, total_chunks


def main():
    acquire_lock_or_exit()
    try:
        _main_impl()
    finally:
        release_lock()


def _main_impl():
    api = get_api()

    print(f"Pruefe Kaggle-Kernel-Status: {KERNEL_SLUG} ...")
    status_str = check_status(api)
    status_lower = status_str.lower()

    if "error" in status_lower:
        # Der Kernel ist abgestuerzt (z.B. "No space left on device", wenn die GPU so schnell
        # ist, dass mehr Ausgabedaten entstehen als /kaggle/working/ Platz hat) -- ABER alle
        # bereits erfolgreich geschriebenen Ergebnis-Dateien liegen trotzdem noch bei Kaggle und
        # sind es wert, abgeholt zu werden. Nur die zuletzt (evtl. mitten im Schreiben)
        # entstandene Datei ist potenziell beschaedigt -- die faengt der Resilienz-Fix in
        # import_results() ab.
        print("Kernel ist mit einem Fehler beendet (ERROR) -- hole trotzdem alle bereits geschriebenen Ergebnisse ab.")
    elif "complete" not in status_lower:
        print("Kernel ist noch nicht fertig (oder Status unklar) -- spaeter nochmal versuchen.")
        return

    download_output(api)

    mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    mongo_col = mongo_client[MONGO_DB][MONGO_COLLECTION]
    progress_col = mongo_client[MONGO_DB][PROGRESS_COLLECTION]
    milvus_client = MilvusClient(uri=MILVUS_URI)

    songs, chunks = import_results(mongo_col, milvus_client, progress_col)
    print(f"Fertig: {songs} Songs importiert/aktualisiert, {chunks} Chunks in Milvus.")


if __name__ == "__main__":
    main()
