import subprocess
import sys
import time
import urllib.request

MILVUS_HEALTH_URL = "http://127.0.0.1:9091/healthz"
MAX_WAIT_SECONDS = 60


def wait_for_milvus():
    print("Warte auf Milvus ...")
    deadline = time.time() + MAX_WAIT_SECONDS
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(MILVUS_HEALTH_URL, timeout=2) as resp:
                if resp.status == 200:
                    print("Milvus ist bereit.")
                    return
        except Exception:
            pass
        time.sleep(2)
    print("Warnung: Milvus antwortet nach 60s immer noch nicht, starte trotzdem weiter ...")


def main():
    print("Starte Docker-Stack (Mongo, Milvus, etcd, minio) ...")
    subprocess.run(["docker-compose", "up", "-d"], check=True)

    wait_for_milvus()

    print("Starte FastAPI-Server unter http://127.0.0.1:8000 (Strg+C zum Beenden) ...")
    subprocess.run([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"])


if __name__ == "__main__":
    main()
