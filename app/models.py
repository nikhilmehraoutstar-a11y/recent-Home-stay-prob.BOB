import json
from datetime import date, datetime, timezone
from typing import List

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base


def utc_now_naive() -> datetime:
    """Return UTC wall time for columns stored without timezone metadata."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    full_name = Column(String(120), nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default="guest")  # guest | host | admin
    phone = Column(String(40), default="")
    bio = Column(Text, default="")
    is_active = Column(Boolean, nullable=False, default=True)
    is_verified = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    listings = relationship("Listing", back_populates="host", cascade="all, delete-orphan")
    bookings = relationship("Booking", back_populates="guest", cascade="all, delete-orphan")
    reviews = relationship("Review", back_populates="author", cascade="all, delete-orphan")


class PasswordResetCode(Base):
    __tablename__ = "password_reset_codes"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    failed_attempts = Column(Integer, nullable=False, default=0)
    consumed_at = Column(DateTime, nullable=True, index=True)


class Listing(Base):
    __tablename__ = "listings"

    id = Column(Integer, primary_key=True, index=True)
    host_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(180), nullable=False)
    description = Column(Text, nullable=False)
    property_type = Column(String(40), nullable=False, default="entire_place")
    address = Column(String(255), nullable=False)
    neighborhood = Column(String(120), nullable=False, default="")
    city = Column(String(120), nullable=False, index=True)
    latitude = Column(Float, nullable=False, default=0.0)
    longitude = Column(Float, nullable=False, default=0.0)
    # Existing listings remain unconfirmed until their host verifies the map pin.
    location_confirmed = Column(Boolean, nullable=False, default=False)
    max_guests = Column(Integer, nullable=False, default=2)
    bedrooms = Column(Integer, nullable=False, default=1)
    beds = Column(Integer, nullable=False, default=1)
    bathrooms = Column(Float, nullable=False, default=1.0)
    price_per_night_cents = Column(Integer, nullable=False)
    cleaning_fee_cents = Column(Integer, nullable=False, default=0)
    amenities = Column(Text, nullable=False, default="[]")
    str_permit_number = Column(String(100), nullable=False, default="")
    cancellation_policy_text = Column(Text, nullable=True)
    cancellation_policy_version = Column(Integer, nullable=False, default=0, server_default="0")
    cancellation_policy_updated_at = Column(DateTime, nullable=True)
    instant_book = Column(Boolean, nullable=False, default=False)
    status = Column(String(20), nullable=False, default="active", index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    host = relationship("User", back_populates="listings")
    photos = relationship(
        "ListingPhoto",
        back_populates="listing",
        cascade="all, delete-orphan",
        order_by="ListingPhoto.sort_order",
    )
    bookings = relationship("Booking", back_populates="listing", cascade="all, delete-orphan")
    blocked_dates = relationship("BlockedDate", back_populates="listing", cascade="all, delete-orphan")
    reviews = relationship(
        "Review",
        back_populates="listing",
        cascade="all, delete-orphan",
        order_by="Review.created_at.desc()",
    )

    @property
    def amenities_list(self) -> List[str]:
        try:
            data = json.loads(self.amenities or "[]")
            return data if isinstance(data, list) else []
        except Exception:
            return []

    @property
    def primary_photo_url(self) -> str:
        if self.photos:
            return self.photos[0].url
        return "/static/images/stay-placeholder.svg"

    @property
    def average_rating(self) -> float:
        if not self.reviews:
            return 0.0
        return round(sum(r.rating for r in self.reviews) / len(self.reviews), 2)


class ListingPhoto(Base):
    __tablename__ = "listing_photos"

    id = Column(Integer, primary_key=True, index=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    # Nullable so existing local/static photo rows remain valid after migration.
    public_id = Column(String(255), nullable=True)
    caption = Column(String(200), default="")
    sort_order = Column(Integer, nullable=False, default=0)

    listing = relationship("Listing", back_populates="photos")


class Booking(Base):
    __tablename__ = "bookings"

    id = Column(Integer, primary_key=True, index=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    guest_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    check_in = Column(Date, nullable=False, index=True)
    check_out = Column(Date, nullable=False, index=True)
    num_guests = Column(Integer, nullable=False)
    nights = Column(Integer, nullable=False)
    nightly_rate_cents = Column(Integer, nullable=False)
    subtotal_cents = Column(Integer, nullable=False)
    cleaning_fee_cents = Column(Integer, nullable=False, default=0)
    service_fee_cents = Column(Integer, nullable=False, default=0)
    tax_cents = Column(Integer, nullable=False, default=0)
    total_cents = Column(Integer, nullable=False)
    host_payout_cents = Column(Integer, nullable=False)
    currency = Column(String(10), nullable=False, default="USD")
    # `payment_flow` keeps historical Stripe/mock bookings separate from new
    # direct-to-host bookings. The server default conservatively tags rows
    # created outside the current application as legacy.
    payment_flow = Column(String(20), nullable=False, default="host_direct", server_default="legacy_checkout", index=True)
    status = Column(String(30), nullable=False, default="requested", index=True)
    payment_status = Column(String(40), nullable=False, default="not_due")
    stripe_session_id = Column(String(255), default="")
    stripe_payment_intent_id = Column(String(255), default="")
    request_expires_at = Column(DateTime, nullable=True, index=True)
    cancelled_at = Column(DateTime, nullable=True)
    expired_at = Column(DateTime, nullable=True)
    cancelled_by = Column(String(20), nullable=True)  # guest | host | system
    cancellation_reason = Column(String(40), nullable=True)  # controlled code, optional
    completed_at = Column(DateTime, nullable=True)
    cancellation_policy_snapshot = Column(Text, nullable=True)
    cancellation_policy_version_snapshot = Column(Integer, nullable=True)
    cancellation_policy_accepted_at = Column(DateTime, nullable=True)
    guest_note = Column(Text, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    listing = relationship("Listing", back_populates="bookings")
    guest = relationship("User", back_populates="bookings")
    review = relationship("Review", back_populates="booking", uselist=False)
    blocked_dates = relationship("BlockedDate", back_populates="booking", cascade="all, delete-orphan")
    payment_events = relationship(
        "BookingPaymentEvent",
        back_populates="booking",
        cascade="all, delete-orphan",
        order_by="BookingPaymentEvent.created_at",
    )


class BookingPaymentEvent(Base):
    __tablename__ = "booking_payment_events"
    __table_args__ = (
        UniqueConstraint("booking_id", "event_type", name="uq_booking_payment_event_type"),
        CheckConstraint("amount_cents > 0", name="ck_booking_payment_event_positive_amount"),
    )

    id = Column(Integer, primary_key=True, index=True)
    booking_id = Column(Integer, ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(40), nullable=False)  # host_reported_receipt | host_reported_refund
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_cents = Column(Integer, nullable=False)
    currency = Column(String(10), nullable=False)
    method = Column(String(30), nullable=False)  # constrained by application to safe method labels
    # These timestamps are UTC wall time in TIMESTAMP WITHOUT TIME ZONE columns.
    created_at = Column(DateTime, nullable=False, default=utc_now_naive)

    booking = relationship("Booking", back_populates="payment_events")
    actor = relationship("User")


class BlockedDate(Base):
    __tablename__ = "blocked_dates"
    __table_args__ = (UniqueConstraint("listing_id", "date", name="uq_listing_date"),)

    id = Column(Integer, primary_key=True, index=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    reason = Column(String(30), nullable=False, default="host_blocked")  # host_blocked | booked
    booking_id = Column(Integer, ForeignKey("bookings.id", ondelete="CASCADE"), nullable=True)

    listing = relationship("Listing", back_populates="blocked_dates")
    booking = relationship("Booking", back_populates="blocked_dates")


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (CheckConstraint("rating >= 1 AND rating <= 5", name="ck_review_rating"),)

    id = Column(Integer, primary_key=True, index=True)
    booking_id = Column(Integer, ForeignKey("bookings.id", ondelete="CASCADE"), unique=True, nullable=False)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    rating = Column(Integer, nullable=False)
    comment = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    booking = relationship("Booking", back_populates="review")
    listing = relationship("Listing", back_populates="reviews")
    author = relationship("User", back_populates="reviews")


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="SET NULL"), nullable=True)
    booking_id = Column(Integer, ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True)
    sender_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recipient_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    body = Column(Text, nullable=False)
    is_read = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    sender = relationship("User", foreign_keys=[sender_id])
    recipient = relationship("User", foreign_keys=[recipient_id])
    listing = relationship("Listing")
