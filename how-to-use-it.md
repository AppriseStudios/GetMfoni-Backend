# Testing one song track from the API docs page

Dec 10, 2026

## Before you start

This guide takes one song from upload to a finished Apprise video, using only the browser page at `/docs`. Steps 1–11 are free to repeat; step 12 starts a final render and probably uses a credit on the client's Rotor account, so get the client's approval before running it.

You need:

- The backend project on your machine (`get-mfony/backend`), with `.env` filled in. `PAYMENT_PROVIDER` must stay `dev` so the fake payment button appears.
- **ngrok** (already installed). Rotor's servers download your MP3 from a public link, and they cannot reach `localhost`.
- A real song file under 10 minutes and 300 MB: WAV, MP3, M4A, AAC, OGG, FLAC or AIFF.
- Cover art for the song (required): JPEG, PNG, GIF or TIFF, up to 20 MB.
- Three terminal windows: one for ngrok, one for the backend, one spare.

## Setup

1. **Start ngrok.** In terminal 1, run:

   ```bash
   ngrok http 8000
   ```

   Copy the `Forwarding` address, for example `https://ab12-34-56.ngrok-free.app`. Leave this window open.
2. **Point the backend at that address.** Open `backend/.env` and set:

   ```
   PUBLIC_BASE_URL=https://ab12-34-56.ngrok-free.app
   ```

   Use your own address, with no `/` at the end. The free ngrok plan gives a new address each time it starts, so repeat this step after every ngrok restart.
3. **Start the backend and open the docs page.** In terminal 2, run:

   ```bash
   cd /Users/bitfire/Documents/get-mfony/backend
   .venv/bin/uvicorn app.main:app --reload
   ```

   Wait for `Application startup complete`, then open <http://localhost:8000/docs> in your browser. You will see the endpoints grouped under **auth**, **tracks**, **orders** and **health**.

## Upload the song and preview it

Every endpoint below works the same way in `/docs`: click its row to expand it, click **Try it out**, fill in the fields, then click **Execute**. The answer appears under **Responses**, in the **Response body** box.

### Step 4: Create a test account

Open **POST /api/auth/register** under **auth**. Replace the example body with:

```json
{
  "email": "test1@example.com",
  "password": "password123",
  "name": "Test Artist"
}
```

Execute. A `201` response holds an `access_token`. Copy its value, without the quotes. If you get `409`, the account already exists: use **POST /api/auth/login** with the same email and password instead.

### Step 5: Log in on the docs page

Click **Authorize** (the lock button, top right). Paste the token into the **Value** box, without typing `Bearer` in front, then click **Authorize** and **Close**.

Check it worked: **GET /api/auth/me** should return your email. The token lasts 7 days; after that, repeat step 4 with login.

### Step 6: Upload the song

Open **POST /api/tracks** under **tracks** and fill in the form:

| Field | What to enter |
| --- | --- |
| `name` | The song title, e.g. `My Test Song` |
| `artist_name` | The artist, e.g. `Test Artist` |
| `audio` | Click **Choose File** and pick the song |
| `artwork` | Required: pick the cover image. Rotor cannot make any video without it |

Execute. A `201` response shows the track with `"status": "processing"`. Copy its `id`; every later step needs it.

A track uploaded earlier without artwork cannot make videos. Add the cover with **POST /api/tracks/{track\_id}/artwork** (track id plus an `artwork` file); the track goes back to `processing` until Rotor has it.

### Step 7: Wait until the track is ready

Open **GET /api/tracks/{track\_id}**, paste the id, and execute. Repeat every 15–30 seconds until `status` is `ready`, usually within a minute.

A track is `ready` only once Rotor has imported both the song and the cover art.

While you wait, the ngrok window should show `GET /media/...` lines: that is Rotor downloading your file. If none appear, see Troubleshooting.

### Step 8: Pick a style

Execute **GET /api/styles**. It lists Rotor's styles, each with three `variants`, one per format. Note one style's `id` and the `id` of the variant you want; step 11 needs both. The styles on the account as of today:

