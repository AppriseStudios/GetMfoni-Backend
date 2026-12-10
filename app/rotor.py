"""Client for the Rotor Videos Partner API (https://developers.rotorvideos.com).

Two kinds of token:
- Partner token: POST /oauth/token with client credentials (about 2 hours).
- User token: POST /api/partner/v1/register with our user id (about 72 hours).

Neither has a refresh token, so both are re-requested when they are close to
expiring, or when Rotor answers 401.
"""

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

API = "/api/partner/v1"
EXPIRY_MARGIN = 300  # renew this many seconds before a token expires


class RotorError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(f"Rotor API {status_code}: {message}")
        self.status_code = status_code
        self.message = message


@dataclass
class _Token:
    value: str
    expires_at: float

    def valid(self) -> bool:
        return time.time() < self.expires_at - EXPIRY_MARGIN


class RotorClient:
    def __init__(self, base_url: str, client_id: str, client_secret: str, timeout: float = 30.0):
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = httpx.Client(base_url=base_url, timeout=timeout)
        self._lock = threading.Lock()
        self._partner_token: _Token | None = None
        self._user_tokens: dict[str, _Token] = {}

    # ---- tokens -------------------------------------------------------------

    def _partner(self, force: bool = False) -> str:
        with self._lock:
            if not force and self._partner_token and self._partner_token.valid():
                return self._partner_token.value
            if not self._client_id or not self._client_secret:
                raise RotorError(500, "ROTOR_CLIENT_ID / ROTOR_CLIENT_SECRET are not configured")
            r = self._http.post(
                "/oauth/token",
                auth=(self._client_id, self._client_secret),
                data={"grant_type": "client_credentials"},
            )
            body = self._json_or_raise(r)
            self._partner_token = _Token(body["access_token"], time.time() + int(body["expires_in"]))
            return self._partner_token.value

    def user_token(self, user_id: str, email: str | None = None, force: bool = False) -> str:
        """Register (or fetch) the Rotor user linked to our user id and return its token."""
        tok = self._user_tokens.get(user_id)
        if not force and tok and tok.valid():
            return tok.value

        attributes: dict[str, Any] = {"remote_user_id": user_id}
        if email:
            attributes["remote_email"] = email
        payload = {"data": {"type": "user", "attributes": attributes}}

        for attempt in range(2):
            r = self._http.post(
                f"{API}/register",
                json=payload,
                headers={"Authorization": f"Bearer {self._partner(force=attempt > 0)}"},
            )
            if r.status_code == 401 and attempt == 0:
                continue
            body = self._json_or_raise(r)
            attrs = body["data"]["attributes"]
            tok = _Token(attrs["access_token"], time.time() + int(attrs["expires_in"]))
            self._user_tokens[user_id] = tok
            return tok.value
        raise RotorError(401, "could not authorise with Rotor")

    # ---- requests -----------------------------------------------------------

    def _request(self, user_id: str, method: str, path: str, json: Any = None) -> Any:
        for attempt in range(2):
            token = self.user_token(user_id, force=attempt > 0)
            r = self._http.request(
                method, f"{API}{path}", json=json, headers={"Authorization": f"Bearer {token}"}
            )
            if r.status_code == 401 and attempt == 0:
                continue
            return self._json_or_raise(r)
        raise RotorError(401, "could not authorise with Rotor")

    @staticmethod
    def _json_or_raise(r: httpx.Response) -> Any:
        if r.is_success:
            return r.json() if r.content else {}
        message = r.text[:500]
        log.warning("Rotor %s %s -> %s %s", r.request.method, r.request.url.path, r.status_code, message)
        raise RotorError(r.status_code, message)

    # ---- API ----------------------------------------------------------------

    def create_track(self, user_id: str, track_id: str, name: str, url: str) -> dict:
        body = {"data": {"attributes": {"id": track_id, "name": name, "url": url}}}
        return self._request(user_id, "POST", "/tracks", body)["data"]["attributes"]

    def get_track(self, user_id: str, track_id: str) -> dict:
        return self._request(user_id, "GET", f"/tracks/{track_id}")["data"]["attributes"]

    def create_artwork(self, user_id: str, track_id: str, url: str) -> dict:
        body = {"data": {"attributes": {"url": url}}}
        return self._request(user_id, "POST", f"/tracks/{track_id}/artwork", body)["data"]["attributes"]

    def get_artwork(self, user_id: str, track_id: str) -> dict:
        return self._request(user_id, "GET", f"/tracks/{track_id}/artwork")["data"]["attributes"]

    def get_styles(self, user_id: str) -> list[dict]:
        return [s["attributes"] for s in self._request(user_id, "GET", "/styles")["data"]]

    def create_trailers(self, user_id: str, track_id: str) -> dict:
        return self._request(user_id, "POST", f"/tracks/{track_id}/trailers")["data"]["attributes"]

    def get_trailers(self, user_id: str, track_id: str) -> dict:
        return self._request(user_id, "GET", f"/tracks/{track_id}/trailers")["data"]["attributes"]

    def create_previews(self, user_id: str, track_id: str, style_id: int) -> dict:
        body = {"data": {"attributes": {"style_id": style_id}}}
        return self._request(user_id, "POST", f"/tracks/{track_id}/previews", body)["data"]["attributes"]

    def get_previews(self, user_id: str, track_id: str, style_id: int) -> dict:
        return self._request(user_id, "GET", f"/tracks/{track_id}/previews/{style_id}")["data"]["attributes"]

    def create_video(self, user_id: str, track_id: str, style_id: int, variant_id: int) -> dict:
        body = {"data": {"attributes": {"style_id": style_id, "variant_id": variant_id}}}
        return self._request(user_id, "POST", f"/tracks/{track_id}/videos", body)["data"]["attributes"]

    def get_video(self, user_id: str, track_id: str, variant_id: int) -> dict:
        return self._request(user_id, "GET", f"/tracks/{track_id}/videos/{variant_id}")["data"]["attributes"]


_client: RotorClient | None = None


def get_rotor() -> RotorClient:
    global _client
    if _client is None:
        s = get_settings()
        _client = RotorClient(s.rotor_api_base, s.rotor_client_id, s.rotor_client_secret)
    return _client
