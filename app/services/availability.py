from datetime import date, timedelta
from typing import List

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
            Booking.status.in_(["pending_payment", "pending_host", "confirmed"]),
            Booking.check_in < check_out,
            Booking.check_out > check_in,
        )
        .first()
    )
    return overlapping is None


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