| Style | `style_id` |
| --- | --- |
| Switch | 72 |
| Neo Tokyo | 119 |
| Tunnel Spectrum | 127 |
| Analog | 245 |
| Graffiti Station | 288 |
| Study Break | 341 |

Each style comes as Landscape (`16x9`), Vertical (`9x16`) and Square (`1x1`). The variant ids differ per style, so read them from the response.

### Step 9: Watch short trailers in every style

Execute **POST /api/tracks/{track\_id}/trailers** with your track id. Rotor starts a 5-second clip of your song in each style; the response shows `"video_url": null` while they render.

Then execute **GET /api/tracks/{track\_id}/trailers** every 30 seconds or so. When an output has a `video_url`, open that link in a new browser tab to watch it.

### Step 10: Watch full previews of one style

Open **POST /api/tracks/{track\_id}/previews**, enter the track id, and set the body to your chosen style:

```json
{ "style_id": 72 }
```

Execute, then use **GET /api/tracks/{track\_id}/previews/{style\_id}** with the same two values until the three outputs (16x9, 9x16, 1x1) have a `video_url`. Previews run the full length of the song, so they take longer than trailers.

## Make the final video

Placing an order is free; the render starts only at step 12, after the fake payment. Run step 12 once, and only with the client's approval.

### Step 11: Place an order

Open **POST /api/orders** under **orders** and send your track id with the style and variant from step 8:

```json
{
  "track_id": "paste-the-track-id",
  "style_id": 72,
  "variant_id": 123
}
```

Execute. A `201` response shows the order with `"status": "pending_payment"` and `"checkout_url": null` (there is no real payment page in dev mode). Copy the order's `id`. **GET /api/price** shows what the order costs.

### Step 12: Pay with the fake payment

Open **POST /api/orders/{order\_id}/dev-pay**, paste the order id, and execute. The order moves to `rendering` and Rotor starts the final HD video. This endpoint only exists while `PAYMENT_PROVIDER=dev`; it disappears in production, where Stripe confirms payments.

### Step 13: Follow the render

Execute **GET /api/orders/{order\_id}** every minute or so. `progress` climbs from 0 to 100, and `status` changes to `completed` when the file is ready. The backend also checks Rotor by itself every 30 seconds, so the order completes even if you stop checking.

### Step 14: Download the video

Execute **GET /api/orders/{order\_id}/download**. The response holds a `url`; open it in a new tab to watch or save the MP4. The link expires after a while, so call this endpoint again for a fresh one.

## Troubleshooting

| What you see | Cause | Fix |
| --- | --- | --- |
| `401 Not authenticated` | Not logged in on the docs page, or the token expired | Repeat steps 4–5 |
| Track stays `processing`, no `/media/` lines in ngrok | Rotor cannot reach your file | Check `PUBLIC_BASE_URL` matches the current ngrok address, restart the backend, upload again |
| Track shows `failed` | Rotor rejected the upload | Read the `error` field, then run **POST /api/tracks/{track\_id}/retry** |
| `400` on upload | Unsupported file type | Use one of the audio or image formats listed in Before you start |
| `413` on upload | File too large | Audio up to 300 MB, artwork up to 20 MB |
| `409 The track is still being processed` | Track not `ready` yet | Wait for step 7 to show `ready` |
| `400 Unknown style` or format not available | Wrong `style_id` or `variant_id` | Copy both again from **GET /api/styles** |
| `402 ... video quota is used up` | No credits left on the Rotor account | Ask the client to top up the Rotor account |
| `502` from any endpoint | Rotor returned an error | Wait a minute and retry; the backend terminal shows the details |
| Order stays `paid` with an `error` | Rotor could not start the render | The backend retries by itself every 30 seconds |
| **dev-pay** is missing from the page | `PAYMENT_PROVIDER` is not `dev` | Set `PAYMENT_PROVIDER=dev` in `.env` and restart the backend |
