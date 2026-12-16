from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pymongo import DESCENDING
from pymongo.database import Database

from app import storage
from app.config import get_settings
from app.db import get_db, save
from app.deps import current_user, owned_track
from app.models import Track, TrackStatus, User, now
from app.rotor import RotorClient, RotorError, get_rotor
from app.schemas import PreviewIn, StyleOut, TrackOut, TrackUpdateIn, VideoSet
from app.services import (
    refresh_track,
    require_ready,
    rotor_http_error,
    send_artwork_to_rotor,
    send_track_to_rotor,
)

router = APIRouter(prefix="/api", tags=["tracks"])


def track_out(t: Track) -> TrackOut:
    return TrackOut(
        id=t.id,
        name=t.name,
        artist_name=t.artist_name,
        audio_url=storage.public_url(t.audio_path),
        audio_size=t.audio_size,
        artwork_size=t.artwork_size,
        artwork_url=storage.public_url(t.artwork_path) if t.artwork_path else None,
        status=t.status,
        error=t.error,
        created_at=t.created_at,
    )


@router.post("/tracks", response_model=TrackOut, status_code=201)
def upload_track(
    name: str = Form(..., min_length=1, max_length=300),
    artist_name: str = Form("", max_length=300),
    audio: UploadFile = File(...),
    artwork: UploadFile = File(..., description="Cover art. Rotor needs it to make any video."),
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    s = get_settings()
    audio_path = storage.save_upload(audio, f"{user.id}/audio", storage.AUDIO_EXTENSIONS, s.max_audio_mb)
    try:
        artwork_path = storage.save_upload(
            artwork, f"{user.id}/artwork", storage.ARTWORK_EXTENSIONS, s.max_artwork_mb
        )
    except HTTPException:
        storage.delete(audio_path)
        raise

    track = Track(
        user_id=user.id,
        name=name,
        artist_name=artist_name,
        audio_path=audio_path,
        artwork_path=artwork_path,
        audio_size=storage.size(audio_path),
        artwork_size=storage.size(artwork_path),
    )
    db.tracks.insert_one(track.to_doc())
    send_track_to_rotor(db, rotor, user, track)
    return track_out(track)


@router.get("/tracks", response_model=list[TrackOut])
def list_tracks(user: User = Depends(current_user), db: Database = Depends(get_db)):
    docs = db.tracks.find({"user_id": user.id, "deleted_at": None}).sort("created_at", DESCENDING)
    return [track_out(Track.from_doc(d)) for d in docs]


@router.get("/tracks/{track_id}", response_model=TrackOut)
def get_track(
    track_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    return track_out(refresh_track(db, rotor, owned_track(db, user, track_id)))


@router.patch("/tracks/{track_id}", response_model=TrackOut)
def update_track(
    track_id: str,
    body: TrackUpdateIn,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
):
    track = owned_track(db, user, track_id)
    fields = body.model_dump(exclude_none=True)
    if fields:
        save(db, "tracks", track, **fields)
    return track_out(track)


@router.delete("/tracks/{track_id}", status_code=204)
def delete_track(track_id: str, user: User = Depends(current_user), db: Database = Depends(get_db)):
    """Remove a track and its files. Videos already ordered from it are kept: Rotor has its own copy."""
    track = owned_track(db, user, track_id)
    artwork_path = track.artwork_path
    save(db, "tracks", track, deleted_at=now(), artwork_path=None)
    storage.delete(track.audio_path)
    storage.delete(artwork_path)


@router.post("/tracks/{track_id}/artwork", response_model=TrackOut)
def add_artwork(
    track_id: str,
    artwork: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    """Add or replace a track's cover art. The track goes back to 'processing' until Rotor has it."""
    track = owned_track(db, user, track_id)
    new_path = storage.save_upload(
        artwork, f"{user.id}/artwork", storage.ARTWORK_EXTENSIONS, get_settings().max_artwork_mb
    )
    old_path = track.artwork_path
    save(db, "tracks", track, artwork_path=new_path, artwork_size=storage.size(new_path))
    send_artwork_to_rotor(db, rotor, user, track)
    if old_path and old_path != new_path:
        storage.delete(old_path)
    return track_out(track)


@router.post("/tracks/{track_id}/retry", response_model=TrackOut)
def retry_track(
    track_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, track_id)
    if track.status != TrackStatus.failed:
        raise HTTPException(409, "Only a failed track can be retried")
    send_track_to_rotor(db, rotor, user, track)
    return track_out(track)


@router.get("/styles", response_model=list[StyleOut])
def list_styles(user: User = Depends(current_user), rotor: RotorClient = Depends(get_rotor)):
    try:
        return rotor.get_styles(user.id)
    except RotorError as e:
        raise rotor_http_error(e)


# Trailers: a 5-second clip of the track in every style, to help the user choose.
@router.post("/tracks/{track_id}/trailers", response_model=VideoSet)
def create_trailers(
    track_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, track_id)
    require_ready(db, rotor, track)
    try:
        return rotor.create_trailers(user.id, track.id)
    except RotorError as e:
        raise rotor_http_error(e)


@router.get("/tracks/{track_id}/trailers", response_model=VideoSet)
def get_trailers(
    track_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, track_id)
    try:
        return rotor.get_trailers(user.id, track.id)
    except RotorError as e:
        raise rotor_http_error(e)


# Previews: the chosen style in every format (16:9, 9:16, 1:1).
@router.post("/tracks/{track_id}/previews", response_model=VideoSet)
def create_previews(
    track_id: str,
    body: PreviewIn,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, track_id)
    require_ready(db, rotor, track)
    try:
        return rotor.create_previews(user.id, track.id, body.style_id)
    except RotorError as e:
        raise rotor_http_error(e)


@router.get("/tracks/{track_id}/previews/{style_id}", response_model=VideoSet)
def get_previews(
    track_id: str,
    style_id: int,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, track_id)
    try:
        return rotor.get_previews(user.id, track.id, style_id)
    except RotorError as e:
        raise rotor_http_error(e)
