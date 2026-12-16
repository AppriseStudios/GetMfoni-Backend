"""Business logic shared by the routes and the background poller."""

import json
import logging

from fastapi import HTTPException
from pymongo.database import Database

from app import storage
from app.config import get_settings
from app.db import save
from app.models import Order, OrderStatus, Track, TrackStatus, User, now
from app.rotor import RotorClient, RotorError

log = logging.getLogger(__name__)


def _rotor_detail(e: RotorError) -> str:
    """Rotor errors are either plain text or JSON:API {"errors":[{"title":...}]}."""
    try:
        errors = json.loads(e.message).get("errors") or []
        if errors:
            return errors[0].get("detail") or errors[0].get("title") or e.message
    except (ValueError, AttributeError):
        pass
    return e.message


def rotor_http_error(e: RotorError) -> HTTPException:
    if e.status_code in (400, 422):
        return HTTPException(400, f"The video service rejected the request: {_rotor_detail(e)}")
    if e.status_code == 402:
        return HTTPException(402, "Videos cannot be made right now because the video quota is used up")
    if e.status_code == 404:
        return HTTPException(404, "Not available yet")
    return HTTPException(502, "The video service returned an error, please try again")


# ---- tracks -----------------------------------------------------------------


def send_track_to_rotor(db: Database, rotor: RotorClient, user: User, track: Track) -> None:
    try:
        rotor.user_token(user.id, user.email)
        rotor.create_track(user.id, track.id, track.name, storage.public_url(track.audio_path))
        if track.artwork_path:
            rotor.create_artwork(user.id, track.id, storage.public_url(track.artwork_path))
        save(db, "tracks", track, status=TrackStatus.processing, error=None)
    except RotorError as e:
        save(db, "tracks", track, status=TrackStatus.failed, error=_rotor_detail(e))


def send_artwork_to_rotor(db: Database, rotor: RotorClient, user: User, track: Track) -> None:
    try:
        rotor.create_artwork(user.id, track.id, storage.public_url(track.artwork_path))
        save(db, "tracks", track, status=TrackStatus.processing, error=None)
    except RotorError as e:
        save(db, "tracks", track, status=TrackStatus.failed, error=_rotor_detail(e))


def refresh_track(db: Database, rotor: RotorClient, track: Track) -> Track:
    """Rotor imports audio and artwork asynchronously. Rotor needs both before it
    can make any video, so the track is ready once both report a url."""
    if track.status != TrackStatus.processing:
        return track
    try:
        audio_ok = bool(rotor.get_track(track.user_id, track.id).get("url"))
        artwork_ok = bool(track.artwork_path) and bool(rotor.get_artwork(track.user_id, track.id).get("url"))
    except RotorError as e:
        if e.status_code != 404:
            log.warning("refresh_track %s: %s", track.id, e)
        return track
    if audio_ok and artwork_ok:
        save(db, "tracks", track, status=TrackStatus.ready)
    return track


def require_ready(db: Database, rotor: RotorClient, track: Track) -> None:
    if not track.artwork_path:
        raise HTTPException(409, "Add cover artwork to this track first (POST /api/tracks/{id}/artwork)")
    refresh_track(db, rotor, track)
    if track.status == TrackStatus.failed:
        raise HTTPException(409, f"The track failed to import: {track.error}")
    if track.status != TrackStatus.ready:
        raise HTTPException(409, "The track is still being processed")


# ---- orders -----------------------------------------------------------------


def find_variant(rotor: RotorClient, user: User, style_id: int, variant_id: int) -> tuple[dict, dict]:
    try:
        styles = rotor.get_styles(user.id)
    except RotorError as e:
        raise rotor_http_error(e)
    for style in styles:
        if style["id"] == style_id:
            for variant in style.get("variants", []):
                if variant["id"] == variant_id:
                    return style, variant
            raise HTTPException(400, "This format is not available for the chosen style")
    raise HTTPException(400, "Unknown style")


