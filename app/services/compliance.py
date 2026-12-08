from datetime import date
from typing import List, Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Booking, Listing


def validate_listing_compliance(
    str_permit_number: str,
    max_guests: int,
    bedrooms: int,
) -> List[str]:
    """Return a list of regulatory validation errors based on city_config.json."""
    errors: List[str] = []
    regs = settings.regulations

    if regs.get("require_str_permit") and not (str_permit_number or "").strip():
        label = regs.get("permit_label", "STR Permit #")
        errors.append(f"{label} is required in {settings.city_name} before publishing.")

    max_per_br: Optional[int] = regs.get("max_guests_per_bedroom")
    if max_per_br and bedrooms > 0:
        allowed = max(1, bedrooms) * int(max_per_br)
        if max_guests > allowed:
            errors.append(
                f"Local occupancy rule limits {bedrooms} bedroom(s) to at most {allowed} guests "
                f"({max_per_br} per bedroom)."
            )
    return errors


def validate_booking_compliance(
    db: Session,
    listing: Listing,
    check_in: date,
    check_out: date,
    num_guests: int,
) -> List[str]:
    errors: List[str] = []
    regs = settings.regulations
    nights = (check_out - check_in).days

    min_stay = int(regs.get("min_stay_nights", 1))
    max_stay = int(regs.get("max_stay_nights", 30))
    if nights < min_stay:
        errors.append(f"Minimum stay in {settings.city_name} is {min_stay} night(s).")
    if nights > max_stay:
        errors.append(f"Maximum stay allowed per booking is {max_stay} night(s).")

    if num_guests < 1 or num_guests > listing.max_guests:
        errors.append(f"Guest count must be between 1 and {listing.max_guests}.")

    annual_cap: Optional[int] = regs.get("max_nights_per_year")
    if annual_cap:
        year_start = date(check_in.year, 1, 1)
        year_end = date(check_in.year, 12, 31)
        existing_bookings = (
            db.query(Booking)
            .filter(
                Booking.listing_id == listing.id,
                Booking.status.in_(["confirmed", "completed", "pending_host", "requested", "pending_payment"]),
                Booking.check_in >= year_start,
                Booking.check_in <= year_end,
            )
            .all()
        )
        booked_nights = sum(b.nights for b in existing_bookings)
        if booked_nights + nights > int(annual_cap):
            remaining = max(0, int(annual_cap) - booked_nights)
            errors.append(
                f"This listing has reached the {settings.city_name} annual cap of {annual_cap} "
                f"short-term rental nights ({remaining} nights remaining in {check_in.year})."
            )

    return errors
