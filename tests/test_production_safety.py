import asyncio
from io import BytesIO
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PIL import Image, PngImagePlugin
from sqlalchemy import create_engine, inspect, text

from app.config import Settings
from app.database import create_database_engine
from app.middleware import UploadRequestSizeLimitMiddleware
from app.models import BookingPaymentEvent, utc_now_naive
from app.services import email_service
from app.services.photo_validation import validate_photo
from migrations import runner
from migrations import manage as migration_manager
from migrations.runner import (
    apply_cancellation_policy_migration,
    apply_booking_query_indexes_migration,
    apply_direct_host_booking_migration,
    apply_location_confirmation_migration,
    apply_payment_event_utc_default_migration,
)


def test_production_settings_reject_sqlite_database_url():
    with pytest.raises(RuntimeError, match="DATABASE_URL must use PostgreSQL"):
        Settings(environment="production", secret_key="test-only-secret-value",
                 database_url="sqlite:///:memory:", seed_demo_data=False)


@pytest.mark.parametrize("database_url", ["sqlite:///:memory:", "sqlite:///test.db"])
def test_nonproduction_settings_keep_sqlite_support(database_url):
    settings = Settings(environment="test", secret_key="test-only-secret-value",
                         database_url=database_url, seed_demo_data=False)
    assert settings.database_url == database_url


def test_production_settings_force_demo_seeding_off():
    settings = Settings(
        environment="production",
        secret_key="test-only-secret-value",
        database_url="postgresql+psycopg://user:password@example.invalid/testdb",
        seed_demo_data=True,
    )
    assert settings.seed_demo_data is False


def test_database_engine_uses_pre_ping_for_postgresql_and_keeps_sqlite_options():
    postgres_engine = create_database_engine("postgresql+psycopg://user:password@example.invalid/testdb")
    sqlite_engine = create_database_engine("sqlite:///:memory:")
    try:
        assert postgres_engine.pool._pre_ping is True
        assert sqlite_engine.pool._pre_ping is False
        assert sqlite_engine.dialect.name == "sqlite"
    finally:
        postgres_engine.dispose()
        sqlite_engine.dispose()


def test_migration_manager_status_is_read_only_without_history(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration-status.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE listings (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE bookings (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE listing_photos (id INTEGER PRIMARY KEY)"))
        rows, has_history = migration_manager.status_rows(connection)
        assert not has_history
        states = {row["id"]: row["state"] for row in rows}
        assert states["001"] == "pending"
        assert states["002"] == "pending"
        assert states["004"] == "pending"
        assert states["005"] == "pending"
        assert states["003"] == "ambiguous"  # users prerequisite is absent
        assert states["006"] == "ambiguous"  # event table prerequisite is absent
        assert not inspect(connection).has_table("schema_migrations")
    engine.dispose()


def test_migration_manager_marks_partial_effect_ambiguous(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration-ambiguous.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE listing_photos (id INTEGER PRIMARY KEY, public_id TEXT)"
        ))
        rows, _ = migration_manager.inspect_migrations(connection)
    state = next(row["state"] for row in rows if row["id"] == "001")
    assert state == "ambiguous"
    engine.dispose()


def test_migration_default_comparison_accepts_postgres_type_cast_without_weakening_value_check():
    assert migration_manager._default_is({"default": "'legacy_checkout'::character varying"}, "legacy_checkout")
    assert not migration_manager._default_is({"default": "'host_direct'::character varying"}, "legacy_checkout")


def test_migration_manager_rejects_sqlite_production_target(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'local.db'}", future=True)
    with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="not permitted for production"):
            migration_manager.verify_target(
                connection, engine.url, "local.db", "local", 0, "production"
            )
    engine.dispose()


def test_migration_manager_applies_and_records_001_atomically_on_isolated_sqlite(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration-apply.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE listing_photos (id INTEGER PRIMARY KEY, url VARCHAR(500) NOT NULL)"
        ))
        connection.execute(text("INSERT INTO listing_photos (id, url) VALUES (1, '/photo.jpg')"))
    with engine.connect() as connection:
        migration_manager.apply_selected(engine, connection, ["001"])
        columns = {item["name"]: item for item in inspect(connection).get_columns("listing_photos")}
        row = connection.execute(text("SELECT id, url, public_id FROM listing_photos WHERE id=1")).one()
        record = connection.execute(text(
            "SELECT migration_id, checksum, execution_status FROM schema_migrations"
        )).one()
    assert columns["public_id"]["type"].length == 255
    assert columns["public_id"]["nullable"] is True
    assert row == (1, "/photo.jpg", None)
    assert record[0] == "001"
    assert len(record[1]) == 64
    assert record[2] == "applied"
    engine.dispose()


