from datetime import date, datetime, timedelta
from io import BytesIO
import json
import re
from types import SimpleNamespace

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session as SQLAlchemySession, sessionmaker

from app.database import Base, get_db
from app.main import app
import app.main as main_module
from app.csrf import CSRF_COOKIE_NAME
from app.models import Booking, BookingPaymentEvent, Listing, Message, PasswordResetCode, Review, User
from app.routers import auth_routes, host as host_routes
from app.seed import seed_initial_data
from app.services.availability import expire_stale_booking_requests, is_listing_available, reserve_dates_for_booking
from app.services.cloudinary_service import PhotoStorageError


class CSRFTestClient(TestClient):
    """Keep existing workflow tests realistic while supplying browser tokens."""

    def raw_request(self, method: str, url: str, **kwargs):
        return super().request(method, url, **kwargs)

    def request(self, method: str, url: str, **kwargs):
        if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            path = url.split("?", 1)[0]
            headers = dict(kwargs.get("headers") or {})
            if path != "/webhooks/stripe" and not any(k.lower() == "x-csrf-token" for k in headers):
                page = super().request("GET", "/")
                match = re.search(r'<meta name="csrf-token" content="([^"]*)"', page.text)
                if match:
                    headers["x-csrf-token"] = match.group(1)
                    kwargs["headers"] = headers
        return super().request(method, url, **kwargs)


def _valid_png_bytes() -> bytes:
    image = Image.new("RGB", (2, 2), color=(34, 120, 90))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@pytest.fixture()
def client(tmp_path):
    # The rate limiter is intentionally in-memory in the app; reset it between
    # isolated TestClient instances so a large suite does not throttle itself.
    main_module._AUTH_RATE_BUCKETS.clear()
    db_file = tmp_path / "test_staylocal.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()
    seed_initial_data(db)
    db.close()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with CSRFTestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str):
    resp = client.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert resp.status_code == 303


def _test_db_session():
    dependency = app.dependency_overrides[get_db]()
    session = next(dependency)
    return session, dependency


def _close_test_db_session(session, dependency):
    session.close()
    try:
        next(dependency)
    except StopIteration:
        pass


def _rendered_csrf_token(response: object) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]*)"', response.text)
    assert match, "page did not render its session-bound CSRF token"
    return match.group(1)


def _create_direct_booking(session, *, status="requested", payment_status="not_due", check_in=None, expires_at=None):
    listing = session.query(Listing).filter_by(id=1).one()
    guest = session.query(User).filter_by(email="guest@staylocal.test").one()
    check_in = check_in or (date.today() + timedelta(days=25))
    check_out = check_in + timedelta(days=2)
    nightly = listing.price_per_night_cents
    booking = Booking(
        listing_id=listing.id,
        guest_id=guest.id,
        check_in=check_in,
        check_out=check_out,
        num_guests=2,
        nights=2,
        nightly_rate_cents=nightly,
        subtotal_cents=nightly * 2,
        total_cents=nightly * 2,
        host_payout_cents=nightly * 2,
        currency="INR",
        payment_flow="host_direct",
        status=status,
        payment_status=payment_status,
        request_expires_at=expires_at,
    )
    session.add(booking)
    session.flush()
    reserve_dates_for_booking(session, booking)
    session.commit()
    return booking.id


def _create_legacy_booking(session, *, check_in=None, session_id=""):
    listing = session.query(Listing).filter_by(id=1).one()
    guest = session.query(User).filter_by(email="guest@staylocal.test").one()
    check_in = check_in or (date.today() + timedelta(days=180))
    booking = Booking(
        listing_id=listing.id,
        guest_id=guest.id,
        check_in=check_in,
        check_out=check_in + timedelta(days=2),
        num_guests=2,
        nights=2,
        nightly_rate_cents=listing.price_per_night_cents,
        subtotal_cents=listing.price_per_night_cents * 2,
        cleaning_fee_cents=0,
        service_fee_cents=0,
        tax_cents=0,
        total_cents=listing.price_per_night_cents * 2,
        host_payout_cents=listing.price_per_night_cents * 2,
        currency="INR",
        payment_flow="legacy_checkout",
        status="pending_payment",
        payment_status="unpaid",
        stripe_session_id=session_id,
    )
    session.add(booking)
    session.commit()
    return booking.id


def test_home_and_search(client: TestClient):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert "Find your place in" in resp.text
    assert "sl-section" in resp.text
    assert "data-scroll-reveal" in resp.text
    assert 'id="sj-modal"' in resp.text
    assert "sl-cinematic-hero" in resp.text
    assert 'id="sl-hero-film"' in resp.text
    assert 'id="sl-hero-title"' in resp.text
    assert "/static/css/homepage-cinematic.css" in resp.text
    assert "/static/js/homepage-cinematic.js" in resp.text
    assert "/static/videos/7507815-uhd_4096_2160_25fps.mp4" in resp.text
    assert 'id="hero-search-form"' in resp.text
    assert 'name="check_in"' in resp.text and 'name="check_out"' in resp.text
    assert 'name="guests"' in resp.text and 'name="property_type"' in resp.text
    assert 'name="max_price" value=""' not in resp.text
    assert resp.text.index('id="hero-search-form"') < resp.text.index('id="explore-stays"')
    assert "Sunlit Cedar Loft" in resp.text

    for asset in (
        "/static/css/app.css",
        "/static/js/app.js",
        "/static/js/homepage-slideshow.js",
        "/static/images/hero-slideshow/slide-01.webp",
        "/static/images/hero-slideshow/slide-02.webp",
        "/static/images/hero-slideshow/slide-03.webp",
        "/static/images/hero-slideshow/slide-04.webp",
        "/static/images/hero-slideshow/slide-05.webp",
        "/static/images/hero-slideshow/slide-06.webp",
        "/static/images/jabalpur/hero-bhedaghat.jpg",
        "/static/images/jabalpur/narmada-valley.jpg",
        "/static/images/jabalpur/dhuandhar-falls.jpg",
        "/static/images/jabalpur/madan-mahal-fort.jpg",
        "/static/images/jabalpur/balance-rock-sun.jpg",
        "/static/images/jabalpur/chausath-yogini.jpg",
        "/static/images/jabalpur/gwarighat-evening.jpg",
    ):
        assert client.get(asset).status_code == 200

    detail = client.get("/listings/1")
    assert detail.status_code == 200
    assert 'name="csrf-token"' in detail.text
    assert "Hosted by Maya Lin" in detail.text
    assert "LodgingBusiness" in detail.text
    assert "/static/images/jabalpur/hero-bhedaghat.jpg" in detail.text

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Sitemap:" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "/listings/1" in sitemap.text

    resp_filtered = client.get("/?q=Wright+Town&guests=2")
    assert resp_filtered.status_code == 200
    assert "The Narmada Boutique Hotel" in resp_filtered.text
    assert "Sunlit Cedar Loft" not in resp_filtered.text


def test_city_selector_lists_active_listing_cities_and_filters(client: TestClient):
    session, dependency = _test_db_session()
    try:
        host = session.query(User).filter_by(email="host@staylocal.test").one()
        indore_listing = Listing(
            host_id=host.id,
            title="Indore Garden Apartment",
            description="A quiet apartment in Indore.",
            property_type="entire_place",
            address="Scheme 54, Indore",
            neighborhood="Vijay Nagar",
            city="Indore",
            latitude=22.7196,
            longitude=75.8577,
            location_confirmed=False,
            max_guests=3,
            bedrooms=2,
            beds=2,
            bathrooms=1.0,
            price_per_night_cents=220000,
            cleaning_fee_cents=0,
            amenities="[]",
            str_permit_number="",
            instant_book=False,
            status="active",
        )
        session.add(indore_listing)
        session.commit()
        indore_listing_id = indore_listing.id
    finally:
        _close_test_db_session(session, dependency)

    indore_page = client.get("/?city=Indore")
    assert indore_page.status_code == 200
    assert "Indore Garden Apartment" in indore_page.text
    assert "Sunlit Cedar Loft" not in indore_page.text
    assert '<option value="Indore" selected>Indore</option>' in indore_page.text
    assert "All Cities" in indore_page.text

    all_cities_page = client.get("/?city=")
    assert all_cities_page.status_code == 200
    assert "Indore Garden Apartment" in all_cities_page.text
    assert "Sunlit Cedar Loft" in all_cities_page.text
    assert '<option value="" selected>All Cities</option>' in all_cities_page.text

    all_city_detail = client.get(f"/listings/{indore_listing_id}")
    assert all_city_detail.status_code == 200
    assert '<option value="" selected>All Cities</option>' in all_city_detail.text

    check_in = (date.today() + timedelta(days=30)).isoformat()
    check_out = (date.today() + timedelta(days=32)).isoformat()
    detail = client.get(
        f"/listings/{indore_listing_id}?city=Indore&check_in={check_in}&check_out={check_out}"
    )
    assert detail.status_code == 200
    assert "Listings in Indore can be explored" in detail.text
    assert f'action="/listings/{indore_listing_id}/book"' not in detail.text

    _login(client, "guest@staylocal.test", "guest1234")
    blocked_booking = client.post(
        f"/listings/{indore_listing_id}/book",
        data={"check_in": check_in, "check_out": check_out, "num_guests": "1"},
        follow_redirects=False,
    )
    assert blocked_booking.status_code == 303
    assert "Booking+requests+for+Indore" in blocked_booking.headers["location"]


