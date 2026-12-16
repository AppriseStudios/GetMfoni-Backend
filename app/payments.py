"""Payment providers.

- "dev": no real payment. The order is marked paid with POST /api/orders/{id}/dev-pay.
  Refused at startup when ENV=production.
- "stripe": Stripe Checkout. The user is sent to Stripe; Stripe calls
  POST /api/payments/stripe/webhook, which marks the order paid.
"""

from dataclasses import dataclass

from fastapi import HTTPException

from app.config import get_settings
from app.models import Order


@dataclass
class Checkout:
    payment_ref: str | None
    checkout_url: str | None


def create_checkout(order: Order, description: str, customer_email: str) -> Checkout:
    s = get_settings()
    if s.payment_provider == "dev":
        return Checkout(payment_ref=f"dev_{order.id}", checkout_url=None)
    if s.payment_provider == "stripe":
        import stripe

        session = stripe.checkout.Session.create(
            api_key=s.stripe_secret_key,
            mode="payment",
            client_reference_id=order.id,
            customer_email=customer_email,
            metadata={"order_id": order.id},
            line_items=[
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": order.currency,
                        "unit_amount": order.amount_cents,
                        "product_data": {"name": description},
                    },
                }
            ],
            success_url=s.checkout_success_url.format(order_id=order.id),
            cancel_url=s.checkout_cancel_url.format(order_id=order.id),
        )
        return Checkout(payment_ref=session.id, checkout_url=session.url)
    raise HTTPException(500, f"Unknown PAYMENT_PROVIDER '{s.payment_provider}'")


def resume_checkout(order: Order, description: str, customer_email: str) -> Checkout:
    """Reuse the order's open Stripe page if there is one, so two pages can't both be paid."""
    s = get_settings()
    if s.payment_provider == "stripe" and order.payment_ref and order.payment_ref.startswith("cs_"):
        import stripe

        session = stripe.checkout.Session.retrieve(order.payment_ref, api_key=s.stripe_secret_key)
        if session.status == "open":
            return Checkout(payment_ref=session.id, checkout_url=session.url)
        if session.status == "complete":
            raise HTTPException(409, "This payment is already being confirmed")
    return create_checkout(order, description, customer_email)


def parse_stripe_webhook(payload: bytes, signature: str | None) -> str | None:
    """Verify a Stripe webhook and return the paid order id, or None if the event is not a payment."""
    import stripe

    s = get_settings()
    try:
        event = stripe.Webhook.construct_event(payload, signature or "", s.stripe_webhook_secret)
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(400, "Invalid Stripe webhook")

    if event["type"] not in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        return None
    session = event["data"]["object"]
    if session.get("payment_status") != "paid":
        return None
    return session.get("client_reference_id") or (session.get("metadata") or {}).get("order_id")