def test_migration_manager_applies_ordered_batch_on_isolated_sqlite(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration-batch.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        connection.execute(text(
            "CREATE TABLE listings (id INTEGER PRIMARY KEY, title VARCHAR(100) NOT NULL)"
        ))
        connection.execute(text(
            "CREATE TABLE listing_photos (id INTEGER PRIMARY KEY, listing_id INTEGER, url VARCHAR(500) NOT NULL)"
        ))
        connection.execute(text(
            "CREATE TABLE bookings (id INTEGER PRIMARY KEY, payment_status VARCHAR(20) NOT NULL)"
        ))
    with engine.connect() as connection:
        # 001 and 002 can be planned together on the legacy fixture; later
        # migrations remain ambiguous until these prerequisites are applied.
        selected = list(migration_manager.MIGRATIONS[:2])
        migration_manager.apply_selected(engine, connection, selected)
        rows, has_history = migration_manager.status_rows(connection)
        assert has_history
        assert [row["state"] for row in rows[:2]] == ["applied"] * 2
        assert [row["state"] for row in rows[2:]] == ["pending"] * 4
        records = connection.execute(text(
            "SELECT migration_id, execution_status FROM schema_migrations ORDER BY migration_id"
        )).all()
        assert records == [(mid, "applied") for mid in selected]
    engine.dispose()


def test_postgres_001_parser_ignores_semicolons_in_sql_comments():
    statements = []

    class Connection:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, statement):
            statements.append(str(statement))

    migration_manager._apply_001(Connection())
    assert len(statements) == 1
    assert "ADD COLUMN IF NOT EXISTS public_id VARCHAR(255)" in statements[0]


def test_migration_manager_baselines_only_explicit_verified_migration(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration-baseline.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE listing_photos (id INTEGER PRIMARY KEY, url VARCHAR(500) NOT NULL, public_id VARCHAR(255))"
        ))
        connection.execute(text("INSERT INTO listing_photos (id, url, public_id) VALUES (1, '/photo.jpg', 'asset')"))
    with engine.connect() as connection:
        migration_manager.baseline_selected(connection, ["001"])
        row = connection.execute(text("SELECT migration_id, execution_status FROM schema_migrations")).one()
        photo = connection.execute(text("SELECT id, url, public_id FROM listing_photos WHERE id=1")).one()
    assert row == ("001", "applied")
    assert photo == (1, "/photo.jpg", "asset")
    engine.dispose()


def test_migration_manager_does_not_create_history_for_ambiguous_baseline(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration-baseline-ambiguous.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE listing_photos (id INTEGER PRIMARY KEY, public_id VARCHAR(80))"
        ))
    with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="state is ambiguous"):
            migration_manager.baseline_selected(connection, ["001"])
        assert not inspect(connection).has_table("schema_migrations")
    engine.dispose()


def test_location_migration_adds_column_to_fresh_sqlite_and_is_rerunnable(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE listings (id INTEGER PRIMARY KEY, title VARCHAR(100) NOT NULL)"))
        connection.execute(text("INSERT INTO listings (id, title) VALUES (1, 'Existing stay')"))

    assert apply_location_confirmation_migration(engine) is True
    assert apply_location_confirmation_migration(engine) is False
    with engine.connect() as connection:
        row = connection.execute(text("SELECT id, title, location_confirmed FROM listings WHERE id = 1")).one()
    assert row == (1, "Existing stay", 0)
    engine.dispose()


def test_location_migration_preserves_already_migrated_sqlite_values(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'already-migrated.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE listings (id INTEGER PRIMARY KEY, title VARCHAR(100) NOT NULL, "
            "location_confirmed BOOLEAN NOT NULL DEFAULT FALSE)"
        ))
        connection.execute(text("INSERT INTO listings (id, title, location_confirmed) VALUES (1, 'Verified', TRUE)"))

    assert apply_location_confirmation_migration(engine) is False
    with engine.connect() as connection:
        row = connection.execute(text("SELECT id, title, location_confirmed FROM listings WHERE id = 1")).one()
    assert row == (1, "Verified", 1)
    engine.dispose()


