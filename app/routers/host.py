import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.auth import require_host
from app.config import settings
from app.database import get_db
from app.models import BookingPaymentEvent, BlockedDate, Booking, Listing, ListingPhoto, User, utc_now_naive
from app.services.availability import expire_stale_booking_requests, release_dates_for_booking
from app.services.cloudinary_service import PhotoStorageError, delete_photo as delete_cloudinary_photo, upload_photo
from app.services.compliance import validate_listing_compliance
from app.services.email_service import send_email
from app.services.location import is_known_fallback, valid_coordinates
from app.services.photo_validation import (
    MAX_PHOTO_BYTES,
    MAX_PHOTOS_PER_LISTING,
    PhotoValidationError,
    validate_photo,
)
from app.templating import render

router = APIRouter(prefix="/host")
logger = logging.getLogger(__name__)

UPLOAD_DIR = settings.upload_dir

COMMON_AMENITIES = [
    "Wi-Fi",
    "Kitchen",
    "Air conditioning",
    "Heating",
    "Washer",
    "Free parking",
    "Workspace",
    "Self check-in",
    "24-hour front desk",
    "Smoke alarm",
]


def _map_context() -> dict:
    return {
        "maps_provider": settings.maps_provider,
        "maps_api_key": settings.maps_api_key,
        "maps_enabled": settings.maps_provider.lower() == "google"
        and bool(settings.maps_api_key)
        and "placeholder" not in settings.maps_api_key.lower(),
    }


def _location_errors(address, latitude, longitude, location_confirmed):
    errors = []
    if not address.strip():
        errors.append("Enter the property address.")
    if not valid_coordinates(latitude, longitude):
        errors.append("Choose the property location on the map before saving.")
    elif is_known_fallback(latitude, longitude, settings.city_config.get("default_map_center", {})):
        errors.append("Adjust the pin away from the default map center to mark the actual property location.")
    if location_confirmed != "1":
        errors.append("Confirm that the address and map pin match the actual property location.")
    return errors


def _cleanup_unreferenced_cloudinary_photos(photos: List[dict]) -> None:
    """Best-effort compensation for assets that never got a database reference."""
    for photo in photos:
        public_id = photo.get("public_id")
        if not public_id:
            continue
        try:
            delete_cloudinary_photo(public_id)
        except PhotoStorageError:
            logger.exception("Could not clean up unreferenced Cloudinary photo %s", public_id)


def _upload_photos(files: List[UploadFile]) -> List[dict]:
    uploaded: List[dict] = []
    selected_files = [f for f in files if f and f.filename]
    if len(selected_files) > MAX_PHOTOS_PER_LISTING:
        raise PhotoValidationError(f"A listing can have at most {MAX_PHOTOS_PER_LISTING} photos.")
    try:
        for f in selected_files:
            contents = f.file.read(MAX_PHOTO_BYTES + 1)
            if len(contents) > MAX_PHOTO_BYTES:
                raise PhotoValidationError("Each photo must be 8 MB or smaller.")
            sanitized_contents = validate_photo(contents, f.filename)
            uploaded.append(upload_photo(sanitized_contents, f.filename))
    except PhotoValidationError:
        _cleanup_unreferenced_cloudinary_photos(uploaded)
        raise
    except PhotoStorageError:
        _cleanup_unreferenced_cloudinary_photos(uploaded)
        raise
    except Exception as exc:
        _cleanup_unreferenced_cloudinary_photos(uploaded)
        raise PhotoStorageError("The photos could not be uploaded. Please try again.") from exc
    return uploaded


def _render_listing_form_error(
    request, db, user, listing, amenities, message: str, status_code: int,
    cancellation_policy_text=None,
):
    db.rollback()
    return render(
        request,
        "host/listing_form.html",
        {
            "listing": listing,
            "common_amenities": COMMON_AMENITIES,
            "selected_amenities": amenities,
            "errors": [message],
            "cancellation_policy_text": (
                cancellation_policy_text if cancellation_policy_text is not None
                else (listing.cancellation_policy_text if listing else "")
            ),
            **_map_context(),
        },
        user=user,
        db=db,
        status_code=status_code,
    )


