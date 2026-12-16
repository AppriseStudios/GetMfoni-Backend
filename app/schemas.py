from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models import OrderStatus, TrackStatus


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    name: str
    created_at: datetime


class AuthOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class TrackOut(BaseModel):
    id: str
    name: str
    artist_name: str
    audio_url: str
    audio_size: int | None
    artwork_url: str | None
    artwork_size: int | None
    status: TrackStatus
    error: str | None
    created_at: datetime


class TrackUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    artist_name: str | None = Field(default=None, max_length=300)


class VariantOut(BaseModel):
    id: int
    title: str
    preview: str | None = None
    aspect_ratio: str
    duration: float | None = None


class StyleOut(BaseModel):
    id: int
    title: str
    preview: str | None = None
    variants: list[VariantOut]


class VideoOutput(BaseModel):
    id: int
    title: str | None = None
    duration: float | None = None
    video_url: str | None = None
    style_id: int | None = None
    variant_id: int | None = None
    progress: float | None = None
    progress_message: str | None = None
    aspect_ratio: str | None = None


class VideoSet(BaseModel):
    video_id: int | None = None
    outputs: list[VideoOutput] = []


class PreviewIn(BaseModel):
    style_id: int


class OrderIn(BaseModel):
    track_id: str
    style_id: int
    variant_id: int


class OrderOut(BaseModel):
    id: str
    track_id: str
    track_name: str
    artist_name: str
    artwork_url: str | None
    style_id: int
    style_title: str
    variant_id: int
    aspect_ratio: str
    amount_cents: int
    currency: str
    status: OrderStatus
    progress: int
    error: str | None
    created_at: datetime
    paid_at: datetime | None
    completed_at: datetime | None


class OrderCreatedOut(BaseModel):
    order: OrderOut
    # Send the user here to pay. None with the dev provider.
    checkout_url: str | None


class PriceOut(BaseModel):
    amount_cents: int
    currency: str
    # True while PAYMENT_PROVIDER=dev: no money is taken, the UI calls /dev-pay instead.
    test_mode: bool
