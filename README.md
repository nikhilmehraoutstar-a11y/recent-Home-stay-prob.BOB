# StayLocal — Short-Term Room & Hotel Rental Marketplace

A clean, modular, deployable marketplace web application for short-term rooms, homes, and boutique hotel rooms, built with **FastAPI**, **SQLAlchemy**, **Jinja2**, **Tailwind CSS**, and **Stripe**.

## Features

- **Guest Experience:** Search by location, check-in/check-out dates, guest count, and property type; view photos, amenities, map coordinates, local taxes/fee breakdown, and reviews; book and pay; receive confirmations; manage trips and leave reviews.
- **Host Experience:** Create and edit listings with photo uploads, pricing, cleaning fees, amenities, and Instant Book toggle; manage availability calendars (block/unblock dates); accept or decline booking requests; view earnings and booked nights.
- **Platform Essentials:** PBKDF2-HMAC-SHA256 authentication with signed HTTP-only session cookies, atomic double-booking prevention (`UNIQUE(listing_id, date)` in `blocked_dates` + overlap checks), Stripe Checkout + webhook support (with local test-mode fallback), guest-host messaging, and reviews.
- **Admin Dashboard:** Moderate listings (approve/suspend), manage user accounts, and view gross booking volume, platform fee revenue, and local taxes collected.

---

## Project Structure

```text
staylocal/
├── .env.example              # Environment & API key placeholders
├── config/city_config.json   # City currency, language, taxes, & STR rules
├── schema.sql                # Portable SQL schema reference
├── requirements.txt
├── app/
│   ├── main.py               # FastAPI entrypoint & static mount
│   ├── config.py             # .env + city_config.json loader
│   ├── database.py           # SQLAlchemy engine & session
│   ├── models.py             # ORM models
│   ├── auth.py               # Password hashing & session cookies
│   ├── seed.py               # Initial demo users, listings, & review
│   ├── services/             # Pricing/tax, availability, compliance, Stripe, SMTP
│   ├── routers/              # Guest, auth, host, bookings, messages, reviews, admin
│   ├── templates/            # Jinja2 HTML views
│   └── static/               # CSS, JS, and uploaded listing photos
└── tests/test_app.py         # End-to-end pytest suite
```

---

## Quick Start (Local Development)

```bash
cd staylocal
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** in your browser.

### Demo Accounts (automatically seeded on first run)
- **Guest:** `guest@staylocal.test` / `guest1234`
- **Host:** `host@staylocal.test` / `host1234`
- **Admin:** `admin@staylocal.test` / `admin1234`

### Run Tests
```bash
pytest -v
```

---

## Where to Supply Your API Keys & Configuration

Copy `.env.example` to `.env` and update:

1. **Security & Database (`.env`):**
   - `SECRET_KEY`: Set a long random string in production.
   - `DATABASE_URL`: Defaults to SQLite (`sqlite:///./staylocal.db`). For production, set a PostgreSQL URL (e.g. `postgresql+psycopg://user:pass@host:5432/staylocal` and add `psycopg[binary]` to `requirements.txt`).
2. **Stripe Payments (`.env`):**
   - `STRIPE_SECRET_KEY` (`sk_live_...` or `sk_test_...`)
   - `STRIPE_PUBLISHABLE_KEY` (`pk_live_...` or `pk_test_...`)
   - `STRIPE_WEBHOOK_SECRET` (`whsec_...` for `/webhooks/stripe`)
   - *Note:* When left as placeholders, the app runs in local test-payment mode so you can test end-to-end checkout without a Stripe account.
3. **Email / SMTP (`.env`):**
   - `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`
   - *Note:* When left as placeholders, booking emails are logged to the server console.
4. **Maps (`.env`):**
   - `MAPS_PROVIDER=google` enables Google Maps when `MAPS_API_KEY` is configured; OpenStreetMap is used as the interactive fallback when Google is unavailable.
   - `MAPS_API_KEY` is a browser key. Restrict it in Google Cloud Console to your local and production website referrers and only Maps JavaScript API, Places API (New), and Geocoding API. Do not use a server secret here.
   - Enable billing for the Google Cloud project. Create separate development and production keys where practical. The app does not need a Google key for the OpenStreetMap fallback or the Google Maps directions link.
   - A host must select and confirm the map pin before a listing is included in public search maps. Existing listings stay unconfirmed after migration until their host verifies the location. Public map pins are rounded to neighbourhood-scale coordinates; the street address and exact pin are returned only to the host and a guest with a confirmed or completed booking.
