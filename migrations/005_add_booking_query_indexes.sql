-- Migration 005: indexes used by booking flow and expiration queries.
-- Apply with apply_booking_query_indexes_migration(engine), using an explicitly
-- constructed engine for the intended database. Do not use the application
-- runner CLI here: it targets the application's configured database.
-- These statements are also safe to rerun on either supported database.
BEGIN;

CREATE INDEX IF NOT EXISTS ix_bookings_payment_flow
    ON bookings (payment_flow);

CREATE INDEX IF NOT EXISTS ix_bookings_request_expires_at
    ON bookings (request_expires_at);

COMMIT;
