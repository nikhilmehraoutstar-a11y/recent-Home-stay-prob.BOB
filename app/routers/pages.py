from datetime import date
from typing import Optional
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user_optional
from app.config import settings
from app.database import get_db
from app.models import BlockedDate, Listing, Review, User
from app.services.availability import is_listing_available
from app.services.pricing import calculate_booking_price
from app.templating import render

router = APIRouter()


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
    check_in: Optional[str] = Query(None),
    check_out: Optional[str] = Query(None),
    guests: int = Query(1, ge=1, le=20),
    property_type: str = Query(""),
    max_price: Optional[int] = Query(None),
    user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    query = (
        db.query(Listing)
        .options(joinedload(Listing.photos), joinedload(Listing.reviews))
        .filter(Listing.status == "active", Listing.max_guests >= guests)
    )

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
            "date_error": date_error,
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
    if not listing or (listing.status != "active" and (not user or (user.id != listing.host_id and user.role != "admin"))):
        raise HTTPException(status_code=404, detail="Listing not found.")

    ci = _parse_date(check_in)
    co = _parse_date(check_out)
    quote = None
    available = True
    if ci and co and co > ci:
        available = is_listing_available(db, listing.id, ci, co)
        quote = calculate_booking_price(
            listing.price_per_night_cents,
            listing.cleaning_fee_cents,
            (co - ci).days,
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
            "check_in": check_in or "",
            "check_out": check_out or "",
            "guests": min(guests, listing.max_guests),
            "quote": quote,
            "available": available,
            "blocked_dates_iso": blocked_dates_iso,
            "error": error,
            "maps_provider": settings.maps_provider,
            "maps_api_key": settings.maps_api_key,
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
