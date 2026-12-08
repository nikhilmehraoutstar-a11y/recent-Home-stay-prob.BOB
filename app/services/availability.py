from datetime import date, datetime, timedelta
from typing import List, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import BlockedDate, Booking


class AvailabilityError(ValueError):
    """Raised when requested dates conflict with existing bookings or host blocks."""


def iter_nights(check_in: date, check_out: date) -> List[date]:
    if check_out <= check_in:
        raise AvailabilityError("Check-out date must be after check-in date.")
    nights: List[date] = []
    cur = check_in
    while cur < check_out:
        nights.append(cur)
        cur += timedelta(days=1)
    return nights


def is_listing_available(db: Session, listing_id: int, check_in: date, check_out: date) -> bool:
    expire_stale_booking_requests(db)
    nights = iter_nights(check_in, check_out)

    blocked = (
        db.query(BlockedDate.id)
        .filter(
            BlockedDate.listing_id == listing_id,
            BlockedDate.date.in_(nights),
        )
        .first()
    )
    if blocked:
        return False

    overlapping = (
        db.query(Booking.id)
        .filter(
            Booking.listing_id == listing_id,
            Booking.status.in_(["requested", "confirmed", "pending_payment", "pending_host"]),
            Booking.check_in < check_out,
            Booking.check_out > check_in,
        )
        .first()
    )
    return overlapping is None


def expire_stale_booking_requests(db: Session, now: Optional[datetime] = None) -> int:
    """Expire timed-out direct requests and release their holds in this transaction.

    This is deliberately opportunistic: availability checks trigger cleanup, so
    no external scheduler or additional service is required.
    """
    now = now or datetime.utcnow()
    stale = (
        db.query(Booking)
        .filter(
            Booking.payment_flow == "host_direct",
            Booking.status == "requested",
            Booking.request_expires_at.is_not(None),
            Booking.request_expires_at <= now,
        )
        .with_for_update()
        .all()
    )
    expired_count = 0
    for booking in stale:
        # Recheck the transition while holding the row lock; preserve any payment
        # history if this logic is later extended to requests with a report.
        result = db.query(Booking).filter(
            Booking.id == booking.id,
            Booking.payment_flow == "host_direct",
            Booking.status == "requested",
            Booking.request_expires_at <= now,
        ).update(
            {
                Booking.status: "expired",
                Booking.expired_at: now,
                Booking.cancelled_by: "system",
                Booking.cancellation_reason: "request_expired",
                Booking.payment_status: (
                    "not_applicable" if booking.payment_status == "not_due" else booking.payment_status
                ),
            },
            synchronize_session=False,
        )
        if result:
            release_dates_for_booking(db, booking.id)
            expired_count += 1
    if expired_count:
        db.commit()
    return expired_count


def reserve_dates_for_booking(db: Session, booking: Booking) -> None:
    """Atomically insert BlockedDate rows for every night of the booking.

    Relies on the database UNIQUE(listing_id, date) constraint so concurrent
    booking attempts cannot double-book the same night.
    """
    nights = iter_nights(booking.check_in, booking.check_out)
    for night in nights:
        db.add(
            BlockedDate(
                listing_id=booking.listing_id,
                date=night,
                reason="booked",
                booking_id=booking.id,
            )
        )
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise AvailabilityError("One or more selected dates are no longer available.") from exc


def release_dates_for_booking(db: Session, booking_id: int) -> None:
    db.query(BlockedDate).filter(BlockedDate.booking_id == booking_id).delete()
    db.flush()
