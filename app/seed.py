import json
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import settings
from app.models import Booking, Listing, ListingPhoto, Review, User
from app.services.availability import reserve_dates_for_booking
from app.services.pricing import calculate_booking_price

def ensure_sample_svgs() -> None:
    upload_dir = settings.upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)
    samples = [
        ("sample_1.svg", "#0f766e", "#99f6e4", "Sunlit Cedar Loft"),
        ("sample_2.svg", "#1d4ed8", "#bfdbfe", "Boutique Hotel Suite"),
        ("sample_3.svg", "#9a3412", "#fed7aa", "Garden Guesthouse"),
    ]
    for filename, bg1, bg2, label in samples:
        path = upload_dir / filename
        if not path.exists():
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500">'
                f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                f'<stop offset="0%" stop-color="{bg1}"/><stop offset="100%" stop-color="{bg2}"/>'
                f'</linearGradient></defs>'
                f'<rect width="800" height="500" fill="url(#g)"/>'
                f'<rect x="60" y="340" width="680" height="100" rx="16" fill="rgba(255,255,255,0.18)"/>'
                f'<text x="90" y="402" font-family="system-ui, sans-serif" font-size="34" font-weight="700" fill="#ffffff">{label}</text>'
                f'</svg>'
            )
            path.write_text(svg, encoding="utf-8")


def seed_initial_data(db: Session) -> None:
    ensure_sample_svgs()

    if db.query(User).count() > 0:
        return

    admin = User(
        email="admin@staylocal.test",
        full_name="Platform Admin",
        password_hash=hash_password("admin1234"),
        role="admin",
        is_verified=True,
    )
    host = User(
        email="host@staylocal.test",
        full_name="Maya Lin (Host)",
        password_hash=hash_password("host1234"),
        role="host",
        phone="555-0142",
        bio="Local architect & boutique hotelier hosting travelers in the city.",
        is_verified=True,
    )
    guest = User(
        email="guest@staylocal.test",
        full_name="Alex Rivera",
        password_hash=hash_password("guest1234"),
        role="guest",
        phone="555-0199",
        bio="Weekend explorer looking for walkable neighborhoods.",
        is_verified=True,
    )
    db.add_all([admin, host, guest])
    db.flush()

    city = settings.city_name
    center = settings.city_config.get("default_map_center", {})
    base_lat = float(center.get("lat", 45.5152))
    base_lng = float(center.get("lng", -122.6784))

    listings = [
        Listing(
            host_id=host.id,
            title="Sunlit Cedar Loft — Civil Lines",
            description=(
                "Bright, quiet loft apartment in Civil Lines, Jabalpur, close to cafes, railway station, and parks. "
                "Includes fast fiber Wi-Fi, full kitchen, and dedicated desk."
            ),
            property_type="entire_place",
            address="14 South Civil Lines",
            neighborhood="Civil Lines",
            city=city,
            latitude=base_lat + 0.008,
            longitude=base_lng - 0.006,
            max_guests=4,
            bedrooms=2,
            beds=2,
            bathrooms=1.5,
            price_per_night_cents=249900,
            cleaning_fee_cents=30000,
            amenities=json.dumps(["Wi-Fi", "Kitchen", "Air conditioning", "Washer", "Workspace", "Self check-in", "Smoke alarm"]),
            str_permit_number="JBP-REG-1041",
            instant_book=True,
            status="active",
        ),
        Listing(
            host_id=host.id,
            title="The Narmada Boutique Hotel — King Room",
            description=(
                "Private boutique hotel room in Wright Town with custom walnut millwork, rainfall shower, "
                "24-hour front desk support, and complimentary tea/coffee bar."
            ),
            property_type="hotel_room",
            address="82 Wright Town Main Rd",
            neighborhood="Wright Town",
            city=city,
            latitude=base_lat - 0.011,
            longitude=base_lng + 0.024,
            max_guests=2,
            bedrooms=1,
            beds=1,
            bathrooms=1.0,
            price_per_night_cents=329900,
            cleaning_fee_cents=0,
            amenities=json.dumps(["Wi-Fi", "Air conditioning", "Heating", "24-hour front desk", "Workspace", "Smoke alarm"]),
            str_permit_number="JBP-HTL-0088",
            instant_book=True,
            status="active",
        ),
        Listing(
            host_id=host.id,
            title="Quiet Garden Guesthouse — Vijay Nagar",
            description=(
                "Detached garden studio in Vijay Nagar, Jabalpur. "
                "Ideal for solo travelers, families visiting Bhedaghat, or business guests."
            ),
            property_type="guesthouse",
            address="45 Vijay Nagar Sector 2",
            neighborhood="Vijay Nagar",
            city=city,
            latitude=base_lat + 0.022,
            longitude=base_lng + 0.004,
            max_guests=2,
            bedrooms=1,
            beds=1,
            bathrooms=1.0,
            price_per_night_cents=189900,
            cleaning_fee_cents=15000,
            amenities=json.dumps(["Wi-Fi", "Air conditioning", "Free parking", "Self check-in", "Smoke alarm"]),
            str_permit_number="JBP-REG-1192",
            instant_book=False,
            status="active",
        ),
    ]
    db.add_all(listings)
    db.flush()

    seed_photos = [
        "/static/images/jabalpur/hero-bhedaghat.jpg",
        "/static/images/jabalpur/narmada-valley.jpg",
        "/static/images/jabalpur/balance-rock-sun.jpg",
    ]
    for idx, l in enumerate(listings):
        db.add(ListingPhoto(listing_id=l.id, url=seed_photos[idx % len(seed_photos)], sort_order=0))

    # Seed one completed past booking with a review
    past_in = date.today() - timedelta(days=14)
    past_out = date.today() - timedelta(days=11)
    breakdown = calculate_booking_price(listings[0].price_per_night_cents, listings[0].cleaning_fee_cents, 3)
    past_booking = Booking(
        listing_id=listings[0].id,
        guest_id=guest.id,
        check_in=past_in,
        check_out=past_out,
        num_guests=2,
        nights=3,
        nightly_rate_cents=breakdown.nightly_rate_cents,
        subtotal_cents=breakdown.subtotal_cents,
        cleaning_fee_cents=breakdown.cleaning_fee_cents,
        service_fee_cents=breakdown.service_fee_cents,
        tax_cents=breakdown.tax_cents,
        total_cents=breakdown.total_cents,
        host_payout_cents=breakdown.host_payout_cents,
        currency=breakdown.currency,
        payment_flow="legacy_checkout",
        status="completed",
        payment_status="mock_paid",
    )
    db.add(past_booking)
    db.flush()
    reserve_dates_for_booking(db, past_booking)

    db.add(
        Review(
            booking_id=past_booking.id,
            listing_id=listings[0].id,
            author_id=guest.id,
            rating=5,
            comment="Spotless loft, super responsive host, and effortless check-in. Would stay again!",
        )
    )
    db.commit()