def create_order(db: Database, rotor: RotorClient, user: User, track: Track, style_id: int, variant_id: int) -> Order:
    require_ready(db, rotor, track)

    # Rotor keeps one video per track and variant, so ordering the same one again
    # would charge the user twice for the same file. Give back the existing order.
    existing = Order.from_doc(
        db.orders.find_one(
            {
                "user_id": user.id,
                "track_id": track.id,
                "variant_id": variant_id,
                "status": {"$nin": [OrderStatus.cancelled.value, OrderStatus.failed.value]},
            }
        )
    )
    if existing:
        save(db, "orders", existing, hidden=False)
        return existing

    style, variant = find_variant(rotor, user, style_id, variant_id)

    s = get_settings()
    order = Order(
        user_id=user.id,
        track_id=track.id,
        style_id=style_id,
        style_title=style.get("title", ""),
        variant_id=variant_id,
        aspect_ratio=variant.get("aspect_ratio", ""),
        amount_cents=s.video_price_cents,
        currency=s.currency,
        payment_provider=s.payment_provider,
    )
    db.orders.insert_one(order.to_doc())
    return order


def mark_paid(db: Database, rotor: RotorClient, order: Order) -> Order:
    """Idempotent: payment webhooks can arrive more than once.

    A cancelled order that still gets paid (e.g. the user finished checkout in
    another tab) is honoured, since the money was taken.
    """
    result = db.orders.update_one(
        {"_id": order.id, "status": {"$in": [OrderStatus.pending_payment.value, OrderStatus.cancelled.value]}},
        {"$set": {"status": OrderStatus.paid.value, "paid_at": now(), "hidden": False}},
    )
    if result.modified_count:
        start_render(db, rotor, order)
    return _reload(db, order)


def start_render(db: Database, rotor: RotorClient, order: Order) -> None:
    """Ask Rotor to render the final video.

    The order is claimed with a single conditional update first, so a payment
    webhook and the poller can never start the same render twice. On failure the
    order goes back to 'paid' and the poller retries it.
    """
    claimed = db.orders.update_one(
        {"_id": order.id, "status": OrderStatus.paid.value},
        {"$set": {"status": OrderStatus.rendering.value}},
    ).modified_count
    if not claimed:
        return
    try:
        rotor.create_video(order.user_id, order.track_id, order.style_id, order.variant_id)
    except RotorError as e:
        db.orders.update_one(
            {"_id": order.id},
            {"$set": {"status": OrderStatus.paid.value, "error": f"Render could not start: {e.message}"}},
        )
        log.error("start_render %s: %s", order.id, e)
        return
    db.orders.update_one({"_id": order.id}, {"$set": {"error": None}})


def _reload(db: Database, order: Order) -> Order:
    return Order.from_doc(db.orders.find_one({"_id": order.id})) or order


def _output_for(video_set: dict, variant_id: int) -> dict | None:
    for out in video_set.get("outputs", []):
        if out.get("variant_id") == variant_id:
            return out
    return None


def refresh_render(db: Database, rotor: RotorClient, order: Order) -> Order:
    if order.status != OrderStatus.rendering:
        return order
    try:
        out = _output_for(rotor.get_video(order.user_id, order.track_id, order.variant_id), order.variant_id)
    except RotorError as e:
        if e.status_code != 404:
            log.warning("refresh_render %s: %s", order.id, e)
        return order
    if not out:
        return order

    progress = max(order.progress, min(100, int(out.get("progress") or 0)))
    # Rotor fills video_url only once the file is uploaded.
    if out.get("video_url"):
        save(
            db, "orders", order,
            status=OrderStatus.completed, progress=100, video_url=out["video_url"], completed_at=now(),
        )
    elif progress != order.progress:
        save(db, "orders", order, progress=progress)
    return order


def fresh_video_url(rotor: RotorClient, order: Order) -> str | None:
    """Rotor's file links are signed and expire, so fetch a current one for each download."""
    try:
        out = _output_for(rotor.get_video(order.user_id, order.track_id, order.variant_id), order.variant_id)
        if out and out.get("video_url"):
            return out["video_url"]
    except RotorError as e:
        log.warning("fresh_video_url %s: %s", order.id, e)
    return order.video_url


def poll_once(db: Database, rotor: RotorClient) -> None:
    """Advance everything that is waiting on Rotor. Called periodically in the background."""
    for doc in list(db.tracks.find({"status": TrackStatus.processing.value, "deleted_at": None})):
        refresh_track(db, rotor, Track.from_doc(doc))
    for doc in list(db.orders.find({"status": OrderStatus.paid.value})):
        start_render(db, rotor, Order.from_doc(doc))
    for doc in list(db.orders.find({"status": OrderStatus.rendering.value})):
        refresh_render(db, rotor, Order.from_doc(doc))
