from datetime import date
import re
from urllib.parse import quote
from typing import Optional
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user_optional
from app.config import settings
from app.database import get_db
from app.models import Booking, BlockedDate, Listing, Review, User
from app.services.availability import is_listing_available
from app.services.location import approximate_coordinates, is_known_fallback, valid_coordinates
from app.services.pricing import calculate_booking_price, format_money
from app.templating import get_active_cities, render

router = APIRouter()


def _public_text(value: str, exact_address: str, latitude=None, longitude=None, city: str = "") -> str:
    """Remove saved address fragments and exact coordinate strings from public text."""
    public_value = value or ""
    if exact_address:
        address_parts = [exact_address.strip()]
        # Street, building and neighbourhood fragments are private, but the
        # city itself is public marketplace context and must remain visible.
        address_parts.extend(
            part.strip()
            for part in exact_address.split(",")
            if part.strip() and part.strip().casefold() != (city or "").strip().casefold()
        )
        for part in sorted(set(address_parts), key=len, reverse=True):
            if len(part) >= 4:
                public_value = re.sub(re.escape(part), "neighbourhood location", public_value, flags=re.IGNORECASE)
    for coordinate in (latitude, longitude):
        if coordinate is None:
            continue
        for formatted in {str(coordinate), f"{coordinate:.6f}", f"{coordinate:.5f}"}:
            if formatted.strip("0."):
                public_value = re.sub(
                    rf"(?<![\d.]){re.escape(formatted)}(?![\d.])",
                    "approximate location",
                    public_value,
                )
    return public_value


def _public_map_listing(listing: Listing, selected_city: str = "") -> Optional[dict]:
    """Build a map payload that contains no exact coordinate or street address."""
    if not listing.location_confirmed or not valid_coordinates(listing.latitude, listing.longitude):
        return None
    if listing.city.strip().casefold() == settings.city_name.casefold() and is_known_fallback(
        listing.latitude,
        listing.longitude,
        settings.city_config.get("default_map_center", {}),
    ):
        return None
    latitude, longitude = approximate_coordinates(listing.latitude, listing.longitude)
    return {
        "id": listing.id,
        "title": _public_text(listing.title, listing.address, listing.latitude, listing.longitude, city=listing.city),
        "area": _public_text(listing.neighborhood or listing.city, listing.address, listing.latitude, listing.longitude, city=listing.city),
        "latitude": latitude,
        "longitude": longitude,
        "photo": listing.primary_photo_url,
        "price": format_money(listing.price_per_night_cents),
        "href": f"/listings/{listing.id}?city={quote(selected_city)}",
    }


def _parse_date(val: Optional[str]) -> Optional[date]:
    if not val:
        return None
    try:
        return date.fromisoformat(val)
    except ValueError:
        return None


@router.get("/")
def home(
    request: Request,
    q: str = Query("", alias="q"),
    city: Optional[str] = Query(None, max_length=120),
    check_in: Optional[str] = Query(None),
    check_out: Optional[str] = Query(None),
    guests: int = Query(1, ge=1, le=20),
    property_type: str = Query(""),
    max_price: Optional[int] = Query(None),
    user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    available_cities = get_active_cities(db)
    if "city" in request.query_params:
        requested_city = (city or "").strip()
    elif request.cookies.get("stay_city") is not None:
        requested_city = request.cookies.get("stay_city", "").strip()
    else:
        requested_city = settings.city_name
    selected_city = next(
        (name for name in available_cities if name.casefold() == requested_city.casefold()),
        "",
    )

    query = (
        db.query(Listing)
        .options(joinedload(Listing.photos), joinedload(Listing.reviews))
        .filter(Listing.status == "active", Listing.max_guests >= guests)
    )

    if selected_city:
        query = query.filter(func.lower(Listing.city) == selected_city.casefold())

    if q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Listing.title.ilike(term),
                Listing.neighborhood.ilike(term),
                Listing.city.ilike(term),
                Listing.address.ilike(term),
            )
        )

    if property_type:
        query = query.filter(Listing.property_type == property_type)

    if max_price is not None and max_price > 0:
        query = query.filter(Listing.price_per_night_cents <= max_price * 100)

    listings = query.order_by(Listing.created_at.desc()).all()

    ci = _parse_date(check_in)
    co = _parse_date(check_out)
    date_error = None
    if ci and co:
        if co <= ci:
            date_error = "Check-out must be after check-in."
        else:
            listings = [l for l in listings if is_listing_available(db, l.id, ci, co)]

    return render(
        request,
        "index.html",
        {
            "listings": listings,
            "q": q,
            "check_in": check_in or "",
            "check_out": check_out or "",
            "guests": guests,
            "property_type": property_type,
            "max_price": max_price or "",
            "selected_city": selected_city,
            "available_cities": available_cities,
            "date_error": date_error,
            "public_map_listings": [item for listing in listings if (item := _public_map_listing(listing, selected_city))],
            "public_listing_fields": {
                listing.id: {
                    "title": _public_text(listing.title, listing.address, listing.latitude, listing.longitude, city=listing.city),
                    "description": _public_text(listing.description, listing.address, listing.latitude, listing.longitude, city=listing.city),
                    "area": _public_text(listing.neighborhood or listing.city, listing.address, listing.latitude, listing.longitude, city=listing.city),
                }
                for listing in listings
            },
        },
        user=user,
        db=db,
    )