5. **Listing photo storage (`.env`):**
   - `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET` enable server-side photo uploads. Keep the API secret in your local `.env` or your hosting provider's secret settings; never commit it.
   - `CLOUDINARY_FOLDER` optionally selects the Cloudinary folder (defaults to `stay/listing-photos`).
   - If photo uploads are used, apply `migrations/001_add_listing_photo_public_id.sql` to the database before deploying the updated app. The migration only adds a nullable column and preserves existing rows. It is not run automatically by the app.
   - The location migration is applied with `.venv/bin/python -m migrations.runner`. It checks the current schema and can be run repeatedly on SQLite or PostgreSQL; existing rows are preserved and receive `location_confirmed=false` only when the column is first added. It is not run at app startup. Back up the target database and verify its URL before running this command. The SQL file documents the runner rather than being executed directly.

---

## Multi-city discovery and search

The header city picker is driven by one source of truth: distinct `Listing.city` values for active listings in the database. It always includes **All Cities**. A city appears automatically when its first listing is active; no separate header, search, or template list needs updating.

The selected city is kept in the `stay_city` first-party cookie and in the `city` query parameter. The homepage search applies that city to listing results. Choosing **All Cities** removes the city filter.

### Booking configuration boundary

The current `config/city_config.json` contains one city's currency, tax, map-centre, and regulatory settings (Jabalpur). To avoid applying Jabalpur's tax and local rules to another city, new-city listings are searchable and viewable, but new booking requests are disabled outside the configured city. Do not enable bookings for another city until pricing, currency, map defaults, taxes/fees, and local rental requirements are represented as city-specific configuration and covered by tests.

## City, Currency, Tax & Local Regulation Configuration

Edit `config/city_config.json` to match your city:

- `city_name`, `country_code`, `currency`, `currency_symbol`, `language` (`en` or `es` built-in; extend `TRANSLATIONS` in `app/config.py` for more languages).
- `tax_rules`: `transient_occupancy_tax_rate`, `sales_or_vat_rate`, `platform_service_fee_rate`, `host_commission_rate`, `apply_tax_to_cleaning_fee`.
- `regulations`:
  - `require_str_permit`: Require hosts to enter a local permit/registration number.
  - `max_nights_per_year`: Optional annual night cap per listing (set `null` to disable).
  - `max_guests_per_bedroom`: Optional occupancy cap (set `null` to disable).
  - `min_stay_nights` / `max_stay_nights`: Stay length limits.
  - `require_admin_listing_approval`: Set `true` if new listings must be approved by an admin before going live.

### Important Legal & Compliance Notice
Short-term rental laws, hotel/lodging taxes, zoning rules, fire/safety inspections, and permit requirements vary significantly by municipality and change frequently. This software provides **configurable fields and checks** (such as permit number collection, tax rate calculation, and optional night/occupancy caps), **not legal advice or guaranteed compliance**. Before launching, verify your city's exact requirements with your local municipality, tax authority, and legal counsel, including:
- Whether non-owner-occupied STRs or specific property types are permitted in your zone
- Required business licenses, STR permits, and safety/insurance disclosures
- Whether the marketplace itself (as a platform) is required to collect and remit lodging/occupancy taxes directly or whether hosts remit them
- Consumer protection, privacy (GDPR/CCPA), and payment/KYC (e.g., Stripe Connect) obligations

---

## Deploying to Production