@router.get("")
def host_dashboard(
    request: Request,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    # Expiry and date release are committed together by the service.
    expire_stale_booking_requests(db)
    listings = (
        db.query(Listing)
        .options(joinedload(Listing.photos), joinedload(Listing.reviews))
        .filter(Listing.host_id == user.id)
        .order_by(Listing.created_at.desc())
        .all()
    )
    listing_ids = [l.id for l in listings]

    bookings: List[Booking] = []
    if listing_ids:
        bookings = (
            db.query(Booking)
            .options(
                joinedload(Booking.listing),
                joinedload(Booking.guest),
                joinedload(Booking.payment_events),
            )
            .filter(Booking.listing_id.in_(listing_ids))
            .order_by(Booking.created_at.desc())
            .all()
        )

    pending_requests = [b for b in bookings if b.status in ("requested", "pending_host")]
    legacy_pending_payment = [
        b for b in bookings
        if b.payment_flow == "legacy_checkout" and b.status == "pending_payment"
    ]
    confirmed_bookings = [b for b in bookings if b.status in ("confirmed", "completed")]
    total_nights_booked = sum(b.nights for b in confirmed_bookings)
    upcoming_confirmed = [b for b in bookings if b.status == "confirmed" and b.check_out >= date.today()]
    history_bookings = [
        b for b in bookings
        if b.status in ("rejected", "cancelled", "expired", "completed")
        or (b.status == "confirmed" and b.check_out < date.today())
    ]

    return render(
        request,
        "host/dashboard.html",
        {
            "listings": listings,
            "bookings": bookings,
            "pending_requests": pending_requests,
            "legacy_pending_payment": legacy_pending_payment,
            "total_nights_booked": total_nights_booked,
            "upcoming_confirmed": upcoming_confirmed,
            "history_bookings": history_bookings,
            "today": date.today(),
        },
        user=user,
        db=db,
    )


@router.get("/listings/new")
def new_listing_page(
    request: Request,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    return render(
        request,
        "host/listing_form.html",
        {
            "listing": None,
            "common_amenities": COMMON_AMENITIES,
            "selected_amenities": [],
            "errors": [],
            **_map_context(),
        },
        user=user,
        db=db,
    )


@router.post("/listings/new")
def create_listing(
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    property_type: str = Form("entire_place"),
    address: str = Form(...),
    neighborhood: str = Form(""),
    city: str = Form(""),
    latitude: Optional[float] = Form(None),
    longitude: Optional[float] = Form(None),
    location_confirmed: Optional[str] = Form(None),
    max_guests: int = Form(2),
    bedrooms: int = Form(1),
    beds: int = Form(1),
    bathrooms: float = Form(1.0),
    price_per_night: float = Form(...),
    cleaning_fee: float = Form(0.0),
    str_permit_number: str = Form(""),
    instant_book: Optional[str] = Form(None),
    cancellation_policy_text: str = Form(""),
    amenities: List[str] = Form([]),
    photos: List[UploadFile] = File([]),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    errors = validate_listing_compliance(str_permit_number, max_guests, bedrooms)
    policy_text = cancellation_policy_text.strip() or None
    if policy_text and len(policy_text) > 5000:
        errors.append("Cancellation policy text must be 5,000 characters or fewer.")
    if price_per_night <= 0:
        errors.append("Nightly price must be greater than 0.")
    errors.extend(_location_errors(address, latitude, longitude, location_confirmed))
    if errors:
        return render(
            request,
            "host/listing_form.html",
            {
                "listing": None,
                "common_amenities": COMMON_AMENITIES,
                "selected_amenities": amenities,
                "errors": errors,
                "cancellation_policy_text": cancellation_policy_text,
                **_map_context(),
            },
            user=user,
            db=db,
            status_code=400,
        )

    require_approval = bool(settings.regulations.get("require_admin_listing_approval", False))
    initial_status = "pending" if require_approval else "active"

    listing = Listing(
        host_id=user.id,
        title=title.strip(),
        description=description.strip(),
        property_type=property_type,
        address=address.strip(),
        neighborhood=neighborhood.strip(),
        city=(city or settings.city_name).strip(),
        latitude=latitude,
        longitude=longitude,
        location_confirmed=True,
        max_guests=max_guests,
        bedrooms=bedrooms,
        beds=beds,
        bathrooms=bathrooms,
        price_per_night_cents=round(price_per_night * 100),
        cleaning_fee_cents=round(max(0.0, cleaning_fee) * 100),
        amenities=json.dumps(amenities),
        str_permit_number=str_permit_number.strip(),
        cancellation_policy_text=policy_text,
        cancellation_policy_version=1 if policy_text else 0,
        cancellation_policy_updated_at=datetime.utcnow() if policy_text else None,
        instant_book=instant_book == "1",
        status=initial_status,
    )
    uploaded = []
    try:
        db.add(listing)
        db.flush()
        uploaded = _upload_photos(photos)
        if uploaded:
            for idx, photo in enumerate(uploaded):
                db.add(ListingPhoto(
                    listing_id=listing.id,
                    url=photo["url"],
                    public_id=photo["public_id"],
                    sort_order=idx,
                ))
        else:
            db.add(ListingPhoto(
                listing_id=listing.id,
                url="/static/images/jabalpur/hero-bhedaghat.jpg",
                sort_order=0,
            ))
        db.commit()
    except PhotoStorageError as exc:
        db.rollback()
        return _render_listing_form_error(request, db, user, None, amenities, str(exc), 503, cancellation_policy_text)
    except PhotoValidationError as exc:
        db.rollback()
        return _render_listing_form_error(request, db, user, None, amenities, str(exc), 400, cancellation_policy_text)
    except Exception:
        db.rollback()
        _cleanup_unreferenced_cloudinary_photos(uploaded)
        logger.exception("Could not save new listing and its photos")
        return _render_listing_form_error(
            request, db, user, None, amenities,
            "The listing could not be saved. Please try again.", 500, cancellation_policy_text,
        )
    return RedirectResponse("/host", status_code=303)


@router.get("/listings/{listing_id}/edit")
def edit_listing_page(
    listing_id: int,
    request: Request,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    listing = (
        db.query(Listing)
        .options(joinedload(Listing.photos))
        .filter(Listing.id == listing_id, Listing.host_id == user.id)
        .first()
    )
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")

    return render(
        request,
        "host/listing_form.html",
        {
            "listing": listing,
            "common_amenities": COMMON_AMENITIES,
            "selected_amenities": listing.amenities_list,
            "errors": [],
            **_map_context(),
        },
        user=user,
        db=db,
    )


@router.post("/listings/{listing_id}/cancel")
def cancel_listing(
    listing_id: int,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    listing = db.query(Listing).filter(Listing.id == listing_id, Listing.host_id == user.id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")

    if listing.status != "cancelled":
        listing.status = "cancelled"
        db.commit()
    return RedirectResponse("/host", status_code=303)


@router.post("/listings/{listing_id}/edit")
def update_listing(
    listing_id: int,
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    property_type: str = Form("entire_place"),
    address: str = Form(...),
    neighborhood: str = Form(""),
    city: str = Form(""),
    latitude: Optional[float] = Form(None),
    longitude: Optional[float] = Form(None),
    location_confirmed: Optional[str] = Form(None),
    max_guests: int = Form(2),
    bedrooms: int = Form(1),
    beds: int = Form(1),
    bathrooms: float = Form(1.0),
    price_per_night: float = Form(...),
    cleaning_fee: float = Form(0.0),
    str_permit_number: str = Form(""),
    instant_book: Optional[str] = Form(None),
    cancellation_policy_text: Optional[str] = Form(None),
    amenities: List[str] = Form([]),
    photos: List[UploadFile] = File([]),
    remove_photo_ids: List[int] = Form([]),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    listing = (
        db.query(Listing)
        .options(joinedload(Listing.photos))
        .filter(Listing.id == listing_id, Listing.host_id == user.id)
        .first()
    )
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")

    errors = validate_listing_compliance(str_permit_number, max_guests, bedrooms)
    submitted_policy_text = cancellation_policy_text.strip() if cancellation_policy_text is not None else None
    if submitted_policy_text and len(submitted_policy_text) > 5000:
        errors.append("Cancellation policy text must be 5,000 characters or fewer.")
    if price_per_night <= 0:
        errors.append("Nightly price must be greater than 0.")
    errors.extend(_location_errors(address, latitude, longitude, location_confirmed))
    if errors:
        return render(
            request,
            "host/listing_form.html",
            {
                "listing": listing,
                "common_amenities": COMMON_AMENITIES,
                "selected_amenities": amenities,
                "errors": errors,
                "cancellation_policy_text": (
                    cancellation_policy_text if cancellation_policy_text is not None
                    else listing.cancellation_policy_text or ""
                ),
                **_map_context(),
            },
            user=user,
            db=db,
            status_code=400,
        )

    uploaded = []
    remove_ids = set(remove_photo_ids)
    removed = [photo for photo in listing.photos if photo.id in remove_ids]
    removed_assets = [(photo.public_id, photo.url) for photo in removed]
    retained_count = len(listing.photos) - len(removed)
    new_photo_count = sum(1 for photo in photos if photo and photo.filename)
    if retained_count + new_photo_count > MAX_PHOTOS_PER_LISTING:
        return _render_listing_form_error(
            request,
            db,
            user,
            listing,
            amenities,
            f"A listing can have at most {MAX_PHOTOS_PER_LISTING} photos. Remove a photo before adding another.",
            400,
            cancellation_policy_text,
        )
    try:
        # Upload first. Existing rows and listing fields remain unchanged if Cloudinary fails.
        uploaded = _upload_photos(photos)

        listing.title = title.strip()
        listing.description = description.strip()
        listing.property_type = property_type
        listing.address = address.strip()
        listing.neighborhood = neighborhood.strip()
        listing.city = (city or settings.city_name).strip()
        listing.latitude = latitude
        listing.longitude = longitude
        listing.location_confirmed = True
        listing.max_guests = max_guests
        listing.bedrooms = bedrooms
        listing.beds = beds
        listing.bathrooms = bathrooms
        listing.price_per_night_cents = round(price_per_night * 100)
        listing.cleaning_fee_cents = round(max(0.0, cleaning_fee) * 100)
        listing.amenities = json.dumps(amenities)
        listing.str_permit_number = str_permit_number.strip()
        if submitted_policy_text is not None:
            normalized_new_policy = submitted_policy_text or None
            normalized_old_policy = (listing.cancellation_policy_text or "").strip() or None
            if normalized_new_policy != normalized_old_policy:
                listing.cancellation_policy_version = (listing.cancellation_policy_version or 0) + 1
                listing.cancellation_policy_text = normalized_new_policy
                listing.cancellation_policy_updated_at = datetime.utcnow()
        listing.instant_book = instant_book == "1"

        remaining = [photo for photo in listing.photos if photo not in removed]
        for order, photo in enumerate(remaining):
            photo.sort_order = order
        for photo in removed:
            db.delete(photo)
        start_order = len(remaining)
        for idx, photo in enumerate(uploaded):
            db.add(ListingPhoto(
                listing_id=listing.id,
                url=photo["url"],
                public_id=photo["public_id"],
                sort_order=start_order + idx,
            ))
        db.commit()
    except PhotoStorageError as exc:
        db.rollback()
        return _render_listing_form_error(request, db, user, listing, amenities, str(exc), 503, cancellation_policy_text)
    except PhotoValidationError as exc:
        db.rollback()
        return _render_listing_form_error(request, db, user, listing, amenities, str(exc), 400, cancellation_policy_text)
    except Exception:
        db.rollback()
        _cleanup_unreferenced_cloudinary_photos(uploaded)
        logger.exception("Could not update listing and its photos")
        return _render_listing_form_error(
            request, db, user, listing, amenities,
            "The listing could not be saved. Please try again.", 500, cancellation_policy_text,
        )

    # Cloudinary deletion is deliberately after the database commit. A failed remote
    # delete leaves an orphaned asset, never a broken database reference.
    for public_id, photo_url in removed_assets:
        if public_id:
            try:
                delete_cloudinary_photo(public_id)
            except PhotoStorageError:
                logger.exception("Could not delete removed Cloudinary photo %s", public_id)
        elif photo_url.startswith("/static/uploads/"):
            local_name = Path(photo_url.split("?", 1)[0]).name
            if local_name:
                try:
                    (UPLOAD_DIR / local_name).unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not delete removed local photo %s", local_name)
    return RedirectResponse("/host", status_code=303)


@router.get("/listings/{listing_id}/calendar")
def listing_calendar_page(
    listing_id: int,
    request: Request,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    listing = db.query(Listing).filter(Listing.id == listing_id, Listing.host_id == user.id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")

    blocked = (
        db.query(BlockedDate)
        .filter(BlockedDate.listing_id == listing.id, BlockedDate.date >= date.today())
        .order_by(BlockedDate.date.asc())
        .all()
    )
    return render(
        request,
        "host/calendar.html",
        {"listing": listing, "blocked_dates": blocked, "today": date.today().isoformat()},
        user=user,
        db=db,
    )


@router.post("/listings/{listing_id}/calendar/block")
def block_dates(
    listing_id: int,
    start_date: str = Form(...),
    end_date: str = Form(...),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    listing = db.query(Listing).filter(Listing.id == listing_id, Listing.host_id == user.id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")
    try:
        sd = date.fromisoformat(start_date)
        ed = date.fromisoformat(end_date)
    except ValueError:
        return RedirectResponse(f"/host/listings/{listing_id}/calendar", status_code=303)

    if ed < sd:
        ed = sd
    cur = sd
    while cur <= ed:
        exists = (
            db.query(BlockedDate.id)
            .filter(BlockedDate.listing_id == listing.id, BlockedDate.date == cur)
            .first()
        )
        if not exists:
            db.add(BlockedDate(listing_id=listing.id, date=cur, reason="host_blocked"))
        cur += timedelta(days=1)
    db.commit()
    return RedirectResponse(f"/host/listings/{listing_id}/calendar", status_code=303)


@router.post("/listings/{listing_id}/calendar/unblock/{block_id}")
def unblock_date(
    listing_id: int,
    block_id: int,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    listing = db.query(Listing).filter(Listing.id == listing_id, Listing.host_id == user.id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Listing not found.")
    block = (
        db.query(BlockedDate)
        .filter(
            BlockedDate.id == block_id,
            BlockedDate.listing_id == listing.id,
            BlockedDate.reason == "host_blocked",
        )
        .first()
    )
    if block:
        db.delete(block)
        db.commit()
    return RedirectResponse(f"/host/listings/{listing_id}/calendar", status_code=303)


@router.post("/bookings/{booking_id}/decision")
def booking_decision(
    booking_id: int,
    action: str = Form(...),  # accept | decline
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    booking = (
        db.query(Booking)
        .options(joinedload(Booking.listing), joinedload(Booking.guest))
        .filter(Booking.id == booking_id)
        .first()
    )
    if not booking or booking.listing.host_id != user.id:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if action not in {"accept", "decline"}:
        raise HTTPException(status_code=400, detail="Invalid booking decision.")

    if booking.payment_flow == "host_direct":
        decision_time = datetime.utcnow()
        if booking.status != "requested" or (booking.request_expires_at and booking.request_expires_at <= decision_time):
            expire_stale_booking_requests(db, decision_time)
            return RedirectResponse("/host", status_code=303)
        values = (
            {"status": "confirmed", "payment_status": "pay_at_property", "request_expires_at": None}
            if action == "accept"
            else {"status": "rejected", "payment_status": "not_applicable", "request_expires_at": None}
        )
        result = db.execute(
            update(Booking)
            .where(
                Booking.id == booking.id,
                Booking.payment_flow == "host_direct",
                Booking.status == "requested",
                (Booking.request_expires_at.is_(None) | (Booking.request_expires_at > decision_time)),
            )
            .values(**values)
        )
        if result.rowcount != 1:
            db.rollback()
            return RedirectResponse("/host", status_code=303)
        if action == "decline":
            release_dates_for_booking(db, booking.id)
        db.commit()
        if action == "accept":
            send_email(
                booking.guest.email,
                f"Booking confirmed: {booking.listing.title}",
                f"{user.full_name} confirmed your stay from {booking.check_in} to {booking.check_out}. "
                "Payment is due directly to the host at the property. StayJabalpur does not collect or verify this payment.",
            )
        else:
            send_email(
                booking.guest.email,
                f"Booking request declined: {booking.listing.title}",
                f"{user.full_name} declined your request for {booking.check_in} to {booking.check_out}. "
                "No payment is due to StayJabalpur.",
            )
    else:
        # Keep the old decision path for historical Stripe bookings only.
        if booking.status != "pending_host":
            return RedirectResponse("/host", status_code=303)
        if action == "accept":
            booking.status = "confirmed"
            db.commit()
            send_email(
                booking.guest.email,
                f"Reservation Confirmed: {booking.listing.title}",
                f"Good news! Your reservation ({booking.check_in} to {booking.check_out}) was accepted by {user.full_name}.",
            )
        else:
            booking.status = "rejected"
            # Do not claim that a Stripe refund was issued here.
            release_dates_for_booking(db, booking.id)
            db.commit()
            send_email(
                booking.guest.email,
                f"Reservation Declined: {booking.listing.title}",
                f"{user.full_name} declined your reservation for {booking.check_in} to {booking.check_out}. "
                "StayJabalpur did not issue a refund; contact support about the historical Stripe payment.",
            )

    return RedirectResponse("/host", status_code=303)


_DIRECT_PAYMENT_METHODS = {"cash", "upi", "bank_transfer", "other"}


def _authorized_direct_booking(db: Session, booking_id: int, host: User) -> Booking:
    booking = (
        db.query(Booking)
        .options(joinedload(Booking.listing), joinedload(Booking.guest))
        .filter(Booking.id == booking_id)
        .first()
    )
    if not booking or booking.listing.host_id != host.id or booking.payment_flow != "host_direct":
        raise HTTPException(status_code=404, detail="Booking not found.")
    return booking


@router.post("/bookings/{booking_id}/payment-received")
def report_direct_payment_received(
    booking_id: int,
    method: str = Form(...),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    booking = _authorized_direct_booking(db, booking_id, user)
    if method not in _DIRECT_PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Choose a supported payment method.")
    if booking.status != "confirmed" or booking.payment_status != "pay_at_property":
        raise HTTPException(status_code=409, detail="This booking is not awaiting a host payment report.")

    result = db.execute(
        update(Booking)
        .where(
            Booking.id == booking.id,
            Booking.payment_flow == "host_direct",
            Booking.status == "confirmed",
            Booking.payment_status == "pay_at_property",
            Booking.total_cents > 0,
        )
        .values(payment_status="reported_received_by_host")
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Payment was already reported or booking changed.")
    db.add(BookingPaymentEvent(
        booking_id=booking.id,
        event_type="host_reported_receipt",
        actor_id=user.id,
        amount_cents=booking.total_cents,
        currency=booking.currency,
        method=method,
        created_at=utc_now_naive(),
    ))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A receipt report already exists for this booking.") from exc
    send_email(
        booking.guest.email,
        f"Host reported payment for {booking.listing.title}",
        f"The host reported receiving {booking.currency} {booking.total_cents / 100:.2f} directly for booking #{booking.id}. "
        "This payment was made to the host and was not processed or independently verified by StayJabalpur.",
    )
    return RedirectResponse("/host", status_code=303)


@router.post("/bookings/{booking_id}/payment-refunded")
def report_direct_refund(
    booking_id: int,
    method: str = Form(...),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    booking = _authorized_direct_booking(db, booking_id, user)
    if method not in _DIRECT_PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Choose a supported payment method.")
    receipt = (
        db.query(BookingPaymentEvent)
        .filter(
            BookingPaymentEvent.booking_id == booking.id,
            BookingPaymentEvent.event_type == "host_reported_receipt",
        )
        .first()
    )
    if (
        booking.status != "cancelled"
        or booking.payment_status != "reported_received_by_host"
        or not receipt
    ):
        raise HTTPException(status_code=409, detail="A host-reported refund requires a cancelled booking with a reported receipt.")

    result = db.execute(
        update(Booking)
        .where(
            Booking.id == booking.id,
            Booking.payment_flow == "host_direct",
            Booking.status == "cancelled",
            Booking.payment_status == "reported_received_by_host",
        )
        .values(payment_status="reported_refunded_by_host")
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Refund was already reported or booking changed.")
    db.add(BookingPaymentEvent(
        booking_id=booking.id,
        event_type="host_reported_refund",
        actor_id=user.id,
        amount_cents=receipt.amount_cents,
        currency=receipt.currency,
        method=method,
        created_at=utc_now_naive(),
    ))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A refund report already exists for this booking.") from exc
    send_email(
        booking.guest.email,
        f"Host reported a refund for {booking.listing.title}",
        f"The host reported refunding {booking.currency} {receipt.amount_cents / 100:.2f} directly for booking #{booking.id}. "
        "StayJabalpur did not process or independently verify this refund.",
    )
    return RedirectResponse("/host", status_code=303)


@router.post("/bookings/{booking_id}/cancel")
def host_cancel_booking(
    booking_id: int,
    reason: Optional[str] = Form(None),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    booking = _authorized_direct_booking(db, booking_id, user)
    if reason and reason not in {"host_unavailable", "other"}:
        raise HTTPException(status_code=400, detail="Choose a supported cancellation reason.")
    if booking.status not in {"requested", "confirmed"}:
        raise HTTPException(status_code=409, detail="This booking can no longer be cancelled.")
    now = datetime.utcnow()
    result = db.execute(
        update(Booking)
        .where(
            Booking.id == booking.id,
            Booking.payment_flow == "host_direct",
            Booking.status.in_(["requested", "confirmed"]),
            Booking.payment_status == booking.payment_status,
        )
        .values(
            status="cancelled",
            cancelled_at=now,
            cancelled_by="host",
            cancellation_reason=reason,
            payment_status=("not_applicable" if booking.payment_status in {"not_due", "pay_at_property"} else booking.payment_status),
        )
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Booking changed; refresh and try again.")
    release_dates_for_booking(db, booking.id)
    db.commit()
    send_email(
        booking.guest.email,
        f"Booking cancelled by host: {booking.listing.title}",
        f"The host cancelled booking #{booking.id}. Any money you paid directly to the host must be handled by the host under the displayed cancellation policy. "
        "StayJabalpur did not collect or refund payment.",
    )
    return RedirectResponse("/host", status_code=303)


@router.post("/bookings/{booking_id}/complete")
def complete_direct_booking(
    booking_id: int,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    booking = _authorized_direct_booking(db, booking_id, user)
    if booking.status != "confirmed" or booking.check_out > date.today():
        raise HTTPException(status_code=409, detail="Only a confirmed stay that has ended can be completed.")
    result = db.execute(
        update(Booking)
        .where(
            Booking.id == booking.id,
            Booking.payment_flow == "host_direct",
            Booking.status == "confirmed",
        )
        .values(status="completed", completed_at=datetime.utcnow())
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Booking changed; refresh and try again.")
    db.commit()
    return RedirectResponse("/host", status_code=303)
