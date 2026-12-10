import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.update(
    MEDIA_DIR=f"{_tmp}/media",
    PUBLIC_BASE_URL="http://localhost:8000",
    RENDER_POLL_SECONDS="0",
    PAYMENT_PROVIDER="dev",
    JWT_SECRET="test-secret-that-is-at-least-32-bytes-long",
    ROTOR_CLIENT_ID="x",
    ROTOR_CLIENT_SECRET="y",
)

import mongomock  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import set_database  # noqa: E402
from app.main import app  # noqa: E402
from app.rotor import RotorError, get_rotor  # noqa: E402

STYLES = [
    {
        "id": 72,
        "title": "Switch",
        "preview": "https://x/p.mp4",
        "variants": [
            {"id": 1, "title": "Landscape (16x9)", "aspect_ratio": "16x9", "duration": 3},
            {"id": 2, "title": "Vertical (9x16)", "aspect_ratio": "9x16", "duration": 3},
        ],
    }
]


class FakeRotor:
    def __init__(self):
        self.tracks: dict[str, dict] = {}
        self.artwork: dict[str, dict] = {}
        self.trailer_error: RotorError | None = None
        self.videos: dict[tuple[str, int], dict] = {}
        self.create_video_calls = 0
        self.fail_create_video = False

    def user_token(self, user_id, email=None, force=False):
        return "tok"

    def create_track(self, user_id, track_id, name, url):
        self.tracks[track_id] = {"id": track_id, "name": name, "url": None}
        return self.tracks[track_id]

    def create_artwork(self, user_id, track_id, url):
        self.artwork[track_id] = {"id": track_id, "url": None}
        return self.artwork[track_id]

    def get_artwork(self, user_id, track_id):
        if track_id not in self.artwork:
            raise RotorError(404, "nope")
        return self.artwork[track_id]

    def get_track(self, user_id, track_id):
        if track_id not in self.tracks:
            raise RotorError(404, "nope")
        return self.tracks[track_id]

    def finish_import(self, track_id, artwork=True):
        self.tracks[track_id]["url"] = "https://rotor/track.mp3"
        if artwork and track_id in self.artwork:
            self.artwork[track_id]["url"] = "https://rotor/art.png"

    def get_styles(self, user_id):
        return STYLES

    def _set(self, style_id, variant_ids):
        return {
            "video_id": 1,
            "outputs": [
                {"id": i, "style_id": style_id, "variant_id": v, "progress": 0, "video_url": None}
                for i, v in enumerate(variant_ids)
            ],
        }

    def create_trailers(self, user_id, track_id):
        if self.trailer_error:
            raise self.trailer_error
        return self._set(72, [1])

    def get_trailers(self, user_id, track_id):
        return self._set(72, [1])

    def create_previews(self, user_id, track_id, style_id):
        return self._set(style_id, [1, 2])

    def get_previews(self, user_id, track_id, style_id):
        return self._set(style_id, [1, 2])

    def create_video(self, user_id, track_id, style_id, variant_id):
        self.create_video_calls += 1
        if self.fail_create_video:
            raise RotorError(500, "boom")
        self.videos[(track_id, variant_id)] = {"id": 9, "variant_id": variant_id, "progress": 10, "video_url": None}
        return {"video_id": 1, "outputs": [self.videos[(track_id, variant_id)]]}

    def get_video(self, user_id, track_id, variant_id):
        if (track_id, variant_id) not in self.videos:
            raise RotorError(404, "nope")
        return {"video_id": 1, "outputs": [self.videos[(track_id, variant_id)]]}

    def finish_render(self, track_id, variant_id):
        self.videos[(track_id, variant_id)].update(progress=100, video_url="https://rotor/final.mp4")


@pytest.fixture
def rotor():
    return FakeRotor()


@pytest.fixture
def client(rotor):
    set_database(mongomock.MongoClient(tz_aware=True).get_database("test"))
    app.dependency_overrides[get_rotor] = lambda: rotor
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def signup(client, email="artist@example.com"):
    r = client.post("/api/auth/register", json={"email": email, "password": "password123", "name": "A"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def upload(client, headers, name="Song"):
    r = client.post(
        "/api/tracks",
        headers=headers,
        data={"name": name, "artist_name": "Artist"},
        files={"audio": ("song.mp3", b"ID3fake", "audio/mpeg"), "artwork": ("cover.png", b"png", "image/png")},
    )
    assert r.status_code == 201, r.text
    return r.json()
