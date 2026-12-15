import os

from pymongo import MongoClient
from pymongo.database import Database


def create_mongo_client() -> MongoClient:
    username = os.getenv("MONGO_APP_USERNAME")
    password = os.getenv("MONGO_APP_PASSWORD")
    database_name = os.getenv("MONGO_DATABASE", "lumina_cxr")
    auth_source = os.getenv("MONGO_AUTH_SOURCE", database_name)

    if not username or not password:
        raise RuntimeError(
            "MONGO_APP_USERNAME and MONGO_APP_PASSWORD must be configured."
        )

    raw_port = os.getenv("MONGO_PORT", "27017")
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise RuntimeError("MONGO_PORT must be an integer.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("MONGO_PORT must be between 1 and 65535.")

    return MongoClient(
        host=os.getenv("MONGO_HOST", "127.0.0.1"),
        port=port,
        username=username,
        password=password,
        authSource=auth_source,
        serverSelectionTimeoutMS=5000,
    )


def get_database(client: MongoClient) -> Database:
    database_name = os.getenv("MONGO_DATABASE", "lumina_cxr")
    return client[database_name]
