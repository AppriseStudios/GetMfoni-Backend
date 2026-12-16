"""MongoDB documents.

Each model maps to one collection. `id` is stored as `_id` (a UUID string).
Use `to_doc()` to insert and `Model.from_doc(doc)` to load.
"""

import enum
import uuid
from datetime import datetime, timezone
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field


def _uuid() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.now(timezone.utc)


class Document(BaseModel):
    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)

    id: str = Field(default_factory=_uuid, alias="_id")

    def to_doc(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)

    @classmethod
    def from_doc(cls, doc: dict[str, Any] | None) -> Self | None:
        return cls.model_validate(doc) if doc else None


class User(Document):
    email: str  # stored lower-case, unique index
    password_hash: str
    name: str = ""
    created_at: datetime = Field(default_factory=now)


class TrackStatus(str, enum.Enum):
    processing = "processing"  # Rotor is still importing the audio
    ready = "ready"
    failed = "failed"


class Track(Document):
    # `id` is also used as the track id on Rotor.
    user_id: str
    name: str
    artist_name: str = ""
    audio_path: str
    artwork_path: str | None = None
    audio_size: int | None = None  # bytes
    artwork_size: int | None = None
    status: TrackStatus = TrackStatus.processing
    error: str | None = None
    created_at: datetime = Field(default_factory=now)
    # Set when the user deletes the track. The document is kept because paid orders refer to it.
    deleted_at: datetime | None = None


class OrderStatus(str, enum.Enum):
    pending_payment = "pending_payment"
    paid = "paid"            # payment confirmed, render not yet started on Rotor
    rendering = "rendering"  # Rotor is rendering the final video
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class Order(Document):
    user_id: str
    track_id: str

    style_id: int
    style_title: str = ""
    variant_id: int
    aspect_ratio: str = ""

    amount_cents: int
    currency: str
    status: OrderStatus = OrderStatus.pending_payment
    payment_provider: str
    payment_ref: str | None = None

    progress: int = 0  # 0-100
    video_url: str | None = None
    error: str | None = None

    created_at: datetime = Field(default_factory=now)
    paid_at: datetime | None = None
    completed_at: datetime | None = None
    hidden: bool = False  # the user removed it from their project list
