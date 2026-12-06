from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.seed import seed_initial_data


@pytest.fixture()
def client(tmp_path):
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
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str):
    resp = client.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert resp.status_code == 303


def test_home_and_search(client: TestClient):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert "STAY IN JABALPUR" in resp.text
    assert "sj-editorial" in resp.text
    assert "data-scroll-reveal" in resp.text
    assert "sj-modal" in resp.text
    assert "Sunlit Cedar Loft" in resp.text

    for asset in (
        "/static/css/app.css",
        "/static/js/app.js",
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
    assert "Hosted by Maya Lin" in detail.text
    assert "LodgingBusiness" in detail.text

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
    checkout_url = resp.headers["location"]
    assert "/checkout" in checkout_url
    booking_id = int(checkout_url.split("/")[2])

    # Complete mock payment
    pay_resp = client.post(f"/bookings/{booking_id}/mock-pay", follow_redirects=False)
    assert pay_resp.status_code == 303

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

    overlap_ci = (date.today() + timedelta(days=11)).isoformat()
    overlap_co = (date.today() + timedelta(days=14)).isoformat()
    conflict = client.post(
        "/listings/1/book",
        data={"check_in": overlap_ci, "check_out": overlap_co, "num_guests": 1},
        follow_redirects=True,
    )
    assert conflict.status_code == 200
    assert "no longer available" in conflict.text


def test_host_listing_compliance_and_booking_decision(client: TestClient):
    _login(client, "host@staylocal.test", "host1234")

    dash = client.get("/host")
    assert dash.status_code == 200
    assert "Host Dashboard" in dash.text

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
        },
        follow_redirects=False,
    )
    assert ok_resp.status_code == 303


def test_messaging_review_and_admin(client: TestClient):
    _login(client, "guest@staylocal.test", "guest1234")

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
