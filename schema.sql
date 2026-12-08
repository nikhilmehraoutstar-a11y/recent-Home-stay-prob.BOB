-- StayLocal Portable Database Schema (SQLite & PostgreSQL compatible reference)

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email VARCHAR(255) NOT NULL UNIQUE,
    full_name VARCHAR(120) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'guest', -- 'guest', 'host', 'admin'
    phone VARCHAR(40) DEFAULT '',
    bio TEXT DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT 1,
    is_verified BOOLEAN NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(180) NOT NULL,
    description TEXT NOT NULL,
    property_type VARCHAR(40) NOT NULL DEFAULT 'entire_place', -- 'entire_place', 'private_room', 'hotel_room', 'guesthouse'
    address VARCHAR(255) NOT NULL,
    neighborhood VARCHAR(120) NOT NULL DEFAULT '',
    city VARCHAR(120) NOT NULL,
    latitude REAL NOT NULL DEFAULT 0.0,
    longitude REAL NOT NULL DEFAULT 0.0,
    location_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    max_guests INTEGER NOT NULL DEFAULT 2,
    bedrooms INTEGER NOT NULL DEFAULT 1,
    beds INTEGER NOT NULL DEFAULT 1,
    bathrooms REAL NOT NULL DEFAULT 1.0,
    price_per_night_cents INTEGER NOT NULL,
    cleaning_fee_cents INTEGER NOT NULL DEFAULT 0,
    amenities TEXT NOT NULL DEFAULT '[]', -- JSON array of amenity strings
    str_permit_number VARCHAR(100) NOT NULL DEFAULT '',
    cancellation_policy_text TEXT,
    cancellation_policy_version INTEGER NOT NULL DEFAULT 0,
    cancellation_policy_updated_at TIMESTAMP,
    instant_book BOOLEAN NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'active', -- 'draft', 'pending', 'active', 'suspended'
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS listing_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    url VARCHAR(500) NOT NULL,
    public_id VARCHAR(255),
    caption VARCHAR(200) DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    guest_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    check_in DATE NOT NULL,
    check_out DATE NOT NULL,
    num_guests INTEGER NOT NULL,
    nights INTEGER NOT NULL,
    nightly_rate_cents INTEGER NOT NULL,
    subtotal_cents INTEGER NOT NULL,
    cleaning_fee_cents INTEGER NOT NULL DEFAULT 0,
    service_fee_cents INTEGER NOT NULL DEFAULT 0,
    tax_cents INTEGER NOT NULL DEFAULT 0,
    total_cents INTEGER NOT NULL,
    host_payout_cents INTEGER NOT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'USD',
    payment_flow VARCHAR(20) NOT NULL DEFAULT 'legacy_checkout',
    status VARCHAR(30) NOT NULL DEFAULT 'requested', -- direct states plus retained legacy values
    payment_status VARCHAR(40) NOT NULL DEFAULT 'not_due', -- direct states plus historical Stripe/mock states
    stripe_session_id VARCHAR(255) DEFAULT '',
    stripe_payment_intent_id VARCHAR(255) DEFAULT '',
    request_expires_at TIMESTAMP,
    cancelled_at TIMESTAMP,
    expired_at TIMESTAMP,
    cancelled_by VARCHAR(20),
    cancellation_reason VARCHAR(40),
    completed_at TIMESTAMP,
    cancellation_policy_snapshot TEXT,
    cancellation_policy_version_snapshot INTEGER,
    cancellation_policy_accepted_at TIMESTAMP,
    guest_note TEXT DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS booking_payment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    event_type VARCHAR(40) NOT NULL,
    actor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    currency VARCHAR(10) NOT NULL,
    method VARCHAR(30) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (booking_id, event_type)
);

CREATE TABLE IF NOT EXISTS blocked_dates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    date DATE NOT NULL,
    reason VARCHAR(30) NOT NULL DEFAULT 'host_blocked', -- 'host_blocked', 'booked'
    booking_id INTEGER REFERENCES bookings(id) ON DELETE CASCADE,
    UNIQUE (listing_id, date)
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id) ON DELETE CASCADE,
    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK (rating >= 1 AND rating <= 5),
    comment TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER REFERENCES listings(id) ON DELETE SET NULL,
    booking_id INTEGER REFERENCES bookings(id) ON DELETE SET NULL,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
