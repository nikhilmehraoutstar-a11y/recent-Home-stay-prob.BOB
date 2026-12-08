-- Migration 006: make the PostgreSQL default independent of the session timezone.
-- Use apply_payment_event_utc_default_migration(engine) with an explicitly
-- constructed engine for the intended database. Do not use the application
-- runner CLI here: it targets the application's configured database.
-- PostgreSQL stores this expression as a UTC wall-time TIMESTAMP WITHOUT TIME ZONE.
-- SQLite already evaluates CURRENT_TIMESTAMP in UTC, so its runner path is a no-op.
-- Existing event timestamps are not changed.
BEGIN;

ALTER TABLE booking_payment_events
    ALTER COLUMN created_at SET DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC');

COMMIT;
