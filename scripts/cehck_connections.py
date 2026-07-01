from pymongo import MongoClient
from pymilvus import connections, utility


MONGO_URI = "mongodb://localhost:27017"
MONGO_DB = "lyric_similarity"

MILVUS_HOST = "localhost"
MILVUS_PORT = "19530"


def check_mongo():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
    client.admin.command("ping")

    db = client[MONGO_DB]
    print(f"MongoDB OK: database='{db.name}'")


def check_milvus():
    connections.connect(
        alias="default",
        host=MILVUS_HOST,
        port=MILVUS_PORT,
    )

    collections = utility.list_collections()
    print(f"Milvus OK: collections={collections}")


if __name__ == "__main__":
    check_mongo()
    check_milvus()