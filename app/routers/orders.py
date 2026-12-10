from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pymongo import DESCENDING
from pymongo.database import Database

from app import payments
from app.config import get_settings
from app.db import get_database, get_db, save
from app.deps import current_user, owned_order, owned_track
from app.models import Order, OrderStatus, User
from app.rotor import RotorClient, get_rotor
from app.schemas import OrderCreatedOut, OrderIn, OrderOut, PriceOut
from app.services import create_order, fresh_video_url, mark_paid, refresh_render

router = APIRouter(prefix="/api", tags=["orders"])


@router.get("/price", response_model=PriceOut)
def price():
    s = get_settings()
    return PriceOut(amount_cents=s.video_price_cents, currency=s.currency)


@router.post("/orders", response_model=OrderCreatedOut, status_code=201)
def place_order(
    body: OrderIn,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, body.track_id)
    order = create_order(db, rotor, user, track, body.style_id, body.variant_id)
    desc = f"{track.name} – {order.style_title} ({order.aspect_ratio})"
    checkout = payments.create_checkout(order, desc, user.email)
    save(db, "orders", order, payment_ref=checkout.payment_ref)
    return OrderCreatedOut(order=OrderOut.model_validate(order), checkout_url=checkout.checkout_url)


@router.get("/orders", response_model=list[OrderOut])
def list_orders(user: User = Depends(current_user), db: Database = Depends(get_db)):
    docs = db.orders.find({"user_id": user.id}).sort("created_at", DESCENDING)
    return [Order.from_doc(d) for d in docs]


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(
    order_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    return refresh_render(db, rotor, owned_order(db, user, order_id))


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: str, user: User = Depends(current_user), db: Database = Depends(get_db)):
    order = owned_order(db, user, order_id)
    # Conditional update, so a payment arriving at the same moment is not overwritten.
    cancelled = db.orders.update_one(
        {"_id": order.id, "status": OrderStatus.pending_payment.value},
        {"$set": {"status": OrderStatus.cancelled.value}},
    ).modified_count
    if not cancelled:
        raise HTTPException(409, "Only an unpaid order can be cancelled")
    return owned_order(db, user, order_id)


@router.get("/orders/{order_id}/download")
def download(
    order_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    order = owned_order(db, user, order_id)
    if order.status != OrderStatus.completed:
        raise HTTPException(409, "The video is not ready yet")
    url = fresh_video_url(rotor, order)
    if not url:
        raise HTTPException(502, "Could not get the video link")
    return {"url": url}


# Shown in /docs only while PAYMENT_PROVIDER=dev, so it can be clicked when testing.
@router.post(
    "/orders/{order_id}/dev-pay",
    response_model=OrderOut,
    include_in_schema=get_settings().payment_provider == "dev",
)
def dev_pay(
    order_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    """Development only: pretend the payment succeeded."""
    if get_settings().payment_provider != "dev":
        raise HTTPException(404)
    return mark_paid(db, rotor, owned_order(db, user, order_id))


@router.post("/payments/stripe/webhook", include_in_schema=False)
async def stripe_webhook(request: Request):
    if get_settings().payment_provider != "stripe":
        raise HTTPException(404)
    payload = await request.body()
    order_id = payments.parse_stripe_webhook(payload, request.headers.get("stripe-signature"))
    if order_id:
        await run_in_threadpool(_pay_order, order_id)
    return {"received": True}


def _pay_order(order_id: str) -> None:
    db = get_database()
    order = Order.from_doc(db.orders.find_one({"_id": order_id}))
    if order:
        mark_paid(db, get_rotor(), order)
