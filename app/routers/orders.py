from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pymongo import DESCENDING
from pymongo.database import Database

from app import payments, storage
from app.config import get_settings
from app.db import get_database, get_db, save
from app.deps import current_user, owned_order, owned_track
from app.models import Order, OrderStatus, Track, User
from app.rotor import RotorClient, get_rotor
from app.schemas import OrderCreatedOut, OrderIn, OrderOut, PriceOut
from app.services import create_order, fresh_video_url, mark_paid, refresh_render

router = APIRouter(prefix="/api", tags=["orders"])


def orders_out(db: Database, orders: list[Order]) -> list[OrderOut]:
    """Add the track's current name and artwork to each order."""
    ids = list({o.track_id for o in orders})
    tracks = {d["_id"]: Track.from_doc(d) for d in db.tracks.find({"_id": {"$in": ids}})}
    out = []
    for o in orders:
        t = tracks.get(o.track_id)
        out.append(
            OrderOut(
                **o.model_dump(include=set(OrderOut.model_fields)),
                track_name=t.name if t else "",
                artist_name=t.artist_name if t else "",
                artwork_url=storage.public_url(t.artwork_path) if t and t.artwork_path else None,
            )
        )
    return out


def order_out(db: Database, order: Order) -> OrderOut:
    return orders_out(db, [order])[0]


def _description(db: Database, order: Order) -> str:
    return f"{order_out(db, order).track_name} – {order.style_title} ({order.aspect_ratio})"


@router.get("/price", response_model=PriceOut)
def price():
    s = get_settings()
    return PriceOut(
        amount_cents=s.video_price_cents, currency=s.currency, test_mode=s.payment_provider == "dev"
    )


@router.post("/orders", response_model=OrderCreatedOut, status_code=201)
def place_order(
    body: OrderIn,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    track = owned_track(db, user, body.track_id)
    order = create_order(db, rotor, user, track, body.style_id, body.variant_id)
    if order.status != OrderStatus.pending_payment:  # already bought
        return OrderCreatedOut(order=order_out(db, order), checkout_url=None)
    return _checkout(db, user, order)


def _checkout(db: Database, user: User, order: Order) -> OrderCreatedOut:
    checkout = payments.resume_checkout(order, _description(db, order), user.email)
    save(db, "orders", order, payment_ref=checkout.payment_ref)
    return OrderCreatedOut(order=order_out(db, order), checkout_url=checkout.checkout_url)


@router.post("/orders/{order_id}/checkout", response_model=OrderCreatedOut)
def resume_checkout(order_id: str, user: User = Depends(current_user), db: Database = Depends(get_db)):
    """Get the payment page again for an order that has not been paid yet."""
    order = owned_order(db, user, order_id)
    if order.status != OrderStatus.pending_payment:
        raise HTTPException(409, "This order is not waiting for payment")
    return _checkout(db, user, order)


@router.get("/orders", response_model=list[OrderOut])
def list_orders(user: User = Depends(current_user), db: Database = Depends(get_db)):
    docs = db.orders.find({"user_id": user.id, "hidden": {"$ne": True}}).sort("created_at", DESCENDING)
    return orders_out(db, [Order.from_doc(d) for d in docs])


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(
    order_id: str,
    user: User = Depends(current_user),
    db: Database = Depends(get_db),
    rotor: RotorClient = Depends(get_rotor),
):
    return order_out(db, refresh_render(db, rotor, owned_order(db, user, order_id)))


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
    return order_out(db, owned_order(db, user, order_id))


@router.delete("/orders/{order_id}", status_code=204)
def delete_order(order_id: str, user: User = Depends(current_user), db: Database = Depends(get_db)):
    """Remove an order from the user's list. The record is kept for accounting; an unpaid one is cancelled."""
    order = owned_order(db, user, order_id)
    db.orders.update_one(
        {"_id": order.id, "status": OrderStatus.pending_payment.value},
        {"$set": {"status": OrderStatus.cancelled.value}},
    )
    hidden = db.orders.update_one(
        {"_id": order.id, "status": {"$nin": [OrderStatus.paid.value, OrderStatus.rendering.value]}},
        {"$set": {"hidden": True}},
    ).matched_count
    if not hidden:
        raise HTTPException(409, "This video is being made. You can remove it once it is finished")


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
    return order_out(db, mark_paid(db, rotor, owned_order(db, user, order_id)))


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
