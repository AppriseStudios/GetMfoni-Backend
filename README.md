# Apprise Music – backend

Python (FastAPI) backend for app.apprisestudios.com. Users sign up with Apprise,
upload tracks, preview video styles and buy final videos. Video creation is done by
the Rotor Videos Partner API; orders and payments are handled here.

## Run locally

```bash
cd backend
uv venv .venv && uv pip install -p .venv -r requirements.txt   # or: python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # then fill in MONGODB_URL / ROTOR_CLIENT_ID / ROTOR_CLIENT_SECRET / JWT_SECRET
.venv/bin/uvicorn app.main:app --reload
```

API docs: http://localhost:8000/docs (disabled when `ENV=production`).

Tests (Rotor and MongoDB are faked with mongomock, no network): `.venv/bin/python -m pytest`

## User flow and endpoints

All endpoints except register/login need `Authorization: Bearer <token>`.

| Step | Endpoint |
|---|---|
| Sign up / log in | `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me` |
| Upload a track (multipart: `name`, `artist_name`, `audio`, `artwork`; Rotor needs artwork for every video) | `POST /api/tracks` |
| Add or replace cover art on an existing track | `POST /api/tracks/{id}/artwork` |
| Wait until `status` is `ready` (Rotor has imported audio and artwork) | `GET /api/tracks/{id}`; `GET /api/tracks`; `POST /api/tracks/{id}/retry` if `failed` |
| List styles and formats | `GET /api/styles` |
| 5-second trailer in every style | `POST` then poll `GET /api/tracks/{id}/trailers` |
| Full previews of one style in every format | `POST /api/tracks/{id}/previews` `{style_id}`, poll `GET /api/tracks/{id}/previews/{style_id}` |
| Price | `GET /api/price` |
| Place an order | `POST /api/orders` `{track_id, style_id, variant_id}` → `checkout_url` |
| Track order / render progress | `GET /api/orders/{id}`, `GET /api/orders` |
| Rename / delete a track | `PATCH /api/tracks/{id}`, `DELETE /api/tracks/{id}` |
| Get the payment page again for an unpaid order | `POST /api/orders/{id}/checkout` |
| Cancel an unpaid order | `POST /api/orders/{id}/cancel` |
| Remove an order from the list | `DELETE /api/orders/{id}` |
| Download (fresh signed link from Rotor) | `GET /api/orders/{id}/download` |

Order statuses: `pending_payment → paid → rendering → completed` (or `cancelled`).
The final video is only rendered on Rotor after payment. If Rotor fails to start the
render, the order stays `paid` with an `error` and the background poller retries.

## Payments

- `PAYMENT_PROVIDER=dev`: no real payment; call `POST /api/orders/{id}/dev-pay`.
  Refused at startup in production.
- `PAYMENT_PROVIDER=stripe`: `checkout_url` is a Stripe Checkout page. Set
  `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and point a Stripe webhook
  (`checkout.session.completed`, `checkout.session.async_payment_succeeded`) at
  `https://<backend>/api/payments/stripe/webhook`.

## Deployment notes

- Rotor downloads uploads from `PUBLIC_BASE_URL/media/...`, so the backend must be
  reachable from the internet over HTTPS.
- A background task checks Rotor every `RENDER_POLL_SECONDS`. Run one process
  (or set it to 0 on all but one) to avoid duplicate polling.
- Database is MongoDB (`MONGODB_URL`, database name taken from the URL path, e.g. `/mfony`).
  Collections: `users`, `tracks`, `orders`. Indexes (incl. unique email) are created on startup.
  In MongoDB Atlas, allow the production server's IP under Network Access.
- Set `ENV=production`, a 32+ character `JWT_SECRET`, and `FRONTEND_ORIGINS`.
# getmfony-backend
