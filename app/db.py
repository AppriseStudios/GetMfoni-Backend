"""MongoDB connection.

The database name comes from the connection string (".../mfony"). PyMongo's
client is thread-safe and pools connections, so one client is shared by the app.
"""

from enum import Enum
from typing import Any

from pydantic import BaseModel
from pymongo import ASCENDING, MongoClient
from pymongo.database import Database

from app.config import get_settings

_db: Database | None = None


def get_database() -> Database:
    global _db
    if _db is None:
        client = MongoClient(get_settings().mongodb_url, tz_aware=True, serverSelectionTimeoutMS=10_000)
        db = client.get_default_database()
        # Also done at startup; repeated here for hosts that skip startup events (Vercel).
        ensure_indexes(db)
        _db = db
    return _db


def set_database(db: Database | None) -> None:
    """Used by tests to plug in a fake database."""
    global _db
    _db = db


def get_db() -> Database:
    """FastAPI dependency."""
    return get_database()


def ensure_indexes(db: Database) -> None:
    db.users.create_index([("email", ASCENDING)], unique=True)
    db.tracks.create_index([("user_id", ASCENDING), ("created_at", ASCENDING)])
    db.tracks.create_index([("status", ASCENDING)])
    db.orders.create_index([("user_id", ASCENDING), ("created_at", ASCENDING)])
    db.orders.create_index([("status", ASCENDING)])
    db.orders.create_index([("payment_ref", ASCENDING)])


def save(db: Database, collection: str, obj: BaseModel, **fields: Any) -> None:
    """Set fields on a model and write just those fields to MongoDB."""
    for key, value in fields.items():
        setattr(obj, key, value)
    values = {k: (v.value if isinstance(v, Enum) else v) for k, v in fields.items()}
    db[collection].update_one({"_id": obj.id}, {"$set": values})