@router.get("/listings/{listing_id}")
def listing_detail(
    listing_id: int,
    request: Request,
    check_in: Optional[str] = Query(None),
    check_out: Optional[str] = Query(None),
    guests: int = Query(1, ge=1),
    error: Optional[str] = Query(None),
    user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    listing = (
        db.query(Listing)
        .options(
            joinedload(Listing.photos),
            joinedload(Listing.host),
            joinedload(Listing.reviews).joinedload(Review.author),
        )
        .filter(Listing.id == listing_id)
        .first()
    )
    has_confirmed_booking = False
    if listing and user and user.id != listing.host_id:
        has_confirmed_booking = (
            db.query(Booking.id)
            .filter(
                Booking.listing_id == listing.id,
                Booking.guest_id == user.id,
                Booking.status.in_(("confirmed", "completed")),
            )
            .first()
            is not None
        )
    is_host_or_admin = bool(listing and user and (user.id == listing.host_id or user.role == "admin"))
    if not listing or (listing.status != "active" and not (is_host_or_admin or has_confirmed_booking)):
        raise HTTPException(status_code=404, detail="Listing not found.")
    location_is_confirmed = bool(
        listing.location_confirmed
        and valid_coordinates(listing.latitude, listing.longitude)
        and (
            listing.city.strip().casefold() != settings.city_name.casefold()
            or not is_known_fallback(
                listing.latitude,
                listing.longitude,
                settings.city_config.get("default_map_center", {}),
            )
        )
    )
    exact_location_allowed = bool(
        location_is_confirmed
        and user
        and (user.id == listing.host_id or has_confirmed_booking)
    )
    public_listing_city = (
        listing.city
        if exact_location_allowed
        else _public_text(listing.city, listing.address, listing.latitude, listing.longitude, city=listing.city)
    )
    public_review_comments = {
        review.id: (
            review.comment
            if exact_location_allowed
            else _public_text(review.comment, listing.address, listing.latitude, listing.longitude, city=listing.city)
        )
        for review in listing.reviews
    }
    if location_is_confirmed and exact_location_allowed:
        map_latitude, map_longitude = listing.latitude, listing.longitude
    elif location_is_confirmed:
        map_latitude, map_longitude = approximate_coordinates(listing.latitude, listing.longitude)
    else:
        default_center = settings.city_config.get("default_map_center", {})
        map_latitude = float(default_center.get("lat", 23.1815))
        map_longitude = float(default_center.get("lng", 79.9864))

    booking_city_enabled = settings.city_bookings_enabled(listing.city)
    ci = _parse_date(check_in)
    co = _parse_date(check_out)
    quote = None
    available = True
    if booking_city_enabled and ci and co and co > ci:
        available = is_listing_available(db, listing.id, ci, co)
        quote = calculate_booking_price(
            listing.price_per_night_cents,
            listing.cleaning_fee_cents,
            (co - ci).days,
            payment_flow="host_direct",
        )

    upcoming_blocked = (
        db.query(BlockedDate.date)
        .filter(BlockedDate.listing_id == listing.id, BlockedDate.date >= date.today())
        .order_by(BlockedDate.date.asc())
        .limit(60)
        .all()
    )
    blocked_dates_iso = [row[0].isoformat() for row in upcoming_blocked]

    return render(
        request,
        "listing_detail.html",
        {
            "listing": listing,
            "booking_city_enabled": booking_city_enabled,
            "check_in": check_in or "",
            "check_out": check_out or "",
            "guests": min(guests, listing.max_guests),
            "quote": quote,
            "available": available,
            "blocked_dates_iso": blocked_dates_iso,
            "error": error,
            "maps_provider": settings.maps_provider,
            "maps_api_key": settings.maps_api_key,
            "location_is_confirmed": location_is_confirmed,
            "exact_location_allowed": exact_location_allowed,
            "location_address": listing.address if exact_location_allowed else "",
            "public_listing_area": (
                listing.neighborhood or listing.city
                if exact_location_allowed
                    else _public_text(listing.neighborhood or listing.city, listing.address, listing.latitude, listing.longitude, city=listing.city)
            ),
            "public_listing_title": listing.title if exact_location_allowed else _public_text(listing.title, listing.address, listing.latitude, listing.longitude, city=listing.city),
            "public_listing_description": listing.description if exact_location_allowed else _public_text(listing.description, listing.address, listing.latitude, listing.longitude, city=listing.city),
            "public_listing_city": public_listing_city,
            "public_review_comments": public_review_comments,
            "map_latitude": map_latitude,
            "map_longitude": map_longitude,
            "map_marker_enabled": location_is_confirmed,
            "directions_url": (
                f"https://www.google.com/maps/dir/?api=1&destination={map_latitude}%2C{map_longitude}"
                if location_is_confirmed
                else ""
            ),
            "osm_directions_url": (
                f"https://www.openstreetmap.org/?mlat={map_latitude}&mlon={map_longitude}"
                if location_is_confirmed
                else ""
            ),
        },
        user=user,
        db=db,
    )


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt():
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /host",
        "Disallow: /account",
        "Disallow: /bookings",
        "Disallow: /messages",
        f"Sitemap: {settings.base_url}/sitemap.xml",
    ]
    return "\n".join(lines) + "\n"


@router.get("/sitemap.xml")
def sitemap_xml(db: Session = Depends(get_db)):
    listings = db.query(Listing.id, Listing.updated_at).filter(Listing.status == "active").all()
    urls = [f"<url><loc>{escape(settings.base_url)}/</loc><changefreq>daily</changefreq><priority>1.0</priority></url>"]
    for lid, updated_at in listings:
        lastmod = updated_at.strftime("%Y-%m-%d") if updated_at else date.today().isoformat()
        urls.append(
            f"<url><loc>{escape(settings.base_url)}/listings/{lid}</loc>"
            f"<lastmod>{lastmod}</lastmod><changefreq>weekly</changefreq><priority>0.8</priority></url>"
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>"
    )
    return Response(content=xml, media_type="application/xml")
