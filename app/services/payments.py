from dataclasses import dataclass
from typing import Optional

import stripe

from app.config import settings
from app.models import Booking


@dataclass
class CheckoutResult:
    mode: str  # "stripe" | "mock"
    checkout_url: str
    session_id: str


def create_checkout_session(booking: Booking, listing_title: str) -> CheckoutResult:
    """Create a Stripe Checkout Session, or a local test-mode checkout URL when placeholder keys are used."""
    if not settings.stripe_is_configured:
        mock_session_id = f"mock_sess_{booking.id}"
        return CheckoutResult(
            mode="mock",
            checkout_url=f"/bookings/{booking.id}/checkout",
            session_id=mock_session_id,
        )

    stripe.api_key = settings.stripe_secret_key
    session = stripe.checkout.Session.create(
        mode="payment",
        payment_method_types=["card"],
        line_items=[
            {
                "price_data": {
                    "currency": booking.currency.lower(),
                    "unit_amount": booking.total_cents,
                    "product_data": {
                        "name": f"Stay at {listing_title}",
                        "description": f"{booking.nights} night(s): {booking.check_in} to {booking.check_out}",
                    },
                },
                "quantity": 1,
            }
        ],
        metadata={"booking_id": str(booking.id)},
        success_url=f"{settings.base_url}/bookings/{booking.id}/stripe-success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{settings.base_url}/bookings/{booking.id}/checkout?cancelled=1",
    )
    return CheckoutResult(
        mode="stripe",
        checkout_url=session.url,
        session_id=session.id,
    )


def verify_stripe_session(session_id: str) -> Optional[str]:
    """Return payment_intent ID if the Stripe session is paid, else None."""
    if not settings.stripe_is_configured:
        return None
    stripe.api_key = settings.stripe_secret_key
    session = stripe.checkout.Session.retrieve(session_id)
    if session.payment_status == "paid":
        return str(session.payment_intent or session.id)
    return None