def test_location_migration_uses_postgres_idempotent_ddl(monkeypatch):
    statements = []

    class Connection:
        def execute(self, statement):
            statements.append(str(statement))

    class Transaction(AbstractContextManager):
        def __enter__(self):
            return Connection()

        def __exit__(self, *args):
            return False

    class PostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def begin(self):
            return Transaction()

    monkeypatch.setattr(runner, "inspect", lambda connection: SimpleNamespace(
        get_columns=lambda table: [{"name": "id"}]
    ))

    assert apply_location_confirmation_migration(PostgresEngine()) is True
    assert "ADD COLUMN IF NOT EXISTS location_confirmed BOOLEAN NOT NULL DEFAULT FALSE" in statements[0]


def test_direct_booking_migration_preserves_legacy_payment_records_and_is_rerunnable(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-bookings.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        connection.execute(text(
            "CREATE TABLE bookings (id INTEGER PRIMARY KEY, status VARCHAR(30) NOT NULL, "
            "payment_status VARCHAR(20) NOT NULL, stripe_session_id VARCHAR(255), "
            "stripe_payment_intent_id VARCHAR(255))"
        ))
        connection.execute(text(
            "INSERT INTO bookings (id, status, payment_status, stripe_session_id, stripe_payment_intent_id) "
            "VALUES (7, 'pending_host', 'paid', 'cs_historical', 'pi_historical')"
        ))

    assert apply_direct_host_booking_migration(engine) is True
    assert apply_direct_host_booking_migration(engine) is False
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT status, payment_status, stripe_session_id, stripe_payment_intent_id, payment_flow "
            "FROM bookings WHERE id = 7"
        )).one()
        columns = {item["name"]: item for item in inspect(connection).get_columns("bookings")}
        assert inspect(connection).has_table("booking_payment_events")
    assert row == ("pending_host", "paid", "cs_historical", "pi_historical", "legacy_checkout")
    assert columns["payment_status"]["type"].length is None or columns["payment_status"]["type"].length >= 20
    engine.dispose()


def test_direct_booking_migration_emits_postgres_safe_ddl(monkeypatch):
    statements = []
    event_table_exists = {"value": False}

    class Connection:
        def execute(self, statement):
            statements.append(str(statement))

    class Transaction(AbstractContextManager):
        def __enter__(self):
            return Connection()

        def __exit__(self, *args):
            return False

    class PostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def begin(self):
            return Transaction()

    class FakeTable:
        def create(self, connection, checkfirst=False):
            statements.append("CREATE TABLE booking_payment_events")
            event_table_exists["value"] = True

    monkeypatch.setattr(runner, "inspect", lambda connection: SimpleNamespace(
        get_columns=lambda table: (
            [{"name": "payment_status", "type": SimpleNamespace(length=20)}]
            if table == "bookings" else []
        ),
        has_table=lambda table: event_table_exists["value"] if table == "booking_payment_events" else True,
    ))
    monkeypatch.setattr(runner, "Table", lambda *args, **kwargs: FakeTable())

    assert apply_direct_host_booking_migration(PostgresEngine()) is True
    assert any("ADD COLUMN IF NOT EXISTS payment_flow" in statement for statement in statements)
    for column in ("request_expires_at", "cancelled_at", "completed_at"):
        assert any(f"ADD COLUMN IF NOT EXISTS {column} TIMESTAMP" in statement for statement in statements)
    assert not any(" DATETIME" in statement for statement in statements)
    assert any("ALTER COLUMN payment_status TYPE VARCHAR(40)" in statement for statement in statements)
    assert "CREATE TABLE booking_payment_events" in statements