### 1. Required Production Services
- **Database:** PostgreSQL (SQLite is for local development only; PaaS containers have ephemeral disks). `DATABASE_URL` automatically normalizes `postgres://` and `postgresql://` to `postgresql+psycopg://`.
- **File Storage for Listing Photos:** New host uploads are stored in Cloudinary when the `CLOUDINARY_*` settings are configured. Uploads accept up to five decoded JPG, PNG, WebP, or GIF images, each up to 8 MB; SVG is rejected and image metadata is removed before upload. Existing photo URLs continue to work.
- **Payments:** Stripe (`STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_WEBHOOK_SECRET` pointing to `https://yourdomain.com/webhooks/stripe`).
- **Email:** Configure SMTP credentials (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`) to deliver notifications. When SMTP is unconfigured or fails, the app reports that delivery did not occur and does not log message bodies or recipient details.

### Safe database migration management

The migration manager is separate from application configuration. It does not load `.env` or use the application's `DATABASE_URL`. It prompts for the database URL with hidden input; never put a URL or password in a command, shell history, ticket, or log.

1. First verify the target database name, hostname, and port in the database provider's dashboard. Use those exact values in `--expected-database`, `--expected-host`, and `--expected-port`. For local SQLite only, use the expected host `local` and port `0`; SQLite is refused when `--environment production` is selected.
2. Inspect without making changes:

   ```text
   python -m migrations.manage status --environment production --expected-database DB_NAME --expected-host DB_HOST --expected-port DB_PORT
   python -m migrations.manage plan --environment production --expected-database DB_NAME --expected-host DB_HOST --expected-port DB_PORT
   ```

   Each command asks for the URL using hidden input, verifies the supplied target against the connection, and asks you to type the expected target. `status` and `plan` do not create the migration-history table or change application schema.
3. If a database has no migration history, `status` compares the full known effects for migrations 001–006. It labels each migration applied-untracked, pending, or ambiguous. It never guesses from one table/column. If any required effect is partial, has an unexpected definition, or cannot be verified, stop and inspect the schema manually. Do not baseline or apply an ambiguous migration.
4. To adopt already-present migrations, select only identifiers shown as `applied-untracked`, review the displayed evidence, then complete the second confirmation with the exact database target and selected IDs:

   ```text
   python -m migrations.manage baseline --environment production --expected-database DB_NAME --expected-host DB_HOST --expected-port DB_PORT --migrations 001,002
   ```

   Baseline records checksums and an applied timestamp only; it does not run migration SQL. Baseline writes occur only after explicit selection and confirmation. The history table is not silently overwritten.
5. To apply migrations, select only clearly pending IDs, in order, after reviewing `plan`. The manager verifies the target again, requires a second exact confirmation, and commits each migration's schema changes and history row together where the database supports transactional DDL:

   ```text
   python -m migrations.manage apply --environment production --expected-database DB_NAME --expected-host DB_HOST --expected-port DB_PORT --migrations 001,002
   ```

   PostgreSQL operations use an advisory lock. Local file-based SQLite operations use a process lock. Existing history checksums are verified; changed migration artifacts stop execution.
6. Migration 001 is executed by the manager from its SQL artifact (with a dialect-aware SQLite path). Migrations 002–006 call their tested helper functions on the manager's explicitly verified connection. Do not use `python -m migrations.runner` for production migrations; that legacy runner uses the application's configured engine.
7. After an error, do not rerun blindly. Check `status`, inspect the target schema and history row, and preserve logs that contain no connection URL. If a migration is ambiguous or incomplete, restore only into an isolated database from a verified backup, investigate there, and prepare a reviewed forward repair migration. Never drop or reset production data as recovery.

The manager has not been run against production. A successful local test does not establish production migration status or readiness.

### 2. Security & Secrets Checklist
- **Never commit `.env` or `staylocal.db`** (both are in `.gitignore`).
- Set `ENVIRONMENT=production` and `SEED_DEMO_DATA=false` (the app refuses to start in production if `SECRET_KEY` is left as the dev default or placeholder, and will not seed demo passwords).
- Set `BASE_URL=https://yourdomain.com` so Stripe Checkout redirects back to your live domain.
- **Create your first production admin user** once deployed by registering normally at `/register` and promoting that user in PostgreSQL (`UPDATE users SET role = 'admin' WHERE email = 'you@yourdomain.com';`), or via a one-off Python shell.

### 3. Deploy Options

#### Option A: Render (1-Click Blueprint via `render.yaml`)
1. Push `staylocal/` to a GitHub repository.
2. In Render Dashboard, click **New → Blueprint** and select your repo. `render.yaml` provisions the web service + a managed PostgreSQL database (`staylocal-db`) and sets `/health` as the health check.
3. Fill in `BASE_URL`, `STRIPE_*`, and `SMTP_*` environment variables in Render.
4. Set `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET` as secret environment variables in Render. The Render blueprint declares these values as dashboard-supplied secrets.

#### Option B: Railway / Heroku (`Procfile`)
1. Connect your GitHub repo and add a PostgreSQL plugin.
2. Set `ENVIRONMENT=production`, `SEED_DEMO_DATA=false`, `SECRET_KEY`, `BASE_URL`, and `STRIPE_*`.
3. `Procfile` runs: `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`.

#### Option C: Docker (`Dockerfile`)
```bash
docker build -t staylocal .
docker run -d -p 8000:8000 \
  -e ENVIRONMENT=production \
  -e SEED_DEMO_DATA=false \
  -e SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')" \
  -e DATABASE_URL="postgresql+psycopg://user:pass@db-host:5432/staylocal" \
  -e BASE_URL="https://yourdomain.com" \
  staylocal
```

#### Option D: Linux VPS (with Nginx/Caddy TLS)
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --proxy-headers --forwarded-allow-ips='*'
```
