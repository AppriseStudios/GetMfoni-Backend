from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.database import Database

from app.db import get_db
from app.models import Order, Track, User
from app.security import decode_access_token

_bearer = HTTPBearer(auto_error=False)


def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Database = Depends(get_db),
) -> User:
    user_id = decode_access_token(creds.credentials) if creds else None
    user = User.from_doc(db.users.find_one({"_id": user_id})) if user_id else None
    if not user:
        raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    return user


def owned_track(db: Database, user: User, track_id: str) -> Track:
    track = Track.from_doc(db.tracks.find_one({"_id": track_id, "user_id": user.id, "deleted_at": None}))
    if not track:
        raise HTTPException(404, "Track not found")
    return track


def owned_order(db: Database, user: User, order_id: str) -> Order:
    order = Order.from_doc(db.orders.find_one({"_id": order_id, "user_id": user.id}))
    if not order:
        raise HTTPException(404, "Order not found")
    return order