def test_cancellation_policy_migration_preserves_legacy_rows_and_is_rerunnable(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cancellation-policy.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE listings (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"))
        connection.execute(text(
            "CREATE TABLE bookings (id INTEGER PRIMARY KEY, listing_id INTEGER, status TEXT, "
            "payment_status TEXT, stripe_session_id TEXT)"
        ))
        connection.execute(text("INSERT INTO listings VALUES (3, 'Historic listing')"))
        connection.execute(text(
            "INSERT INTO bookings VALUES (8, 3, 'confirmed', 'paid', 'cs_historical')"
        ))

    assert apply_cancellation_policy_migration(engine) is True
    assert apply_cancellation_policy_migration(engine) is False
    with engine.connect() as connection:
        listing = connection.execute(text(
            "SELECT id, title, cancellation_policy_text, cancellation_policy_version "
            "FROM listings WHERE id = 3"
        )).one()
        booking = connection.execute(text(
            "SELECT id, status, payment_status, stripe_session_id, cancellation_policy_snapshot, "
            "cancellation_policy_version_snapshot, cancellation_policy_accepted_at, cancelled_by "
            "FROM bookings WHERE id = 8"
        )).one()
    assert listing == (3, "Historic listing", None, 0)
    assert booking == (8, "confirmed", "paid", "cs_historical", None, None, None, None)
    engine.dispose()


def test_cancellation_policy_migration_adds_columns_to_fresh_empty_schema(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh-cancellation-schema.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE listings (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"))
        connection.execute(text("CREATE TABLE bookings (id INTEGER PRIMARY KEY, status TEXT NOT NULL)"))

    assert apply_cancellation_policy_migration(engine) is True
    with engine.connect() as connection:
        listing_columns = {column["name"] for column in inspect(connection).get_columns("listings")}
        booking_columns = {column["name"] for column in inspect(connection).get_columns("bookings")}
        assert connection.execute(text("SELECT count(*) FROM listings")).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM bookings")).scalar_one() == 0
    assert {
        "cancellation_policy_text",
        "cancellation_policy_version",
        "cancellation_policy_updated_at",
    } <= listing_columns
    assert {
        "cancellation_policy_snapshot",
        "cancellation_policy_version_snapshot",
        "cancellation_policy_accepted_at",
        "cancelled_by",
        "cancellation_reason",
        "expired_at",
    } <= booking_columns
    engine.dispose()


def test_cancellation_policy_migration_emits_postgres_safe_ddl(monkeypatch):
    statements = []

    class Connection:
        def execute(self, statement):
            statements.append(str(statement))

    class Transaction(AbstractContextManager):
        def __enter__(self):
            return Connection()

        def __exit__(self, *args):
            return False

    class PostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def begin(self):
            return Transaction()

    monkeypatch.setattr(runner, "inspect", lambda connection: SimpleNamespace(
        get_columns=lambda table: [{"name": "id"}]
    ))
    assert apply_cancellation_policy_migration(PostgresEngine()) is True
    assert any("listings ADD COLUMN IF NOT EXISTS cancellation_policy_text TEXT" in item for item in statements)
    assert any("listings ADD COLUMN IF NOT EXISTS cancellation_policy_updated_at TIMESTAMP" in item for item in statements)
    assert any("bookings ADD COLUMN IF NOT EXISTS cancellation_policy_accepted_at TIMESTAMP" in item for item in statements)
    assert any("bookings ADD COLUMN IF NOT EXISTS expired_at TIMESTAMP" in item for item in statements)
    assert any("bookings ADD COLUMN IF NOT EXISTS cancelled_by VARCHAR(20)" in item for item in statements)
    assert not any("DATETIME" in item for item in statements)


def test_booking_query_indexes_migration_adds_indexes_and_is_rerunnable(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'booking-indexes.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE bookings (id INTEGER PRIMARY KEY, payment_flow VARCHAR(20), "
            "request_expires_at DATETIME)"
        ))
        connection.execute(text(
            "INSERT INTO bookings (id, payment_flow, request_expires_at) "
            "VALUES (1, 'host_direct', '2027-01-01 00:00:00')"
        ))

    assert apply_booking_query_indexes_migration(engine) is True
    assert apply_booking_query_indexes_migration(engine) is False
    with engine.connect() as connection:
        indexes = {item["name"]: item for item in inspect(connection).get_indexes("bookings")}
        row = connection.execute(text(
            "SELECT payment_flow, request_expires_at FROM bookings WHERE id=1"
        )).one()
    assert indexes["ix_bookings_payment_flow"]["column_names"] == ["payment_flow"]
    assert indexes["ix_bookings_request_expires_at"]["column_names"] == ["request_expires_at"]
    assert row == ("host_direct", "2027-01-01 00:00:00")
    engine.dispose()


def test_booking_query_indexes_migration_refuses_wrong_named_index(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'booking-index-collision.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE bookings (id INTEGER PRIMARY KEY, payment_flow VARCHAR(20), "
            "request_expires_at DATETIME)"
        ))
        connection.execute(text(
            "CREATE INDEX ix_bookings_payment_flow ON bookings (request_expires_at)"
        ))

    with pytest.raises(RuntimeError, match="different definition"):
        apply_booking_query_indexes_migration(engine)
    with engine.connect() as connection:
        indexes = inspect(connection).get_indexes("bookings")
    assert len(indexes) == 1
    assert indexes[0]["column_names"] == ["request_expires_at"]
    engine.dispose()


def test_payment_event_utc_default_is_naive_utc_and_model_uses_factory():
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    generated = utc_now_naive()
    after = datetime.now(timezone.utc).replace(tzinfo=None)

    assert generated.tzinfo is None
    assert before <= generated <= after
    assert callable(BookingPaymentEvent.__table__.c.created_at.default.arg)


def test_payment_event_utc_default_migration_leaves_sqlite_utc_default_and_rows(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'payment-event-default.db'}", future=True)
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE booking_payment_events (id INTEGER PRIMARY KEY, "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "note TEXT NOT NULL DEFAULT 'keep-this-default')"
        ))
        connection.execute(text(
            "INSERT INTO booking_payment_events (id, created_at, note) "
            "VALUES (1, '2026-01-02 03:04:05', 'historical-value')"
        ))

    assert apply_payment_event_utc_default_migration(engine) is False
    with engine.connect() as connection:
        columns = {item["name"]: item for item in inspect(connection).get_columns("booking_payment_events")}
        value = connection.execute(text(
            "SELECT created_at, note FROM booking_payment_events WHERE id=1"
        )).one()
    assert columns["created_at"]["default"].upper() == "CURRENT_TIMESTAMP"
    assert columns["note"]["default"] == "'keep-this-default'"
    assert value == ("2026-01-02 03:04:05", "historical-value")
    engine.dispose()