def test_live_endpoint_succeeds_without_database_access(client: TestClient):
    previous = app.dependency_overrides[get_db]

    def unavailable_db():
        raise AssertionError("/live must not request a database session")
        yield

    app.dependency_overrides[get_db] = unavailable_db
    try:
        response = client.get("/live")
    finally:
        app.dependency_overrides[get_db] = previous
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_safe_503_when_database_is_unavailable(client: TestClient):
    from sqlalchemy.exc import OperationalError

    previous = app.dependency_overrides[get_db]

    class UnavailableSession:
        def execute(self, statement):
            raise OperationalError("SELECT 1", {}, RuntimeError("private connection detail"))

        def close(self):
            pass

    def unavailable_db():
        yield UnavailableSession()

    app.dependency_overrides[get_db] = unavailable_db
    try:
        response = client.get("/ready")
    finally:
        app.dependency_overrides[get_db] = previous
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "private connection detail" not in response.text
    assert "SELECT" not in response.text


def test_health_remains_backward_compatible_database_readiness(client: TestClient):
    ready = client.get("/ready")
    health = client.get("/health")
    assert ready.status_code == health.status_code == 200
    assert ready.json() == health.json()


def test_csrf_rejects_missing_and_invalid_tokens_and_rotates_auth_sessions(client: CSRFTestClient):
    login_page = client.get("/login")
    assert login_page.status_code == 200
    anonymous_token = _rendered_csrf_token(login_page)
    assert client.cookies.get(CSRF_COOKIE_NAME)
    cookie_header = next(value for key, value in login_page.headers.multi_items() if key.lower() == "set-cookie")
    assert "httponly" in cookie_header.lower()
    assert "samesite=lax" in cookie_header.lower()

    missing = client.raw_request(
        "POST",
        "/login",
        data={"email": "guest@staylocal.test", "password": "guest1234"},
    )
    assert missing.status_code == 403
    invalid = client.raw_request(
        "POST",
        "/login",
        data={"email": "guest@staylocal.test", "password": "guest1234"},
        headers={"x-csrf-token": "not-the-session-token"},
    )
    assert invalid.status_code == 403

    login = client.raw_request(
        "POST",
        "/login",
        data={"email": "guest@staylocal.test", "password": "guest1234"},
        headers={"x-csrf-token": anonymous_token},
        follow_redirects=False,
    )
    assert login.status_code == 303
    assert client.cookies.get("staylocal_session")
    assert client.cookies.get(CSRF_COOKIE_NAME) is None

    authenticated_page = client.get("/account")
    authenticated_token = _rendered_csrf_token(authenticated_page)
    assert authenticated_token != anonymous_token
    assert "csrf_token=" not in authenticated_page.url.path

    # The header path is the supported mechanism for same-origin scripts.
    logout = client.raw_request(
        "POST", "/logout", headers={"x-csrf-token": authenticated_token}, follow_redirects=False
    )
    assert logout.status_code == 303
    assert client.cookies.get("staylocal_session") is None
    assert client.cookies.get(CSRF_COOKIE_NAME) is None
    post_logout_page = client.get("/login")
    assert _rendered_csrf_token(post_logout_page) != authenticated_token

    # Changing a guest into a host changes authorization state and rotates the
    # browser token while retaining the authenticated account.
    _login(client, "guest@staylocal.test", "guest1234")
    before_role_change = _rendered_csrf_token(client.get("/account"))
    role_change = client.post(
        "/account",
        data={"full_name": "Alex Rivera", "phone": "", "bio": "", "become_host": "1"},
        follow_redirects=False,
    )
    assert role_change.status_code == 303
    assert client.cookies.get(CSRF_COOKIE_NAME) is None
    after_role_change = _rendered_csrf_token(client.get("/account"))
    assert after_role_change != before_role_change


def test_registration_rotates_anonymous_csrf_session(client: CSRFTestClient):
    page = client.get("/register")
    anonymous_token = _rendered_csrf_token(page)
    registered = client.raw_request(
        "POST",
        "/register",
        data={
            "full_name": "New Test Guest",
            "email": "csrf-registration@staylocal.test",
            "password": "testpassword",
            "role": "guest",
        },
        headers={"x-csrf-token": anonymous_token},
        follow_redirects=False,
    )
    assert registered.status_code == 303
    assert client.cookies.get(CSRF_COOKIE_NAME) is None
    assert client.cookies.get("staylocal_session")
    assert _rendered_csrf_token(client.get("/account")) != anonymous_token


def test_csrf_protects_guest_host_admin_and_multipart_actions(client: CSRFTestClient):
    session, dependency = _test_db_session()
    try:
        booking_id = _create_direct_booking(session, status="confirmed", payment_status="pay_at_property")
        cancel_id = _create_direct_booking(
            session,
            status="confirmed",
            payment_status="pay_at_property",
            check_in=date.today() + timedelta(days=100),
        )
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "guest@staylocal.test", "guest1234")
    missing_guest_token = client.raw_request(
        "POST", f"/bookings/{cancel_id}/cancel", follow_redirects=False
    )
    assert missing_guest_token.status_code == 403
    guest_cancel = client.post(f"/bookings/{cancel_id}/cancel", follow_redirects=False)
    assert guest_cancel.status_code == 303

    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    upload_page = client.get("/host/listings/new")
    upload_token = _rendered_csrf_token(upload_page)
    assert upload_token in upload_page.text
    assert 'enctype="multipart/form-data"' in upload_page.text
    missing_upload_token = client.raw_request(
        "POST",
        "/host/listings/new",
        data={"title": "Missing token"},
        files={"photos": ("room.png", _valid_png_bytes(), "image/png")},
    )
    assert missing_upload_token.status_code == 403
    # The normal TestClient wrapper supplies the token as a header without
    # altering the multipart boundary or uploaded file bytes.
    authorized_host_action = client.post(
        f"/host/bookings/{booking_id}/payment-received",
        data={"method": "cash"},
        follow_redirects=False,
    )
    assert authorized_host_action.status_code == 303

    client.post("/logout")
    _login(client, "admin@staylocal.test", "admin1234")
    admin_page = client.get("/admin")
    assert _rendered_csrf_token(admin_page)
    missing_admin_token = client.raw_request(
        "POST", "/admin/listings/1/status", data={"status": "suspended"}, follow_redirects=False
    )
    assert missing_admin_token.status_code == 403
    admin_action = client.post(
        "/admin/listings/1/status", data={"status": "suspended"}, follow_redirects=False
    )
    assert admin_action.status_code == 303


def test_stripe_webhook_exemption_still_checks_provider_signature(client: CSRFTestClient, monkeypatch):
    from app.routers import bookings as booking_routes

    monkeypatch.setattr(booking_routes.settings.__class__, "stripe_is_configured", property(lambda self: True))
    seen = []

    def reject_bad_signature(payload, signature, secret):
        seen.append((payload, signature))
        raise ValueError("invalid signature")

    monkeypatch.setattr(booking_routes.stripe.Webhook, "construct_event", reject_bad_signature)
    response = client.raw_request(
        "POST", "/webhooks/stripe", content=b"{}", headers={"stripe-signature": "invalid"}
    )
    assert response.status_code == 400
    assert seen == [(b"{}", "invalid")]


