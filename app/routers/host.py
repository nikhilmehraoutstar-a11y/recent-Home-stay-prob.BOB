import json
import secrets
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session, joinedload

from app.auth import require_host
from app.config import settings
from app.database import get_db
from app.models import BlockedDate, Booking, Listing, ListingPhoto, User
from app.services.availability import release_dates_for_booking
from app.services.compliance import validate_listing_compliance
from app.services.email_service import send_email
from app.templating import render

router = APIRouter(prefix="/host")

UPLOAD_DIR = settings.upload_dir
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"}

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


def _save_uploads(files: List[UploadFile]) -> List[str]:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved_urls: List[str] = []
    for f in files:
        if not f or not f.filename:
            continue
        ext = Path(f.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            continue
        name = f"listing_{secrets.token_hex(8)}{ext}"
        dest = UPLOAD_DIR / name
        dest.write_bytes(f.file.read())
        saved_urls.append(f"/static/uploads/{name}")
    return saved_urls


@router.get("")
def host_dashboard(
    request: Request,
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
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
            .options(joinedload(Booking.listing), joinedload(Booking.guest))
            .filter(Booking.listing_id.in_(listing_ids))
            .order_by(Booking.created_at.desc())
            .all()
        )

    pending_requests = [b for b in bookings if b.status == "pending_host"]
    confirmed_bookings = [b for b in bookings if b.status in ("confirmed", "completed")]
    total_earnings_cents = sum(b.host_payout_cents for b in confirmed_bookings)
    total_nights_booked = sum(b.nights for b in confirmed_bookings)

    return render(
        request,
        "host/dashboard.html",
        {
            "listings": listings,
            "bookings": bookings,
            "pending_requests": pending_requests,
            "total_earnings_cents": total_earnings_cents,
            "total_nights_booked": total_nights_booked,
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
    latitude: float = Form(0.0),
    longitude: float = Form(0.0),
    max_guests: int = Form(2),
    bedrooms: int = Form(1),
    beds: int = Form(1),
    bathrooms: float = Form(1.0),
    price_per_night: float = Form(...),
    cleaning_fee: float = Form(0.0),
    str_permit_number: str = Form(""),
    instant_book: Optional[str] = Form(None),
    amenities: List[str] = Form([]),
    photos: List[UploadFile] = File([]),
    user: User = Depends(require_host),
    db: Session = Depends(get_db),
):
    errors = validate_listing_compliance(str_permit_number, max_guests, bedrooms)
    if price_per_night <= 0:
        errors.append("Nightly price must be greater than 0.")
    if errors:
        return render(
            request,
            "host/listing_form.html",
            {
                "listing": None,
                "common_amenities": COMMON_AMENITIES,
                "selected_amenities": amenities,
                "errors": errors,
            },
            user=user,
            db=db,
            status_code=400,
        )

    default_center = settings.city_config.get("default_map_center", {})
    lat = latitude if latitude != 0.0 else float(default_center.get("lat", 45.5152))
    lng = longitude if longitude != 0.0 else float(default_center.get("lng", -122.6784))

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
        latitude=lat,
        longitude=lng,
        max_guests=max_guests,
        bedrooms=bedrooms,
        beds=beds,
        bathrooms=bathrooms,
        price_per_night_cents=round(price_per_night * 100),
        cleaning_fee_cents=round(max(0.0, cleaning_fee) * 100),
        amenities=json.dumps(amenities),
        str_permit_number=str_permit_number.strip(),
        instant_book=instant_book == "1",
        status=initial_status,
    )
    db.add(listing)
    db.flush()

    urls = _save_uploads(photos)
    if not urls:
        urls = ["/static/images/jabalpur/hero-bhedaghat.jpg"]
    for idx, url in enumerate(urls):
        db.add(ListingPhoto(listing_id=listing.id, url=url, sort_order=idx))

    db.commit()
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
        },
        user=user,
        db=db,
    )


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
    latitude: float = Form(0.0),
    longitude: float = Form(0.0),
    max_guests: int = Form(2),
    bedrooms: int = Form(1),
    beds: int = Form(1),
    bathrooms: float = Form(1.0),
    price_per_night: float = Form(...),
    cleaning_fee: float = Form(0.0),
    str_permit_number: str = Form(""),
    instant_book: Optional[str] = Form(None),
    amenities: List[str] = Form([]),
    photos: List[UploadFile] = File([]),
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
    if price_per_night <= 0:
        errors.append("Nightly price must be greater than 0.")
    if errors:
        return render(
            request,
            "host/listing_form.html",
            {
                "listing": listing,
                "common_amenities": COMMON_AMENITIES,
                "selected_amenities": amenities,
                "errors": errors,
            },
            user=user,
            db=db,
            status_code=400,
        )

    listing.title = title.strip()
    listing.description = description.strip()
    listing.property_type = property_type
    listing.address = address.strip()
    listing.neighborhood = neighborhood.strip()
    listing.city = (city or settings.city_name).strip()
    if latitude != 0.0:
        listing.latitude = latitude
    if longitude != 0.0:
        listing.longitude = longitude
    listing.max_guests = max_guests
    listing.bedrooms = bedrooms
    listing.beds = beds
    listing.bathrooms = bathrooms
    listing.price_per_night_cents = round(price_per_night * 100)
    listing.cleaning_fee_cents = round(max(0.0, cleaning_fee) * 100)
    listing.amenities = json.dumps(amenities)
    listing.str_permit_number = str_permit_number.strip()
    listing.instant_book = instant_book == "1"

    new_urls = _save_uploads(photos)
    start_order = len(listing.photos)
    for idx, url in enumerate(new_urls):
        db.add(ListingPhoto(listing_id=listing.id, url=url, sort_order=start_order + idx))

    db.commit()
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
    elif action == "decline":
        booking.status = "declined"
        if booking.payment_status in ("paid", "mock_paid"):
            booking.payment_status = "refunded"
        release_dates_for_booking(db, booking.id)
        db.commit()
        send_email(
            booking.guest.email,
            f"Reservation Declined: {booking.listing.title}",
            f"Unfortunately {user.full_name} declined your request for {booking.check_in} to {booking.check_out}. Any payment has been marked for refund.",
        )

    return RedirectResponse("/host", status_code=303)
