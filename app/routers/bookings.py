from datetime import date, datetime, timedelta
from typing import Optional
from urllib.parse import quote_plus

import stripe
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import update
from sqlalchemy.orm import Session, joinedload

from app.auth import require_user
from app.config import settings
from app.database import get_db
from app.models import Booking, Listing, User
from app.services.availability import (
    AvailabilityError,
    expire_stale_booking_requests,
    is_listing_available,
    release_dates_for_booking,
    reserve_dates_for_booking,
)
from app.services.compliance import validate_booking_compliance
from app.services.email_service import send_email
from app.services.payments import create_checkout_session, verify_stripe_session
from app.services.pricing import calculate_booking_price, format_money
from app.templating import render

router = APIRouter()


@router.post("/listings/{listing_id}/book")
def create_booking(
    listing_id: int,
    check_in: str = Form(...),
    check_out: str = Form(...),
    num_guests: int = Form(...),
    guest_note: str = Form(""),
    accept_cancellation_policy: Optional[str] = Form(None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    listing = db.query(Listing).filter(Listing.id == listing_id, Listing.status == "active").first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")
    if not settings.city_bookings_enabled(listing.city):
        message = (
            f"Booking requests for {listing.city} are not enabled yet. "
            "Local tax, fee, and short-term rental requirements must be configured first."
        )
        return RedirectResponse(
            f"/listings/{listing_id}?city={quote_plus(listing.city)}&error={quote_plus(message)}",
            status_code=303,
        )
    if listing.host_id == user.id:
        return RedirectResponse(
            f"/listings/{listing_id}?error={quote_plus('You cannot book your own listing.')}",
            status_code=303,
        )

    try:
        ci = date.fromisoformat(check_in)
        co = date.fromisoformat(check_out)
    except ValueError:
        return RedirectResponse(
            f"/listings/{listing_id}?error={quote_plus('Please enter valid check-in and check-out dates.')}",
            status_code=303,
        )

    if ci < date.today():
        return RedirectResponse(
            f"/listings/{listing_id}?error={quote_plus('Check-in date cannot be in the past.')}",
            status_code=303,
        )
    if co <= ci:
        return RedirectResponse(
            f"/listings/{listing_id}?error={quote_plus('Check-out must be after check-in.')}",
            status_code=303,
        )

    policy_snapshot = (listing.cancellation_policy_text or "").strip() or None
    if policy_snapshot and accept_cancellation_policy != "1":
        return RedirectResponse(
            f"/listings/{listing_id}?check_in={check_in}&check_out={check_out}&error="
            f"{quote_plus('Please acknowledge the cancellation policy before sending your request.')}",
            status_code=303,
        )

    expire_stale_booking_requests(db)
    compliance_errors = validate_booking_compliance(db, listing, ci, co, num_guests)
    if compliance_errors:
        return RedirectResponse(
            f"/listings/{listing_id}?check_in={check_in}&check_out={check_out}&error={quote_plus(compliance_errors[0])}",
            status_code=303,
        )

    if not is_listing_available(db, listing.id, ci, co):
        return RedirectResponse(
            f"/listings/{listing_id}?check_in={check_in}&check_out={check_out}&error={quote_plus('Selected dates are no longer available.')}",
            status_code=303,
        )

    nights = (co - ci).days
    breakdown = calculate_booking_price(
        listing.price_per_night_cents,
        listing.cleaning_fee_cents,
        nights,
        payment_flow="host_direct",
    )
    now = datetime.utcnow()

    booking = Booking(
        listing_id=listing.id,
        guest_id=user.id,
        check_in=ci,
        check_out=co,
        num_guests=num_guests,
        nights=nights,
        nightly_rate_cents=breakdown.nightly_rate_cents,
        subtotal_cents=breakdown.subtotal_cents,
        cleaning_fee_cents=breakdown.cleaning_fee_cents,
        service_fee_cents=breakdown.service_fee_cents,
        tax_cents=breakdown.tax_cents,
        total_cents=breakdown.total_cents,
        host_payout_cents=breakdown.host_payout_cents,
        currency=breakdown.currency,
        payment_flow="host_direct",
        status="requested",
        payment_status="not_due",
        request_expires_at=now + timedelta(hours=24),
        cancellation_policy_snapshot=policy_snapshot,
        cancellation_policy_version_snapshot=(listing.cancellation_policy_version if policy_snapshot else None),
        cancellation_policy_accepted_at=(now if policy_snapshot else None),
        guest_note=guest_note.strip(),
    )
    db.add(booking)
    db.flush()

    try:
        reserve_dates_for_booking(db, booking)
    except AvailabilityError as exc:
        return RedirectResponse(
            f"/listings/{listing_id}?error={quote_plus(str(exc))}",
            status_code=303,
        )

    db.commit()
    send_email(
        listing.host.email,
        f"New booking request for {listing.title}",
        f"{user.full_name} requested {booking.check_in} to {booking.check_out} "
        f"({booking.nights} night(s), {booking.num_guests} guest(s)). Please review it in your host dashboard.",
    )
    send_email(
        user.email,
        f"Booking request received for {listing.title}",
        f"Your request for {booking.check_in} to {booking.check_out} was sent to the host. "
        "No payment has been collected by Stay.",
    )
    return RedirectResponse(f"/bookings?requested={booking.id}", status_code=303)


@router.get("/bookings/{booking_id}/checkout")
def checkout_page(
    booking_id: int,
    request: Request,
    cancelled: Optional[str] = None,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    booking = (
        db.query(Booking)
        .options(joinedload(Booking.listing).joinedload(Listing.photos))
        .filter(Booking.id == booking_id, Booking.guest_id == user.id)
        .first()
    )
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.payment_flow != "legacy_checkout":
        raise HTTPException(status_code=404, detail="Checkout is not used for direct host bookings.")
    return render(
        request,
        "bookings/checkout.html",
        {
            "booking": booking,
            "cancelled": bool(cancelled),
            "stripe_configured": settings.stripe_is_configured,
        },
        user=user,
        db=db,
    )


def _finalize_paid_booking(db: Session, booking: Booking, payment_status: str, intent_id: str = "") -> None:
    if booking.payment_flow != "legacy_checkout" or booking.status != "pending_payment":
        raise ValueError("Stripe cannot finalize a direct host booking.")
    booking.payment_status = payment_status
    if intent_id:
        booking.stripe_payment_intent_id = intent_id
    booking.status = "confirmed" if booking.listing.instant_book else "pending_host"
    db.commit()

    send_email(
        booking.guest.email,
        f"Booking #{booking.id} {'Confirmed' if booking.status == 'confirmed' else 'Requested'} - {booking.listing.title}",
        (
            f"Hi {booking.guest.full_name},\n\n"
            f"Your stay at {booking.listing.title} ({booking.check_in} to {booking.check_out}) "
            f"for {format_money(booking.total_cents)} is {booking.status.replace('_', ' ')}.\n"
        ),
    )


@router.post("/bookings/{booking_id}/mock-pay")
def mock_pay_booking(
    booking_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if settings.stripe_is_configured:
        raise HTTPException(status_code=400, detail="Mock payment disabled when Stripe is configured.")
    booking = (
        db.query(Booking)
        .options(joinedload(Booking.listing), joinedload(Booking.guest))
        .filter(Booking.id == booking_id, Booking.guest_id == user.id)
        .first()
    )
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.payment_flow != "legacy_checkout" or booking.status != "pending_payment":
        return RedirectResponse("/bookings", status_code=303)

    _finalize_paid_booking(db, booking, payment_status="mock_paid", intent_id=f"mock_pi_{booking.id}")
    return RedirectResponse(f"/bookings?confirmed={booking.id}", status_code=303)


@router.post("/bookings/{booking_id}/retry-stripe")
def retry_stripe_checkout(
    booking_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    booking = (
        db.query(Booking)
        .options(joinedload(Booking.listing))
        .filter(Booking.id == booking_id, Booking.guest_id == user.id)
        .first()
    )
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.payment_flow != "legacy_checkout" or booking.status != "pending_payment":
        return RedirectResponse("/bookings", status_code=303)
    checkout = create_checkout_session(booking, booking.listing.title)
    booking.stripe_session_id = checkout.session_id
    db.commit()
    return RedirectResponse(checkout.checkout_url, status_code=303)


@router.get("/bookings/{booking_id}/stripe-success")
def stripe_success(
    booking_id: int,
    session_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    booking = (
        db.query(Booking)
        .options(joinedload(Booking.listing), joinedload(Booking.guest))
        .filter(Booking.id == booking_id, Booking.guest_id == user.id)
        .first()
    )
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.payment_flow != "legacy_checkout":
        raise HTTPException(status_code=404, detail="Stripe checkout is not used for direct host bookings.")
    if booking.stripe_session_id != session_id:
        raise HTTPException(status_code=400, detail="Checkout session does not match this booking.")
    intent_id = verify_stripe_session(session_id)
    if not intent_id:
        return RedirectResponse(f"/bookings/{booking_id}/checkout?cancelled=1", status_code=303)

    if booking.status == "pending_payment":
        _finalize_paid_booking(db, booking, payment_status="paid", intent_id=intent_id)
    return RedirectResponse(f"/bookings?confirmed={booking.id}", status_code=303)


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    if not settings.stripe_is_configured:
        return JSONResponse({"status": "ignored"})
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, settings.stripe_webhook_secret)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if event["type"] == "checkout.session.completed":
        session_obj = event["data"]["object"]
        booking_id = int(session_obj.get("metadata", {}).get("booking_id", 0))
        if booking_id:
            booking = (
                db.query(Booking)
                .options(joinedload(Booking.listing), joinedload(Booking.guest))
                .filter(Booking.id == booking_id)
                .first()
            )
            if (
                booking
                and booking.payment_flow == "legacy_checkout"
                and booking.status == "pending_payment"
                and booking.stripe_session_id == session_obj.get("id")
                and str(session_obj.get("metadata", {}).get("booking_id", "")) == str(booking.id)
                and session_obj.get("payment_status") == "paid"
            ):
                _finalize_paid_booking(
                    db,
                    booking,
                    payment_status="paid",
                    intent_id=str(session_obj.get("payment_intent", "")),
                )
    return JSONResponse({"status": "ok"})


@router.get("/bookings")
def my_bookings(
    request: Request,
    confirmed: Optional[int] = None,
    requested: Optional[int] = None,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    bookings = (
        db.query(Booking)
        .options(
            joinedload(Booking.listing).joinedload(Listing.photos),
            joinedload(Booking.listing).joinedload(Listing.host),
            joinedload(Booking.review),
            joinedload(Booking.payment_events),
        )
        .filter(Booking.guest_id == user.id)
        .order_by(Booking.created_at.desc())
        .all()
    )
    return render(
        request,
        "bookings/list.html",
        {
            "bookings": bookings,
            "confirmed_id": confirmed,
            "requested_id": requested,
            "today": date.today(),
        },
        user=user,
        db=db,
    )


@router.post("/bookings/{booking_id}/cancel")
def cancel_booking(
    booking_id: int,
    reason: Optional[str] = Form(None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    booking = (
        db.query(Booking)
        .filter(Booking.id == booking_id, Booking.guest_id == user.id)
        .with_for_update()
        .first()
    )
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    allowed_reasons = {"changed_plans", "travel_disruption", "other"}
    if reason and reason not in allowed_reasons:
        raise HTTPException(status_code=400, detail="Choose a supported cancellation reason.")
    now = datetime.utcnow()
    cancellable_statuses = (
        ("requested", "confirmed")
        if booking.payment_flow == "host_direct"
        else ("pending_payment", "pending_host", "confirmed")
    )
    if booking.status in cancellable_statuses:
        next_payment_status = booking.payment_status
        if booking.payment_flow == "host_direct" and booking.payment_status in ("not_due", "pay_at_property"):
            next_payment_status = "not_applicable"
        result = db.execute(
            update(Booking)
            .where(
                Booking.id == booking.id,
                Booking.payment_flow == booking.payment_flow,
                Booking.status.in_(cancellable_statuses),
                Booking.payment_status == booking.payment_status,
            )
            .values(
                status="cancelled",
                cancelled_at=now,
                cancelled_by="guest",
                cancellation_reason=reason,
                payment_status=next_payment_status,
            )
        )
        if result.rowcount != 1:
            db.rollback()
            return RedirectResponse("/bookings", status_code=303)
        # A legacy Stripe/mock receipt remains recorded as it was. This endpoint
        # cannot claim a refund without a provider-confirmed refund operation.
        release_dates_for_booking(db, booking.id)
        db.commit()
        notification = (
            "Any money paid directly to you must be handled by you under the cancellation policy."
            if booking.payment_flow == "host_direct"
            else "Stay did not issue a refund through this cancellation action; the historical payment record was preserved."
        )
        send_email(
            booking.listing.host.email,
            f"Booking cancelled for {booking.listing.title}",
            f"Booking #{booking.id} for {booking.check_in} to {booking.check_out} was cancelled by the guest. {notification}",
        )
    return RedirectResponse("/bookings", status_code=303)
