"""Uploads kept in MongoDB GridFS (MEDIA_STORAGE=gridfs, used on Vercel)."""

import importlib

import mongomock
import mongomock.gridfs
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import set_database
from app.rotor import get_rotor
from tests.conftest import signup, upload


@pytest.fixture
def gridfs_client(rotor, monkeypatch):
    mongomock.gridfs.enable_gridfs_integration()
    monkeypatch.setenv("MEDIA_STORAGE", "gridfs")
    get_settings.cache_clear()
    import app.main

    main = importlib.reload(app.main)  # the /media route is chosen when the app is built
    set_database(mongomock.MongoClient(tz_aware=True).get_database("test"))
    main.app.dependency_overrides[get_rotor] = lambda: rotor
    with TestClient(main.app) as c:
        yield c
    monkeypatch.delenv("MEDIA_STORAGE")
    get_settings.cache_clear()
    importlib.reload(app.main)


def test_upload_is_served_from_mongodb_then_deleted(gridfs_client):
    c = gridfs_client
    h = signup(c)
    track = upload(c, h)
    assert track["audio_size"] == len(b"ID3fake")

    path = track["audio_url"].split("/media/", 1)[1]
    r = c.get(f"/media/{path}")
    assert r.status_code == 200
    assert r.content == b"ID3fake"
    assert r.headers["content-type"] == "audio/mpeg"

    assert c.delete(f"/api/tracks/{track['id']}", headers=h).status_code == 204
    assert c.get(f"/media/{path}").status_code == 404


def test_unknown_media_is_404(gridfs_client):
    assert gridfs_client.get("/media/nope/missing.mp3").status_code == 404
