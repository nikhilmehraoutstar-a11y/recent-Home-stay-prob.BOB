-- Add Cloudinary's stable asset identifier while preserving every existing photo row.
-- Safe to run more than once on PostgreSQL; this file is intentionally not run by app startup.
BEGIN;

ALTER TABLE listing_photos
    ADD COLUMN IF NOT EXISTS public_id VARCHAR(255);

COMMIT;
