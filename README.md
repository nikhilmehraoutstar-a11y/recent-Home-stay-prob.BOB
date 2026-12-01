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
   - `MAPS_PROVIDER` (defaults to `openstreetmap` with direct OpenStreetMap links, requiring no API key)
   - `MAPS_API_KEY` (supply if you integrate Google Maps or Mapbox embeds).

---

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
- **File Storage for Listing Photos:** By default, uploads are saved to `app/static/uploads/`. On platforms with ephemeral disks (Render, Railway, Fly), either mount a persistent disk and set `UPLOAD_DIR=/var/data/uploads`, or extend `app/routers/host.py` to upload to S3 / Cloudflare R2.
- **Payments:** Stripe (`STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_WEBHOOK_SECRET` pointing to `https://yourdomain.com/webhooks/stripe`).
- **Email (optional for launch, recommended):** SMTP credentials (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`).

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
4. *(Recommended)* Attach a Render Persistent Disk mounted at `/var/data/uploads` and set `UPLOAD_DIR=/var/data/uploads`.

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