def test_payment_event_utc_default_migration_updates_postgres_and_preserves_other_schema_and_data(monkeypatch):
    statements = []
    state = {
        "default": "CURRENT_TIMESTAMP",
        "other_default": "'keep-this-default'",
        "historical_timestamps": ["2026-01-02 03:04:05"],
    }

    class Connection:
        def execute(self, statement):
            sql = str(statement)
            statements.append(sql)
            if "SET DEFAULT" in sql:
                state["default"] = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text)"

    class Transaction(AbstractContextManager):
        def __enter__(self):
            return Connection()

        def __exit__(self, *args):
            return False

    class PostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def begin(self):
            return Transaction()

    monkeypatch.setattr(runner, "inspect", lambda connection: SimpleNamespace(
        has_table=lambda table: table == "booking_payment_events",
        get_columns=lambda table: [
            {"name": "created_at", "default": state["default"]},
            {"name": "note", "default": state["other_default"]},
        ],
    ))

    assert apply_payment_event_utc_default_migration(PostgresEngine()) is True
    assert "CURRENT_TIMESTAMP AT TIME ZONE 'UTC'" in statements[0]
    assert state["other_default"] == "'keep-this-default'"
    assert state["historical_timestamps"] == ["2026-01-02 03:04:05"]
    assert apply_payment_event_utc_default_migration(PostgresEngine()) is False
    assert len(statements) == 1