def test_stripe_success_return_requires_owned_stored_session_and_provider_verification(
    client: CSRFTestClient, monkeypatch
):
    from app.routers import bookings as booking_routes

    session, dependency = _test_db_session()
    try:
        booking_id = _create_legacy_booking(
            session,
            check_in=date.today() + timedelta(days=120),
            session_id="cs_test_return_session",
        )
        other_booking_id = _create_legacy_booking(
            session,
            check_in=date.today() + timedelta(days=130),
            session_id="cs_other_booking_session",
        )
    finally:
        _close_test_db_session(session, dependency)

    verified_sessions = []
    verification_result = {"intent": None}
    monkeypatch.setattr(
        booking_routes,
        "verify_stripe_session",
        lambda session_id: verified_sessions.append(session_id) or verification_result["intent"],
    )
    _login(client, "guest@staylocal.test", "guest1234")

    mismatch = client.raw_request(
        "GET",
        f"/bookings/{booking_id}/stripe-success?session_id=cs_other_booking_session",
        follow_redirects=False,
    )
    assert mismatch.status_code == 400
    assert verified_sessions == []

    unpaid = client.raw_request(
        "GET",
        f"/bookings/{booking_id}/stripe-success?session_id=cs_test_return_session",
        follow_redirects=False,
    )
    assert unpaid.status_code == 303
    assert unpaid.headers["location"] == f"/bookings/{booking_id}/checkout?cancelled=1"
    session, dependency = _test_db_session()
    try:
        unpaid_record = session.query(Booking).filter_by(id=booking_id).one()
        assert (unpaid_record.status, unpaid_record.payment_status) == ("pending_payment", "unpaid")
    finally:
        _close_test_db_session(session, dependency)

    verification_result["intent"] = "pi_verified_by_provider"
    response = client.raw_request(
        "GET",
        f"/bookings/{booking_id}/stripe-success?session_id=cs_test_return_session",
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert verified_sessions == ["cs_test_return_session", "cs_test_return_session"]

    session, dependency = _test_db_session()
    try:
        updated = session.query(Booking).filter_by(id=booking_id).one()
        assert updated.status == "confirmed"
        assert updated.payment_status == "paid"
        assert updated.stripe_payment_intent_id == "pi_verified_by_provider"
        other = session.query(Booking).filter_by(id=other_booking_id).one()
        assert (other.status, other.payment_status) == ("pending_payment", "unpaid")
    finally:
        _close_test_db_session(session, dependency)


def test_legacy_retry_checkout_stores_the_session_for_its_booking(client: CSRFTestClient, monkeypatch):
    from app.routers import bookings as booking_routes

    session, dependency = _test_db_session()
    try:
        booking_id = _create_legacy_booking(session, session_id="")
    finally:
        _close_test_db_session(session, dependency)

    captured = []

    def mocked_checkout(booking, listing_title):
        captured.append((booking.id, listing_title))
        return SimpleNamespace(
            checkout_url="https://checkout.example.test/session",
            session_id="cs_mock_associated",
        )

    monkeypatch.setattr(booking_routes, "create_checkout_session", mocked_checkout)
    _login(client, "guest@staylocal.test", "guest1234")
    response = client.post(f"/bookings/{booking_id}/retry-stripe", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "https://checkout.example.test/session"
    assert captured and captured[0][0] == booking_id

    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.stripe_session_id == "cs_mock_associated"
        assert booking.payment_flow == "legacy_checkout"
        assert booking.status == "pending_payment"
    finally:
        _close_test_db_session(session, dependency)


def test_csrf_cookie_uses_secure_flag_in_production(client: CSRFTestClient, monkeypatch):
    from app.csrf import settings as csrf_settings

    monkeypatch.setattr(csrf_settings, "environment", "production")
    response = client.get("/login")
    cookie = next(value for key, value in response.headers.multi_items() if key.lower() == "set-cookie")
    assert "secure" in cookie.lower()
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()


def test_booking_and_double_booking_prevention(client: TestClient):
    _login(client, "guest@staylocal.test", "guest1234")

    ci = (date.today() + timedelta(days=10)).isoformat()
    co = (date.today() + timedelta(days=13)).isoformat()

    # First guest books listing 1
    resp = client.post(
        "/listings/1/book",
        data={"check_in": ci, "check_out": co, "num_guests": 2, "guest_note": "Arriving at 4pm"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/bookings?requested=")
    session, dependency = _test_db_session()
    try:
        booking = (
            session.query(Booking)
            .filter(Booking.listing_id == 1, Booking.guest.has(User.email == "guest@staylocal.test"))
            .order_by(Booking.id.desc())
            .first()
        )
        assert booking is not None
        booking_id = booking.id
        assert booking.payment_flow == "host_direct"
        assert booking.status == "requested"
        assert booking.payment_status == "not_due"
        assert booking.stripe_session_id == ""
        assert booking.cancellation_policy_snapshot is None
        assert booking.cancellation_policy_version_snapshot is None
        assert booking.cancellation_policy_accepted_at is None
        assert 23 * 60 * 60 <= (booking.request_expires_at - booking.created_at).total_seconds() <= 24 * 60 * 60 + 2
    finally:
        _close_test_db_session(session, dependency)

    # Repeating the same submission cannot create a second overlapping hold.
    duplicate_submission = client.post(
        "/listings/1/book",
        data={"check_in": ci, "check_out": co, "num_guests": 2},
        follow_redirects=True,
    )
    assert duplicate_submission.status_code == 200
    assert "Selected dates are unavailable" in duplicate_submission.text
    session, dependency = _test_db_session()
    try:
        same_date_bookings = (
            session.query(Booking)
            .filter(
                Booking.listing_id == 1,
                Booking.guest.has(User.email == "guest@staylocal.test"),
                Booking.check_in == date.fromisoformat(ci),
                Booking.check_out == date.fromisoformat(co),
            )
            .count()
        )
        assert same_date_bookings == 1
    finally:
        _close_test_db_session(session, dependency)

    # Host acceptance confirms the booking; it does not simulate or collect payment.
    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    accepted = client.post(
        f"/host/bookings/{booking_id}/decision",
        data={"action": "accept"},
        follow_redirects=False,
    )
    assert accepted.status_code == 303
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.status == "confirmed"
        assert booking.payment_status == "pay_at_property"
        assert booking.payment_flow == "host_direct"
    finally:
        _close_test_db_session(session, dependency)

    # Register a second guest and try to book overlapping dates
    client.post("/logout")
    reg = client.post(
        "/register",
        data={
            "full_name": "Second Guest",
            "email": "guest2@staylocal.test",
            "password": "password123",
            "role": "guest",
        },
        follow_redirects=False,
    )
    assert reg.status_code == 303

    # A different guest cannot see or open the first guest's booking.
    assert client.get("/bookings").status_code == 200
    assert "Sunlit Cedar Loft" not in client.get("/bookings").text
    assert client.get(f"/bookings/{booking_id}/checkout").status_code == 404

    overlap_ci = (date.today() + timedelta(days=11)).isoformat()
    overlap_co = (date.today() + timedelta(days=14)).isoformat()
    conflict = client.post(
        "/listings/1/book",
        data={"check_in": overlap_ci, "check_out": overlap_co, "num_guests": 1},
        follow_redirects=True,
    )
    assert conflict.status_code == 200
    assert "no longer available" in conflict.text

    # A different host cannot cancel the first host's property.
    client.post("/logout")
    second_host = client.post(
        "/register",
        data={
            "full_name": "Second Host",
            "email": "host2@staylocal.test",
            "password": "password123",
            "role": "host",
        },
        follow_redirects=False,
    )
    assert second_host.status_code == 303
    unauthorized_host_action = client.post("/host/listings/1/cancel", follow_redirects=False)
    assert unauthorized_host_action.status_code == 404
    session, dependency = _test_db_session()
    try:
        assert session.query(Listing).filter_by(id=1).one().status == "active"
    finally:
        _close_test_db_session(session, dependency)


def test_host_blocked_dates_reject_overlap_but_allow_nonoverlapping_request(client: TestClient):
    blocked_start = date.today() + timedelta(days=210)
    blocked_end = blocked_start + timedelta(days=1)
    _login(client, "host@staylocal.test", "host1234")
    calendar_page = client.get("/host/listings/1/calendar")
    assert calendar_page.status_code == 200
    blocked = client.post(
        "/host/listings/1/calendar/block",
        data={"start_date": blocked_start.isoformat(), "end_date": blocked_end.isoformat()},
        follow_redirects=False,
    )
    assert blocked.status_code == 303

    client.post("/logout")
    _login(client, "guest@staylocal.test", "guest1234")
    denied = client.post(
        "/listings/1/book",
        data={
            "check_in": blocked_start.isoformat(),
            "check_out": (blocked_end + timedelta(days=1)).isoformat(),
            "num_guests": 1,
        },
        follow_redirects=True,
    )
    assert denied.status_code == 200
    assert "Selected dates are unavailable" in denied.text

    available_start = blocked_end + timedelta(days=3)
    accepted = client.post(
        "/listings/1/book",
        data={
            "check_in": available_start.isoformat(),
            "check_out": (available_start + timedelta(days=2)).isoformat(),
            "num_guests": 1,
        },
        follow_redirects=False,
    )
    assert accepted.status_code == 303
    assert accepted.headers["location"].startswith("/bookings?requested=")


def test_new_booking_uses_direct_flow_and_never_creates_stripe_session(client: TestClient, monkeypatch):
    from app.routers import bookings as booking_routes

    def fail_if_called(*args, **kwargs):
        pytest.fail("A direct host booking must not create a Stripe Checkout session.")

    monkeypatch.setattr(booking_routes, "create_checkout_session", fail_if_called)
    monkeypatch.setattr(booking_routes.settings.__class__, "stripe_is_configured", property(lambda self: False))
    _login(client, "guest@staylocal.test", "guest1234")
    response = client.post(
        "/listings/1/book",
        data={
            "check_in": (date.today() + timedelta(days=50)).isoformat(),
            "check_out": (date.today() + timedelta(days=52)).isoformat(),
            "num_guests": 2,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(listing_id=1, payment_flow="host_direct").order_by(Booking.id.desc()).first()
        assert booking is not None
        assert booking.status == "requested"
        assert booking.payment_status == "not_due"
        assert booking.stripe_session_id == ""
        assert booking.service_fee_cents == 0
        assert booking.total_cents == booking.host_payout_cents
        booking_id = booking.id
    finally:
        _close_test_db_session(session, dependency)

    # Old checkout and mock endpoints must not change a new direct booking.
    assert client.post(f"/bookings/{booking_id}/mock-pay", follow_redirects=False).status_code == 303
    assert client.post(f"/bookings/{booking_id}/retry-stripe", follow_redirects=False).status_code == 303
    assert client.get(f"/bookings/{booking_id}/stripe-success?session_id=cs_any").status_code == 404
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert (booking.status, booking.payment_status) == ("requested", "not_due")
    finally:
        _close_test_db_session(session, dependency)


def test_host_reported_receipt_and_refund_are_authorized_and_audited(client: TestClient):
    session, dependency = _test_db_session()
    try:
        booking_id = _create_direct_booking(session, status="confirmed", payment_status="pay_at_property")
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "guest@staylocal.test", "guest1234")
    unauthorized = client.post(f"/host/bookings/{booking_id}/payment-received", data={"method": "cash"})
    assert unauthorized.status_code == 403

    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    receipt = client.post(
        f"/host/bookings/{booking_id}/payment-received",
        data={"method": "upi"},
        follow_redirects=False,
    )
    assert receipt.status_code == 303
    duplicate_receipt = client.post(
        f"/host/bookings/{booking_id}/payment-received",
        data={"method": "upi"},
        follow_redirects=False,
    )
    assert duplicate_receipt.status_code == 409

    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        event = session.query(BookingPaymentEvent).filter_by(booking_id=booking_id).one()
        assert booking.status == "confirmed"
        assert booking.payment_status == "reported_received_by_host"
        assert event.event_type == "host_reported_receipt"
        assert event.actor_id == booking.listing.host_id
        assert event.amount_cents == booking.total_cents
        assert event.currency == booking.currency
        assert event.method == "upi"
        assert event.created_at is not None
        assert event.created_at.tzinfo is None
    finally:
        _close_test_db_session(session, dependency)

    client.post("/logout")
    _login(client, "guest@staylocal.test", "guest1234")
    cancelled = client.post(
        f"/bookings/{booking_id}/cancel",
        data={"reason": "changed_plans"},
        follow_redirects=False,
    )
    assert cancelled.status_code == 303
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.status == "cancelled"
        assert booking.cancelled_by == "guest"
        assert booking.cancellation_reason == "changed_plans"
        assert booking.payment_status == "reported_received_by_host"
    finally:
        _close_test_db_session(session, dependency)

    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    refund = client.post(
        f"/host/bookings/{booking_id}/payment-refunded",
        data={"method": "cash"},
        follow_redirects=False,
    )
    assert refund.status_code == 303
    duplicate_refund = client.post(
        f"/host/bookings/{booking_id}/payment-refunded",
        data={"method": "cash"},
        follow_redirects=False,
    )
    assert duplicate_refund.status_code == 409
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        events = session.query(BookingPaymentEvent).filter_by(booking_id=booking_id).order_by(BookingPaymentEvent.id).all()
        assert booking.payment_status == "reported_refunded_by_host"
        assert [event.event_type for event in events] == ["host_reported_receipt", "host_reported_refund"]
        assert all(event.actor_id == booking.listing.host_id for event in events)
        assert all(event.created_at.tzinfo is None for event in events)
    finally:
        _close_test_db_session(session, dependency)

    client.post("/logout")
    _login(client, "guest@staylocal.test", "guest1234")
    guest_history = client.get("/bookings")
    assert "The host reports issuing a direct refund" in guest_history.text
    assert "Stay did not process or independently verify it" in guest_history.text


def test_rejection_and_expiry_release_direct_booking_dates(client: TestClient):
    check_in = date.today() + timedelta(days=60)
    session, dependency = _test_db_session()
    try:
        rejected_id = _create_direct_booking(session, check_in=check_in)
    finally:
        _close_test_db_session(session, dependency)
    _login(client, "host@staylocal.test", "host1234")
    rejected = client.post(
        f"/host/bookings/{rejected_id}/decision",
        data={"action": "decline"},
        follow_redirects=False,
    )
    assert rejected.status_code == 303
    session, dependency = _test_db_session()
    try:
        record = session.query(Booking).filter_by(id=rejected_id).one()
        assert (record.status, record.payment_status) == ("rejected", "not_applicable")
        assert is_listing_available(session, record.listing_id, record.check_in, record.check_out)

        expired_id = _create_direct_booking(
            session,
            check_in=check_in + timedelta(days=4),
            expires_at=datetime.utcnow() - timedelta(minutes=1),
        )
        expired = session.query(Booking).filter_by(id=expired_id).one()
        assert is_listing_available(session, expired.listing_id, expired.check_in, expired.check_out)
        session.refresh(expired)
        assert expired.status == "expired"
        assert expired.payment_status == "not_applicable"
        assert expired.cancelled_by == "system"
        assert expired.cancellation_reason == "request_expired"
        assert expired.expired_at is not None
        assert is_listing_available(session, expired.listing_id, expired.check_in, expired.check_out)

        confirmed_id = _create_direct_booking(
            session,
            status="confirmed",
            payment_status="pay_at_property",
            check_in=check_in + timedelta(days=12),
            expires_at=datetime.utcnow() - timedelta(minutes=1),
        )
        confirmed = session.query(Booking).filter_by(id=confirmed_id).one()
        assert not is_listing_available(session, confirmed.listing_id, confirmed.check_in, confirmed.check_out)
        session.refresh(confirmed)
        assert confirmed.status == "confirmed"
        assert confirmed.payment_status == "pay_at_property"
    finally:
        _close_test_db_session(session, dependency)


def test_only_host_can_complete_ended_direct_booking(client: TestClient):
    session, dependency = _test_db_session()
    try:
        booking_id = _create_direct_booking(
            session,
            status="confirmed",
            payment_status="reported_received_by_host",
            check_in=date.today() - timedelta(days=3),
        )
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "guest@staylocal.test", "guest1234")
    denied = client.post(f"/host/bookings/{booking_id}/complete", follow_redirects=False)
    assert denied.status_code == 403
    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    completed = client.post(f"/host/bookings/{booking_id}/complete", follow_redirects=False)
    assert completed.status_code == 303
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.status == "completed"
        assert booking.payment_status == "reported_received_by_host"
        assert booking.completed_at is not None
    finally:
        _close_test_db_session(session, dependency)


def test_host_cancellation_releases_direct_hold_without_claiming_refund(client: TestClient):
    session, dependency = _test_db_session()
    try:
        booking_id = _create_direct_booking(session, status="confirmed", payment_status="pay_at_property")
        booking = session.query(Booking).filter_by(id=booking_id).one()
        dates = (booking.check_in, booking.check_out)
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "host@staylocal.test", "host1234")
    response = client.post(
        f"/host/bookings/{booking_id}/cancel",
        data={"reason": "host_unavailable"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.status == "cancelled"
        assert booking.cancelled_by == "host"
        assert booking.cancellation_reason == "host_unavailable"
        assert booking.payment_status == "not_applicable"
        assert booking.cancelled_at is not None
        assert session.query(BookingPaymentEvent).filter_by(booking_id=booking_id).count() == 0
        assert is_listing_available(session, booking.listing_id, *dates)
    finally:
        _close_test_db_session(session, dependency)


def test_legacy_stripe_webhook_cannot_confirm_host_direct_booking(client: TestClient, monkeypatch):
    from app.routers import bookings as booking_routes

    session, dependency = _test_db_session()
    try:
        booking_id = _create_direct_booking(session)
    finally:
        _close_test_db_session(session, dependency)

    event = {
        "type": "checkout.session.completed",
        "data": {"object": {
            "id": "cs_unrelated",
            "payment_status": "paid",
            "payment_intent": "pi_unrelated",
            "metadata": {"booking_id": str(booking_id)},
        }},
    }
    monkeypatch.setattr(booking_routes.settings.__class__, "stripe_is_configured", property(lambda self: True))
    monkeypatch.setattr(booking_routes.stripe.Webhook, "construct_event", lambda *args: event)
    response = client.post("/webhooks/stripe", content=b"{}", headers={"stripe-signature": "test"})
    assert response.status_code == 200
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.payment_flow == "host_direct"
        assert booking.status == "requested"
        assert booking.payment_status == "not_due"
        assert booking.stripe_payment_intent_id == ""
    finally:
        _close_test_db_session(session, dependency)


def test_cancelled_listing_keeps_confirmed_guest_access_and_blocks_new_bookings(client: TestClient):
    session, dependency = _test_db_session()
    try:
        listing = session.query(Listing).filter_by(id=1).one()
        listing.location_confirmed = True
        listing.address = "14 South Civil Lines, Wright Town, Jabalpur"
        guest = session.query(User).filter_by(email="guest@staylocal.test").one()
        booking = Booking(
            listing_id=listing.id,
            guest_id=guest.id,
            check_in=date.today() + timedelta(days=30),
            check_out=date.today() + timedelta(days=32),
            num_guests=2,
            nights=2,
            nightly_rate_cents=listing.price_per_night_cents,
            subtotal_cents=listing.price_per_night_cents * 2,
            total_cents=listing.price_per_night_cents * 2,
            host_payout_cents=listing.price_per_night_cents * 2,
            status="confirmed",
            payment_status="paid",
            payment_flow="legacy_checkout",
        )
        session.add(booking)
        session.commit()
        booking_id = booking.id
        exact_address = listing.address
        exact_latitude = listing.latitude
        exact_longitude = listing.longitude
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "host@staylocal.test", "host1234")
    cancellation = client.post("/host/listings/1/cancel", follow_redirects=False)
    assert cancellation.status_code == 303
    client.post("/logout")

    _login(client, "guest@staylocal.test", "guest1234")
    booked_guest_page = client.get("/listings/1")
    assert booked_guest_page.status_code == 200
    assert exact_address in booked_guest_page.text
    assert f'data-lat="{exact_latitude}"' in booked_guest_page.text
    assert f'data-lng="{exact_longitude}"' in booked_guest_page.text
    assert "not accepting new bookings" in booked_guest_page.text
    assert 'action="/listings/1/book"' not in booked_guest_page.text

    client.post("/logout")
    public_page = client.get("/listings/1")
    assert public_page.status_code == 404

    session, dependency = _test_db_session()
    try:
        from app.auth import hash_password

        new_guest = User(
            email="newguest@staylocal.test",
            full_name="New Guest",
            password_hash=hash_password("password123"),
            role="guest",
            is_verified=True,
        )
        session.add(new_guest)
        session.commit()
        current_booking = session.query(Booking).filter_by(id=booking_id).one()
        assert current_booking.status == "confirmed"
        assert current_booking.payment_status == "paid"
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "newguest@staylocal.test", "password123")
    rejected = client.post(
        "/listings/1/book",
        data={
            "check_in": (date.today() + timedelta(days=40)).isoformat(),
            "check_out": (date.today() + timedelta(days=42)).isoformat(),
            "num_guests": 1,
        },
    )
    assert rejected.status_code == 404

    session, dependency = _test_db_session()
    try:
        current_booking = session.query(Booking).filter_by(id=booking_id).one()
        assert current_booking.status == "confirmed"
        assert current_booking.payment_status == "paid"
    finally:
        _close_test_db_session(session, dependency)


def test_host_listing_compliance_and_booking_decision(client: TestClient):
    _login(client, "host@staylocal.test", "host1234")

    dash = client.get("/host")
    assert dash.status_code == 200
    assert "Host Dashboard" in dash.text
    calendar_page = client.get("/host/listings/1/calendar")
    assert calendar_page.status_code == 200
    assert "Block Dates" in calendar_page.text

    # Exceeding local occupancy cap (3 guests per bedroom) should fail validation
    bad_resp = client.post(
        "/host/listings/new",
        data={
            "title": "Overcrowded Room",
            "description": "Nice room",
            "property_type": "private_room",
            "address": "100 Main St",
            "max_guests": 10,
            "bedrooms": 1,
            "beds": 1,
            "bathrooms": 1.0,
            "price_per_night": 1500.0,
            "cleaning_fee": 200.0,
            "str_permit_number": "",
        },
    )
    assert bad_resp.status_code == 400
    assert "occupancy rule" in bad_resp.text

    # Valid listing with permit succeeds
    ok_resp = client.post(
        "/host/listings/new",
        data={
            "title": "Permitted Studio",
            "description": "Cozy studio",
            "property_type": "private_room",
            "address": "102 Main St",
            "max_guests": 2,
            "bedrooms": 1,
            "beds": 1,
            "bathrooms": 1.0,
            "price_per_night": 95.0,
            "cleaning_fee": 15.0,
            "str_permit_number": "STR-9999",
            "latitude": "23.2101",
            "longitude": "79.9901",
            "location_confirmed": "1",
        },
        follow_redirects=False,
    )
    assert ok_resp.status_code == 303


def test_messaging_review_and_admin(client: TestClient):
    _login(client, "guest@staylocal.test", "guest1234")

    session, dependency = _test_db_session()
    try:
        guest = session.query(User).filter_by(email="guest@staylocal.test").one()
        host_user = session.query(User).filter_by(email="host@staylocal.test").one()
        incoming = Message(
            sender_id=host_user.id,
            recipient_id=guest.id,
            body="Incoming test message",
            is_read=False,
        )
        session.add(incoming)
        session.commit()
        incoming_id = incoming.id
    finally:
        _close_test_db_session(session, dependency)

    thread_page = client.get("/messages/2")
    assert thread_page.status_code == 200
    assert "Incoming test message" in thread_page.text
    session, dependency = _test_db_session()
    try:
        assert session.query(Message).filter_by(id=incoming_id).one().is_read is False
    finally:
        _close_test_db_session(session, dependency)

    missing_read_token = client.raw_request("POST", "/messages/2/read", follow_redirects=False)
    assert missing_read_token.status_code == 403
    token = _rendered_csrf_token(thread_page)
    read_response = client.raw_request(
        "POST",
        "/messages/2/read",
        headers={"x-csrf-token": token, "x-requested-with": "XMLHttpRequest"},
    )
    assert read_response.status_code == 200
    assert read_response.json() == {"status": "read", "updated": 1}
    session, dependency = _test_db_session()
    try:
        assert session.query(Message).filter_by(id=incoming_id).one().is_read is True
    finally:
        _close_test_db_session(session, dependency)

    # Send message to host (user id 2)
    msg_resp = client.post(
        "/messages/send",
        data={"recipient_id": 2, "listing_id": 1, "body": "Is early check-in possible?"},
        follow_redirects=True,
    )
    assert msg_resp.status_code == 200
    assert "Is early check-in possible?" in msg_resp.text

    # Admin dashboard accessible to admin
    client.post("/logout")
    _login(client, "admin@staylocal.test", "admin1234")
    admin_resp = client.get("/admin")
    assert admin_resp.status_code == 200
    assert "Admin Moderation" in admin_resp.text
    assert "Host-reported direct payments and refunds are not counted" in admin_resp.text


def test_direct_booking_guest_and_host_interfaces(client: TestClient):
    detail = client.get(
        "/listings/1",
        params={
            "check_in": (date.today() + timedelta(days=90)).isoformat(),
            "check_out": (date.today() + timedelta(days=92)).isoformat(),
            "guests": 2,
        },
    )
    assert detail.status_code == 200
    assert "Request first · pay the host at the property" in detail.text
    assert "Submitting these dates sends a request" in detail.text
    assert "No cancellation policy published" in detail.text
    assert "Send Booking Request" in detail.text
    assert "Platform service fee" not in detail.text
    assert "Reserve &amp; Pay" not in detail.text

    session, dependency = _test_db_session()
    try:
        request_id = _create_direct_booking(session, status="requested")
        confirmed_id = _create_direct_booking(
            session,
            status="confirmed",
            payment_status="pay_at_property",
            check_in=date.today() + timedelta(days=100),
        )
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "guest@staylocal.test", "guest1234")
    guest_page = client.get("/bookings")
    assert guest_page.status_code == 200
    assert "Requested — waiting for host" in guest_page.text
    assert "Pay host at property" in guest_page.text
    assert "Stay does not collect or verify payment" in guest_page.text
    assert "Continue legacy checkout" not in guest_page.text

    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    host_page = client.get("/host")
    assert host_page.status_code == 200
    assert 'action="/host/bookings/%s/decision"' % request_id in host_page.text
    assert 'action="/host/bookings/%s/payment-received"' % confirmed_id in host_page.text
    assert "Payout:" not in host_page.text
    assert "Confirmed Earnings" not in host_page.text
    assert 'name="method"' in host_page.text


def test_policy_acknowledgment_snapshot_survives_host_edits_and_confirmation(client: CSRFTestClient):
    policy_v1 = "Guest and host will discuss cancellation directly."
    session, dependency = _test_db_session()
    try:
        listing = session.query(Listing).filter_by(id=1).one()
        listing.cancellation_policy_text = policy_v1
        listing.cancellation_policy_version = 4
        listing.cancellation_policy_updated_at = datetime.utcnow()
        session.commit()
    finally:
        _close_test_db_session(session, dependency)

    check_in = (date.today() + timedelta(days=155)).isoformat()
    check_out = (date.today() + timedelta(days=157)).isoformat()
    detail = client.get("/listings/1", params={"check_in": check_in, "check_out": check_out, "guests": 2})
    assert detail.status_code == 200
    assert policy_v1 in detail.text
    assert 'name="accept_cancellation_policy"' in detail.text

    _login(client, "guest@staylocal.test", "guest1234")
    missing_ack = client.post(
        "/listings/1/book",
        data={"check_in": check_in, "check_out": check_out, "num_guests": 2},
        follow_redirects=False,
    )
    assert missing_ack.status_code == 303
    assert "acknowledge" in missing_ack.headers["location"]
    session, dependency = _test_db_session()
    try:
        assert session.query(Booking).filter_by(listing_id=1, check_in=date.fromisoformat(check_in)).count() == 0
    finally:
        _close_test_db_session(session, dependency)

    submitted = client.post(
        "/listings/1/book",
        data={
            "check_in": check_in,
            "check_out": check_out,
            "num_guests": 2,
            "accept_cancellation_policy": "1",
        },
        follow_redirects=False,
    )
    assert submitted.status_code == 303
    booking_id = int(submitted.headers["location"].split("requested=")[1])
    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        assert booking.cancellation_policy_snapshot == policy_v1
        assert booking.cancellation_policy_version_snapshot == 4
        assert booking.cancellation_policy_accepted_at is not None
    finally:
        _close_test_db_session(session, dependency)

    edit_form = {
        "title": "Sunlit Cedar Loft",
        "description": "A comfortable Jabalpur stay.",
        "property_type": "entire_place",
        "address": "21 Example Road",
        "neighborhood": "Civil Lines",
        "city": "Jabalpur",
        "latitude": "23.2101",
        "longitude": "79.9901",
        "location_confirmed": "1",
        "max_guests": "4",
        "bedrooms": "2",
        "beds": "2",
        "bathrooms": "1.5",
        "price_per_night": "1000",
        "cleaning_fee": "0",
        "cancellation_policy_text": "Updated after the request was submitted.",
    }
    client.post("/logout")
    _login(client, "host@staylocal.test", "host1234")
    updated_after_request = client.post("/host/listings/1/edit", data=edit_form, follow_redirects=False)
    assert updated_after_request.status_code == 303

    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        listing = session.query(Listing).filter_by(id=1).one()
        assert listing.cancellation_policy_version == 5
        assert listing.cancellation_policy_text == "Updated after the request was submitted."
        assert booking.cancellation_policy_snapshot == policy_v1
        assert booking.cancellation_policy_version_snapshot == 4
    finally:
        _close_test_db_session(session, dependency)

    accepted = client.post(
        f"/host/bookings/{booking_id}/decision",
        data={"action": "accept"},
        follow_redirects=False,
    )
    assert accepted.status_code == 303
    edit_form["cancellation_policy_text"] = "Updated after host acceptance."
    changed_again = client.post("/host/listings/1/edit", data=edit_form, follow_redirects=False)
    assert changed_again.status_code == 303

    session, dependency = _test_db_session()
    try:
        booking = session.query(Booking).filter_by(id=booking_id).one()
        listing = session.query(Listing).filter_by(id=1).one()
        assert booking.status == "confirmed"
        assert booking.cancellation_policy_snapshot == policy_v1
        assert booking.cancellation_policy_version_snapshot == 4
        assert listing.cancellation_policy_version == 6
    finally:
        _close_test_db_session(session, dependency)

    host_dashboard = client.get("/host")
    assert policy_v1 in host_dashboard.text
    assert "Policy version 4" in host_dashboard.text

    client.post("/logout")
    _login(client, "guest@staylocal.test", "guest1234")
    guest_booking_page = client.get("/bookings")
    assert policy_v1 in guest_booking_page.text
    assert "Policy version 4" in guest_booking_page.text
    assert "acknowledged" in guest_booking_page.text

    client.post("/logout")
    registered = client.post(
        "/register",
        data={
            "full_name": "Other Guest",
            "email": "other.policy.guest@staylocal.test",
            "password": "password123",
            "role": "guest",
        },
        follow_redirects=False,
    )
    assert registered.status_code == 303
    guest_page = client.get("/bookings")
    assert policy_v1 not in guest_page.text
    assert "Updated after host acceptance." not in guest_page.text
    assert client.get(f"/bookings/{booking_id}/checkout").status_code == 404


def test_host_listing_upload_uses_cloudinary_photo_records(client: TestClient, monkeypatch):
    _login(client, "host@staylocal.test", "host1234")
    monkeypatch.setattr(
        host_routes,
        "upload_photo",
        lambda contents, filename: {
            "url": "https://res.cloudinary.com/demo/image/upload/room.jpg",
            "public_id": "stayjabalpur/listing-photos/room",
        },
    )

    response = client.post(
        "/host/listings/new",
        data={
            "title": "Cloudinary Test Stay",
            "description": "A test property",
            "address": "1 Test Street",
            "price_per_night": "100",
            "latitude": "23.2101",
            "longitude": "79.9901",
            "location_confirmed": "1",
        },
        files=[("photos", ("room.png", _valid_png_bytes(), "image/png"))],
        follow_redirects=False,
    )

    assert response.status_code == 303
    dashboard = client.get("/host")
    assert "https://res.cloudinary.com/demo/image/upload/room.jpg" in dashboard.text


@pytest.mark.parametrize(
    ("filename", "contents", "message"),
    [
        ("unsafe.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "SVG files are not accepted"),
        ("spoofed.jpg", _valid_png_bytes(), "does not match its file extension"),
        ("broken.png", b"\\x89PNG\\r\\n\\x1a\\nnot-an-image", "not a valid, readable image"),
    ],
)
def test_photo_upload_rejects_unsafe_or_invalid_image_content(client, monkeypatch, filename, contents, message):
    _login(client, "host@staylocal.test", "host1234")
    upload_calls = []
    monkeypatch.setattr(host_routes, "upload_photo", lambda *args: upload_calls.append(args))
    response = client.post(
        "/host/listings/new",
        data={
            "title": "Rejected Photo Stay",
            "description": "A test property",
            "address": "7 Test Avenue",
            "price_per_night": "100",
            "latitude": "23.2151",
            "longitude": "79.9951",
            "location_confirmed": "1",
        },
        files=[("photos", (filename, contents, "application/octet-stream"))],
    )
    assert response.status_code == 400
    assert message in response.text
    assert upload_calls == []


def test_photo_upload_enforces_listing_photo_count(client, monkeypatch):
    _login(client, "host@staylocal.test", "host1234")
    upload_calls = []
    monkeypatch.setattr(host_routes, "upload_photo", lambda *args: upload_calls.append(args))
    response = client.post(
        "/host/listings/new",
        data={
            "title": "Too Many Photos Stay",
            "description": "A test property",
            "address": "8 Test Avenue",
            "price_per_night": "100",
            "latitude": "23.2161",
            "longitude": "79.9961",
            "location_confirmed": "1",
        },
        files=[("photos", (f"room-{n}.png", _valid_png_bytes(), "image/png")) for n in range(6)],
    )
    assert response.status_code == 400
    assert "at most 5 photos" in response.text
    assert upload_calls == []


def test_partial_cloudinary_upload_failure_cleans_up_and_does_not_create_listing(client: TestClient, monkeypatch):
    _login(client, "host@staylocal.test", "host1234")
    uploaded_names = []
    deleted_ids = []

    def fake_upload(contents, filename):
        uploaded_names.append(filename)
        if filename == "bad.png":
            raise PhotoStorageError("Cloudinary could not store the photo.")
        return {"url": "https://res.cloudinary.com/demo/first.jpg", "public_id": "folder/first"}

    monkeypatch.setattr(host_routes, "upload_photo", fake_upload)
    monkeypatch.setattr(host_routes, "delete_cloudinary_photo", deleted_ids.append)

    response = client.post(
        "/host/listings/new",
        data={
            "title": "Should Not Be Saved",
            "description": "This transaction should roll back",
            "address": "2 Test Street",
            "price_per_night": "100",
            "latitude": "23.2111",
            "longitude": "79.9911",
            "location_confirmed": "1",
        },
        files=[
            ("photos", ("good.png", _valid_png_bytes(), "image/png")),
            ("photos", ("bad.png", _valid_png_bytes(), "image/png")),
        ],
        follow_redirects=False,
    )

    assert response.status_code == 503
    assert uploaded_names == ["good.png", "bad.png"]
    assert deleted_ids == ["folder/first"]
    assert "Should Not Be Saved" not in client.get("/host").text


def test_edit_cloudinary_upload_failure_preserves_existing_local_photo(client: TestClient, monkeypatch):
    _login(client, "host@staylocal.test", "host1234")
    monkeypatch.setattr(
        host_routes,
        "upload_photo",
        lambda contents, filename: (_ for _ in ()).throw(PhotoStorageError("Cloudinary is unavailable.")),
    )

    response = client.post(
        "/host/listings/1/edit",
        data={
            "title": "Should Not Replace Existing Title",
            "description": "Failed update",
            "address": "14 South Civil Lines",
            "price_per_night": "2499",
            "latitude": "23.1895",
            "longitude": "79.9804",
            "location_confirmed": "1",
        },
        files=[("photos", ("new.png", _valid_png_bytes(), "image/png"))],
        follow_redirects=False,
    )

    assert response.status_code == 503
    detail = client.get("/listings/1")
    assert "Sunlit Cedar Loft" in detail.text
    assert "/static/images/jabalpur/hero-bhedaghat.jpg" in detail.text


def test_database_commit_failure_cleans_up_new_cloudinary_assets(client: TestClient, monkeypatch):
    _login(client, "host@staylocal.test", "host1234")
    deleted_ids = []
    monkeypatch.setattr(
        host_routes,
        "upload_photo",
        lambda contents, filename: {"url": "https://res.cloudinary.com/demo/room.jpg", "public_id": "folder/room"},
    )
    monkeypatch.setattr(host_routes, "delete_cloudinary_photo", deleted_ids.append)
    original_commit = SQLAlchemySession.commit

    def fail_once(session):
        monkeypatch.setattr(SQLAlchemySession, "commit", original_commit)
        raise RuntimeError("simulated database commit failure")

    monkeypatch.setattr(SQLAlchemySession, "commit", fail_once)
    response = client.post(
        "/host/listings/new",
        data={
            "title": "Commit Failure Stay",
            "description": "This must not be committed",
            "address": "3 Test Street",
            "price_per_night": "100",
            "latitude": "23.2121",
            "longitude": "79.9921",
            "location_confirmed": "1",
        },
        files=[("photos", ("room.png", _valid_png_bytes(), "image/png"))],
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert deleted_ids == ["folder/room"]
    assert "Commit Failure Stay" not in client.get("/host").text


def test_removed_cloudinary_photo_is_deleted_only_after_database_commit(client: TestClient, monkeypatch):
    _login(client, "host@staylocal.test", "host1234")
    public_id = "stayjabalpur/listing-photos/removable"
    monkeypatch.setattr(
        host_routes,
        "upload_photo",
        lambda contents, filename: {
            "url": "https://res.cloudinary.com/demo/removable.jpg",
            "public_id": public_id,
        },
    )
    created = client.post(
        "/host/listings/new",
        data={
            "title": "Photo Removal Stay",
            "description": "A removable photo",
            "address": "4 Test Street",
            "price_per_night": "100",
            "latitude": "23.2131",
            "longitude": "79.9931",
            "location_confirmed": "1",
        },
        files=[("photos", ("room.png", _valid_png_bytes(), "image/png"))],
        follow_redirects=False,
    )
    assert created.status_code == 303

    dashboard = client.get("/host")
    listing_match = re.search(r'/host/listings/(\d+)/edit', dashboard.text)
    assert listing_match
    listing_id = listing_match.group(1)
    edit_page = client.get(f"/host/listings/{listing_id}/edit")
    photo_match = re.search(r'name="remove_photo_ids" value="(\d+)"', edit_page.text)
    assert photo_match
    photo_id = photo_match.group(1)
    deleted_ids = []

    def verify_deleted_from_database_before_cloudinary(public_id_to_delete):
        dependency = app.dependency_overrides[get_db]()
        db = next(dependency)
        try:
            assert db.query(host_routes.ListingPhoto).filter_by(public_id=public_id_to_delete).first() is None
        finally:
            db.close()
            try:
                next(dependency)
            except StopIteration:
                pass
        deleted_ids.append(public_id_to_delete)

    monkeypatch.setattr(host_routes, "delete_cloudinary_photo", verify_deleted_from_database_before_cloudinary)
    response = client.post(
        f"/host/listings/{listing_id}/edit",
        data={
            "title": "Photo Removal Stay",
            "description": "A removable photo",
            "address": "4 Test Street",
            "price_per_night": "100",
            "latitude": "23.2131",
            "longitude": "79.9931",
            "location_confirmed": "1",
            "remove_photo_ids": photo_id,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert deleted_ids == [public_id]


def test_public_search_map_uses_approximate_coords_and_omits_unconfirmed_legacy_listings(client: TestClient):
    session, dependency = _test_db_session()
    try:
        listing = session.query(Listing).filter_by(id=1).one()
        listing.location_confirmed = True
        listing.address = "14 South Civil Lines, Wright Town, Jabalpur"
        listing.title = "Cedar Loft at 14 South Civil Lines"
        listing.description += f" Exact street: 14 South Civil Lines. Coordinates: {listing.latitude}, {listing.longitude}."
        session.commit()
        exact_latitude = listing.latitude
        exact_longitude = listing.longitude
    finally:
        _close_test_db_session(session, dependency)

    response = client.get("/")
    assert response.status_code == 200
    assert "14 South Civil Lines" not in response.text
    assert f"{exact_latitude}, {exact_longitude}" not in response.text
    marker_script = re.search(r'<script type="application/json" id="search-map-listings">(.*?)</script>', response.text)
    assert marker_script
    markers = json.loads(marker_script.group(1))
    assert [item["id"] for item in markers] == [1]
    marker = markers[0]
    assert marker["latitude"] != exact_latitude
    assert marker["longitude"] != exact_longitude
    assert "address" not in marker
    assert f"{exact_latitude}" not in marker_script.group(1)
    assert f"{exact_longitude}" not in marker_script.group(1)


def test_detail_hides_exact_location_from_public_and_allows_owner(client: TestClient):
    session, dependency = _test_db_session()
    try:
        listing = session.query(Listing).filter_by(id=1).one()
        listing.location_confirmed = True
        listing.address = "14 South Civil Lines, Wright Town, Jabalpur"
        listing.title = "Cedar Loft at 14 South Civil Lines"
        listing.description += f" Exact street: 14 South Civil Lines. Coordinates: {listing.latitude}, {listing.longitude}."
        review = session.query(Review).filter_by(listing_id=listing.id).first()
        assert review is not None
        review.comment = f"The address is 14 South Civil Lines; coordinates {listing.latitude}, {listing.longitude}."
        session.commit()
        exact_latitude = listing.latitude
        exact_longitude = listing.longitude
        exact_address = listing.address
    finally:
        _close_test_db_session(session, dependency)

    public_response = client.get("/listings/1")
    assert public_response.status_code == 200
    assert exact_address not in public_response.text
    assert "14 South Civil Lines" not in public_response.text
    assert f"{exact_latitude}, {exact_longitude}" not in public_response.text
    assert "The address is 14 South Civil Lines" not in public_response.text
    assert f'data-lat="{exact_latitude}"' not in public_response.text
    assert f'data-lng="{exact_longitude}"' not in public_response.text
    assert '"streetAddress"' not in public_response.text
    assert 'data-marker-enabled="true"' in public_response.text
    assert "Approximate area" in public_response.text

    _login(client, "host@staylocal.test", "host1234")
    owner_response = client.get("/listings/1")
    assert exact_address in owner_response.text
    assert f'data-lat="{exact_latitude}"' in owner_response.text
    assert f'data-lng="{exact_longitude}"' in owner_response.text
    assert '"streetAddress"' in owner_response.text


def test_only_confirmed_guest_receives_exact_location(client: TestClient):
    session, dependency = _test_db_session()
    try:
        listing = session.query(Listing).filter_by(id=1).one()
        guest = session.query(User).filter_by(email="guest@staylocal.test").one()
        listing.location_confirmed = True
        listing.address = "14 South Civil Lines, Wright Town, Jabalpur"
        listing.description += f" Address: 14 South Civil Lines. Coordinates: {listing.latitude}, {listing.longitude}."
        # Remove the seeded completed stay so this guest starts unauthorized.
        session.query(Booking).filter_by(listing_id=listing.id, guest_id=guest.id).update({"status": "cancelled"})
        booking = Booking(
            listing_id=listing.id,
            guest_id=guest.id,
            check_in=date.today() + timedelta(days=20),
            check_out=date.today() + timedelta(days=22),
            num_guests=2,
            nights=2,
            nightly_rate_cents=listing.price_per_night_cents,
            subtotal_cents=listing.price_per_night_cents * 2,
            total_cents=listing.price_per_night_cents * 2,
            host_payout_cents=listing.price_per_night_cents * 2,
            payment_flow="legacy_checkout",
            status="pending_host",
        )
        session.add(booking)
        session.commit()
        exact_address = listing.address
        exact_latitude = listing.latitude
    finally:
        _close_test_db_session(session, dependency)

    _login(client, "guest@staylocal.test", "guest1234")
    pending_response = client.get("/listings/1")
    assert exact_address not in pending_response.text
    assert f'data-lat="{exact_latitude}"' not in pending_response.text

    session, dependency = _test_db_session()
    try:
        session.query(Booking).filter_by(listing_id=1).update({"status": "confirmed"})
        session.commit()
    finally:
        _close_test_db_session(session, dependency)

    confirmed_response = client.get("/listings/1")
    assert exact_address in confirmed_response.text
    assert f'data-lat="{exact_latitude}"' in confirmed_response.text


def test_host_must_confirm_a_real_location_before_listing_creation(client: TestClient):
    _login(client, "host@staylocal.test", "host1234")
    form = client.get("/host/listings/new")
    assert "data-location-picker" in form.text
    assert "Use my current location" in form.text
    assert 'name="location_confirmed"' in form.text

    base = {
        "title": "Location Confirmation Test",
        "description": "A test property",
        "address": "22 Example Avenue",
        "price_per_night": "100",
    }
    unconfirmed = client.post(
        "/host/listings/new",
        data={**base, "latitude": "23.25", "longitude": "80.01"},
    )
    assert unconfirmed.status_code == 400
    assert "Confirm that the address and map pin" in unconfirmed.text

    fallback = client.post(
        "/host/listings/new",
        data={
            **base,
            "latitude": "23.1815",
            "longitude": "79.9864",
            "location_confirmed": "1",
        },
    )
    assert fallback.status_code == 400
    assert "default map center" in fallback.text


def test_password_reset_email_code_resets_password_and_is_single_use(client: TestClient, monkeypatch):
    sent = {}

    def fake_send_email(to_email, subject, body):
        sent.update({"to": to_email, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(auth_routes, "send_email", fake_send_email)

    page = client.get("/login")
    assert page.status_code == 200
    assert 'href="/forgot-password"' in page.text

    response = client.post(
        "/forgot-password",
        data={"email": "guest@staylocal.test"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert "If an account exists for this email" in response.text
    assert sent["to"] == "guest@staylocal.test"
    assert "StayLocal password reset code" in sent["subject"]

    match = re.search(r"(?<!\d)(\d{8})(?!\d)", sent["body"])
    assert match, "email should contain an 8-digit one-time code"
    code = match.group(1)

    reset = client.post(
        "/reset-password",
        data={
            "email": "guest@staylocal.test",
            "code": code,
            "password": "new-password-456",
            "confirm_password": "new-password-456",
        },
        follow_redirects=False,
    )
    assert reset.status_code == 303
    assert reset.headers["location"] == "/login?password_reset=1"

    # The same one-time code cannot be reused after a successful reset.
    reused = client.post(
        "/reset-password",
        data={
            "email": "guest@staylocal.test",
            "code": code,
            "password": "another-password-789",
            "confirm_password": "another-password-789",
        },
        follow_redirects=False,
    )
    assert reused.status_code == 400
    _login(client, "guest@staylocal.test", "new-password-456")


def test_password_reset_does_not_reveal_unknown_email_accounts(client: TestClient, monkeypatch):
    sent = []
    monkeypatch.setattr(
        auth_routes,
        "send_email",
        lambda to_email, subject, body: sent.append(to_email) or True,
    )

    known = client.post("/forgot-password", data={"email": "guest@staylocal.test"})
    unknown = client.post("/forgot-password", data={"email": "not-registered@staylocal.test"})

    generic_message = "If an account exists for this email"
    assert known.status_code == 200
    assert unknown.status_code == 200
    assert generic_message in known.text
    assert generic_message in unknown.text
    assert sent == ["guest@staylocal.test"]


def test_password_reset_code_locks_after_five_incorrect_attempts(client: TestClient, monkeypatch):
    sent = {}

    def fake_send_email(to_email, subject, body):
        sent["body"] = body
        return True

    monkeypatch.setattr(auth_routes, "send_email", fake_send_email)
    client.post("/forgot-password", data={"email": "guest@staylocal.test"})
    actual_code = re.search(r"(?<!\d)(\d{8})(?!\d)", sent["body"]).group(1)
    wrong_code = "00000000" if actual_code != "00000000" else "11111111"

    for _ in range(5):
        response = client.post(
            "/reset-password",
            data={
                "email": "guest@staylocal.test",
                "code": wrong_code,
                "password": "new-password-456",
                "confirm_password": "new-password-456",
            },
            follow_redirects=False,
        )
        assert response.status_code == 400

    rejected = client.post(
        "/reset-password",
        data={
            "email": "guest@staylocal.test",
            "code": actual_code,
            "password": "new-password-456",
            "confirm_password": "new-password-456",
        },
        follow_redirects=False,
    )
    assert rejected.status_code == 400
    _login(client, "guest@staylocal.test", "guest1234")
