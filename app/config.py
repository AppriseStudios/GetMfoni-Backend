from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    public_base_url: str = "http://localhost:8000"
    frontend_origins: str = "http://localhost:3000"

    # Read from MONGODB_URL, or DATABASE_URL if that is what .env uses.
    mongodb_url: str = Field(
        default="mongodb://localhost:27017/mfony",
        validation_alias=AliasChoices("MONGODB_URL", "DATABASE_URL"),
    )
    media_dir: str = "./media"
    media_storage: str = "local"  # "local" or "gridfs" (see app/storage.py)

    jwt_secret: str = "change-me"
    jwt_expire_minutes: int = 60 * 24 * 7

    rotor_api_base: str = "https://api.rotorvideos.com"
    rotor_client_id: str = ""
    rotor_client_secret: str = ""

    video_price_cents: int = 1500
    currency: str = "gbp"

    payment_provider: str = "dev"  # "dev" or "stripe"
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    checkout_success_url: str = "http://localhost:3000/dashboard/projects/{order_id}?paid=1"
    checkout_cancel_url: str = "http://localhost:3000/dashboard/projects/{order_id}?cancelled=1"

    render_poll_seconds: int = 30

    max_audio_mb: int = 300
    max_artwork_mb: int = 20

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.frontend_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production:
        if s.jwt_secret == "change-me" or len(s.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set to a random string of 32+ characters in production")
        if s.payment_provider == "dev":
            raise RuntimeError("PAYMENT_PROVIDER=dev is not allowed in production")
    return s
