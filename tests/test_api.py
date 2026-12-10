from app.db import get_database
from app.rotor import RotorError
from app.services import poll_once

from tests.conftest import signup, upload


def test_auth(client):
    h = signup(client)
    assert client.get("/api/auth/me", headers=h).json()["email"] == "artist@example.com"
    assert client.post("/api/auth/register", json={"email": "ARTIST@example.com", "password": "password123"}).status_code == 409
    assert client.post("/api/auth/login", json={"email": "artist@example.com", "password": "wrong-pass"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "artist@example.com", "password": "password123"}).status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_upload_rejects_bad_file_type(client):
    h = signup(client)
    r = client.post("/api/tracks", headers=h, data={"name": "x"}, files={"audio": ("evil.exe", b"x"), "artwork": ("c.png", b"png")})
    assert r.status_code == 400


def test_full_order_flow(client, rotor):
    h = signup(client)
    track = upload(client, h)
    assert track["status"] == "processing"
    assert track["audio_url"].startswith("http://localhost:8000/media/")

    # Can't order or preview until Rotor has imported the audio.
    assert client.post("/api/orders", headers=h, json={"track_id": track["id"], "style_id": 72, "variant_id": 1}).status_code == 409

    rotor.finish_import(track["id"])
    assert client.get(f"/api/tracks/{track['id']}", headers=h).json()["status"] == "ready"

    assert client.get("/api/styles", headers=h).json()[0]["title"] == "Switch"
    assert len(client.post(f"/api/tracks/{track['id']}/previews", headers=h, json={"style_id": 72}).json()["outputs"]) == 2

    # Unknown variant is rejected.
    assert client.post("/api/orders", headers=h, json={"track_id": track["id"], "style_id": 72, "variant_id": 99}).status_code == 400

    r = client.post("/api/orders", headers=h, json={"track_id": track["id"], "style_id": 72, "variant_id": 2})
    assert r.status_code == 201
    order = r.json()["order"]
    assert order["status"] == "pending_payment"
    assert order["aspect_ratio"] == "9x16"
    assert rotor.create_video_calls == 0  # nothing rendered before payment

    assert client.get(f"/api/orders/{order['id']}/download", headers=h).status_code == 409

    paid = client.post(f"/api/orders/{order['id']}/dev-pay", headers=h).json()
    assert paid["status"] == "rendering"
    # Paying twice (duplicate webhook) does not start a second render.
    client.post(f"/api/orders/{order['id']}/dev-pay", headers=h)
    assert rotor.create_video_calls == 1

    assert client.get(f"/api/orders/{order['id']}", headers=h).json()["progress"] == 10
    rotor.finish_render(track["id"], 2)
    done = client.get(f"/api/orders/{order['id']}", headers=h).json()
    assert done["status"] == "completed" and done["progress"] == 100
    assert client.get(f"/api/orders/{order['id']}/download", headers=h).json()["url"] == "https://rotor/final.mp4"


def test_render_retry_after_rotor_failure(client, rotor):
    h = signup(client)
    track = upload(client, h)
    rotor.finish_import(track["id"])
    order = client.post("/api/orders", headers=h, json={"track_id": track["id"], "style_id": 72, "variant_id": 1}).json()["order"]

    rotor.fail_create_video = True
    r = client.post(f"/api/orders/{order['id']}/dev-pay", headers=h).json()
    assert r["status"] == "paid" and "Render could not start" in r["error"]

    rotor.fail_create_video = False
    poll_once(get_database(), rotor)
    r = client.get(f"/api/orders/{order['id']}", headers=h).json()
    assert r["status"] == "rendering" and r["error"] is None


def test_users_cannot_see_each_others_data(client, rotor):
    a = signup(client, "a@example.com")
    b = signup(client, "b@example.com")
    track = upload(client, a)
    rotor.finish_import(track["id"])
    order = client.post("/api/orders", headers=a, json={"track_id": track["id"], "style_id": 72, "variant_id": 1}).json()["order"]

    assert client.get(f"/api/tracks/{track['id']}", headers=b).status_code == 404
    assert client.get(f"/api/orders/{order['id']}", headers=b).status_code == 404
    assert client.post(f"/api/orders/{order['id']}/dev-pay", headers=b).status_code == 404
    assert client.get("/api/orders", headers=b).json() == []


def test_cancel(client, rotor):
    h = signup(client)
    track = upload(client, h)
    rotor.finish_import(track["id"])
    order = client.post("/api/orders", headers=h, json={"track_id": track["id"], "style_id": 72, "variant_id": 1}).json()["order"]
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=h).json()["status"] == "cancelled"


def test_artwork_is_required_on_upload(client):
    h = signup(client)
    r = client.post("/api/tracks", headers=h, data={"name": "x"}, files={"audio": ("song.mp3", b"ID3")})
    assert r.status_code == 422


def test_track_waits_for_artwork_import(client, rotor):
    h = signup(client)
    track = upload(client, h)
    rotor.finish_import(track["id"], artwork=False)  # audio imported, artwork not yet
    assert client.get(f"/api/tracks/{track['id']}", headers=h).json()["status"] == "processing"
    rotor.finish_import(track["id"])
    assert client.get(f"/api/tracks/{track['id']}", headers=h).json()["status"] == "ready"


def test_add_artwork_to_track_without_it(client, rotor):
    h = signup(client)
    track = upload(client, h)
    rotor.finish_import(track["id"])
    # Simulate a track saved before artwork was required.
    get_database().tracks.update_one({"_id": track["id"]}, {"$set": {"artwork_path": None}})
    r = client.post(f"/api/tracks/{track['id']}/trailers", headers=h)
    assert r.status_code == 409 and "artwork" in r.json()["detail"]

    r = client.post(f"/api/tracks/{track['id']}/artwork", headers=h, files={"artwork": ("c.jpg", b"jpg")})
    assert r.status_code == 200 and r.json()["status"] == "processing" and r.json()["artwork_url"]
    rotor.finish_import(track["id"])
    assert client.post(f"/api/tracks/{track['id']}/trailers", headers=h).status_code == 200


def test_rotor_400_message_is_passed_through(client, rotor):
    h = signup(client)
    track = upload(client, h)
    rotor.finish_import(track["id"])
    rotor.trailer_error = RotorError(400, '{"errors":[{"detail":"Something specific"}]}')
    r = client.post(f"/api/tracks/{track['id']}/trailers", headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "Rotor rejected the request: Something specific"
