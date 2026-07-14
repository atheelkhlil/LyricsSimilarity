"""
Stoesst einen Kaggle-GPU-Lauf an: exportiert die Sync-Dateien, laedt sie als privates
Kaggle-Dataset hoch, und startet den Embedding-Kernel (scripts/kaggle_kernel/). Laeuft schnell
durch (Sekunden bis wenige Minuten) -- der eigentliche GPU-Lauf passiert danach komplett auf
Kaggles Servern, unabhaengig davon ob dieser Rechner an bleibt. Ergebnisse spaeter abholen mit
scripts/kaggle_fetch_results.py.
"""

import os
import subprocess
import sys

# Siehe scripts/kaggle_fetch_results.py fuer die Begruendung (Windows-Encoding-Bug im kaggle-Paket,
# os.execvpe() dafuer crasht auf Windows/Git-Bash, daher stattdessen ein Kindprozess).
if os.environ.get("PYTHONUTF8") != "1":
    _env = {**os.environ, "PYTHONUTF8": "1"}
    _result = subprocess.run([sys.executable] + sys.argv, env=_env)
    sys.exit(_result.returncode)

import json

import export_genius_sync_files

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SYNC_DIR = export_genius_sync_files.SYNC_DIR
KERNEL_DIR = os.path.join(SCRIPT_DIR, "kaggle_kernel")

SYNC_DATASET_SLUG = "fbutter/lyricssimilarity-sync"
DATASET_METADATA_FILE = os.path.join(SYNC_DIR, "dataset-metadata.json")

KAGGLE_CMD = [sys.executable, "-m", "kaggle"]


def run_kaggle(args, check=True):
    print(f"  $ kaggle {' '.join(args)}")
    result = subprocess.run(KAGGLE_CMD + args, capture_output=True, text=True)
    if result.stdout:
        print(result.stdout.strip())
    if result.stderr:
        print(result.stderr.strip())
    if check and result.returncode != 0:
        raise RuntimeError(f"kaggle {' '.join(args)} fehlgeschlagen (exit {result.returncode})")
    return result


def write_dataset_metadata():
    dataset_id = SYNC_DATASET_SLUG
    with open(DATASET_METADATA_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {
                "title": "LyricsSimilarity Sync Files",
                "id": dataset_id,
                "licenses": [{"name": "CC0-1.0"}],
            },
            f,
        )


def dataset_exists():
    result = run_kaggle(["datasets", "list", "-m"], check=False)
    for line in (result.stdout or "").splitlines():
        first_token = line.split()[0] if line.split() else ""
        if first_token == SYNC_DATASET_SLUG:
            return True
    return False


def upload_sync_dataset():
    write_dataset_metadata()
    if dataset_exists():
        print("Sync-Dataset existiert bereits, lade neue Version hoch ...")
        run_kaggle(["datasets", "version", "-p", SYNC_DIR, "-m", "Update sync files", "-d"])
    else:
        print("Sync-Dataset existiert noch nicht, lege es neu an ...")
        run_kaggle(["datasets", "create", "-p", SYNC_DIR])


def push_kernel():
    print("Starte Kaggle-Kernel (laeuft danach unabhaengig auf Kaggles Servern) ...")
    # Ohne explizite Angabe weist Kaggle oft eine (aeltere, mit unserem PyTorch-Build
    # inkompatible) Tesla P100 zu, wodurch der Kernel auf CPU zurueckfaellt (siehe
    # detect_usable_gpu() im Kernel-Skript). "NvidiaTeslaT4" erzwingt stattdessen eine
    # kompatible T4 -- per Test-Kernel verifiziert (kein sm_60-Fehler mehr, GPU nutzbar).
    run_kaggle(["kernels", "push", "-p", KERNEL_DIR, "--accelerator", "NvidiaTeslaT4"])


def main():
    print("1/3: Exportiere Sync-Dateien ...")
    export_genius_sync_files.main()

    print("2/3: Lade Sync-Dateien als Kaggle-Dataset hoch ...")
    upload_sync_dataset()

    print("3/3: Stosse Kaggle-Kernel an ...")
    push_kernel()

    print(
        "\nFertig. Der Kernel laeuft jetzt auf Kaggle -- Fortschritt unter "
        "https://www.kaggle.com/code/fbutter/lyricssimilarity-genius-embed\n"
        "Ergebnisse spaeter abholen mit: python scripts/kaggle_fetch_results.py"
    )


if __name__ == "__main__":
    main()