@pytest.mark.parametrize(
    "normalized_default",
    [
        "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text)",
        "timezone('UTC'::text, CURRENT_TIMESTAMP)",
        "(timezone('UTC'::text, CURRENT_TIMESTAMP))",
    ],
)
def test_payment_event_utc_default_migration_accepts_postgres_normalized_reruns(monkeypatch, normalized_default):
    statements = []

    class Connection:
        def execute(self, statement):
            statements.append(str(statement))

    class Transaction(AbstractContextManager):
        def __enter__(self):
            return Connection()

        def __exit__(self, *args):
            return False

    class PostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def begin(self):
            return Transaction()

    monkeypatch.setattr(runner, "inspect", lambda connection: SimpleNamespace(
        has_table=lambda table: table == "booking_payment_events",
        get_columns=lambda table: [{"name": "created_at", "default": normalized_default}],
    ))

    assert apply_payment_event_utc_default_migration(PostgresEngine()) is False
    assert statements == []


def test_payment_event_utc_default_migration_rejects_unexpected_default_without_ddl(monkeypatch):
    statements = []

    class Connection:
        def execute(self, statement):
            statements.append(str(statement))

    class Transaction(AbstractContextManager):
        def __enter__(self):
            return Connection()

        def __exit__(self, *args):
            return False

    class PostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def begin(self):
            return Transaction()

    monkeypatch.setattr(runner, "inspect", lambda connection: SimpleNamespace(
        has_table=lambda table: table == "booking_payment_events",
        get_columns=lambda table: [{
            "name": "created_at",
            "default": "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata'::text)",
        }],
    ))

    with pytest.raises(RuntimeError, match="Unexpected booking_payment_events.created_at default"):
        apply_payment_event_utc_default_migration(PostgresEngine())
    assert statements == []


def test_unconfigured_email_reports_failure_without_logging_private_content(monkeypatch, caplog):
    monkeypatch.setattr(email_service.settings.__class__, "smtp_is_configured", property(lambda self: False))
    recipient = "private.guest@example.test"
    body = "Private booking address: 14 Hidden Street"

    sent = email_service.send_email(recipient, "Private booking subject", body)

    assert sent is False
    assert "Email delivery is not configured; notification was not sent." in caplog.text
    assert recipient not in caplog.text
    assert "Private booking subject" not in caplog.text
    assert body not in caplog.text


def test_smtp_failure_logs_no_exception_or_recipient_details(monkeypatch, caplog):
    monkeypatch.setattr(email_service.settings.__class__, "smtp_is_configured", property(lambda self: True))
    monkeypatch.setattr(email_service.settings, "smtp_host", "mail.example.test")
    monkeypatch.setattr(email_service.settings, "smtp_port", 587)
    monkeypatch.setattr(email_service.settings, "smtp_user", "mailer")
    monkeypatch.setattr(email_service.settings, "smtp_password", "test-secret")
    monkeypatch.setattr(email_service.settings, "email_from", "noreply@example.test")

    class FailingSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            pass

        def login(self, *args):
            pass

        def send_message(self, message):
            raise RuntimeError("private.guest@example.test rejected: private booking body")

    monkeypatch.setattr(email_service.smtplib, "SMTP", FailingSMTP)
    sent = email_service.send_email(
        "private.guest@example.test",
        "Private booking subject",
        "Private booking body",
    )

    assert sent is False
    assert "Email delivery failed; notification was not sent." in caplog.text
    assert "private.guest@example.test" not in caplog.text
    assert "Private booking" not in caplog.text


def test_upload_request_middleware_rejects_oversized_stream_without_reading_it_all():
    events = []

    async def application(scope, receive, send):
        events.append("application-called")

    async def receive():
        return {"type": "http.request", "body": b"01234567890", "more_body": False}

    async def send(message):
        events.append(message)

    middleware = UploadRequestSizeLimitMiddleware(application, max_bytes=10)
    asyncio.run(middleware(
        {"type": "http", "method": "POST", "path": "/host/listings/new", "headers": []},
        receive,
        send,
    ))
    assert "application-called" not in events
    assert events[0]["status"] == 413


def test_validated_image_is_reencoded_without_embedded_text_metadata():
    image = Image.new("RGB", (2, 2), color=(20, 40, 60))
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("GPSLocation", "private coordinates")
    original = BytesIO()
    image.save(original, format="PNG", pnginfo=metadata)

    cleaned = validate_photo(original.getvalue(), "room.png")
    with Image.open(BytesIO(cleaned)) as checked:
        assert "GPSLocation" not in checked.info
