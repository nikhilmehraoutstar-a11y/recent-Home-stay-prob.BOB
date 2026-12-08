"""Idempotent database migration helpers for SQLite and PostgreSQL."""

import re

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    inspect,
    text,
)


def apply_location_confirmation_migration(engine) -> bool:
    """Add listings.location_confirmed if needed; return whether it was added.

    This uses SQLAlchemy's active connection, so the same migration supports the
    local SQLite database and Render PostgreSQL without dialect-specific scripts.
    """
    dialect = engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise ValueError(f"Unsupported database dialect for migration 002: {dialect}")

    with engine.begin() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("listings")}
        if "location_confirmed" in columns:
            return False
        if dialect == "sqlite":
            connection.execute(text(
                "ALTER TABLE listings "
                "ADD COLUMN location_confirmed BOOLEAN NOT NULL DEFAULT FALSE"
            ))
        else:
            # PostgreSQL supports IF NOT EXISTS; this also handles concurrent reruns.
            connection.execute(text(
                "ALTER TABLE listings "
                "ADD COLUMN IF NOT EXISTS location_confirmed BOOLEAN NOT NULL DEFAULT FALSE"
            ))
    return True


def apply_direct_host_booking_migration(engine) -> bool:
    """Add direct-host lifecycle fields and host-reported payment event history.

    Existing rows keep their booking/payment states and Stripe identifiers. They
    are explicitly classified as legacy_checkout so Stripe callbacks cannot
    transition newly created host_direct bookings.
    """
    dialect = engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise ValueError(f"Unsupported database dialect for migration 003: {dialect}")

    metadata = MetaData()
    # Register referenced tables in this migration's metadata so SQLAlchemy can
    # render the foreign keys; these stubs are not created by this migration.
    Table("bookings", metadata, Column("id", Integer, primary_key=True))
    Table("users", metadata, Column("id", Integer, primary_key=True))
    payment_events = Table(
        "booking_payment_events",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("booking_id", Integer, ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, index=True),
        Column("event_type", String(40), nullable=False),
        Column("actor_id", Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True),
        Column("amount_cents", Integer, nullable=False),
        Column("currency", String(10), nullable=False),
        Column("method", String(30), nullable=False),
        Column("created_at", DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        UniqueConstraint("booking_id", "event_type", name="uq_booking_payment_event_type"),
        CheckConstraint("amount_cents > 0", name="ck_booking_payment_event_positive_amount"),
    )

    changed = False
    with engine.begin() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("bookings")}
        had_payment_events = inspect(connection).has_table("booking_payment_events")
        timestamp_type = "TIMESTAMP" if dialect == "postgresql" else "DATETIME"
        additions = {
            "payment_flow": "VARCHAR(20) NOT NULL DEFAULT 'legacy_checkout'",
            "request_expires_at": timestamp_type,
            "cancelled_at": timestamp_type,
            "completed_at": timestamp_type,
        }
        for name, ddl_type in additions.items():
            if name in columns:
                continue
            if dialect == "postgresql":
                connection.execute(text(
                    f"ALTER TABLE bookings ADD COLUMN IF NOT EXISTS {name} {ddl_type}"
                ))
            else:
                connection.execute(text(f"ALTER TABLE bookings ADD COLUMN {name} {ddl_type}"))
            changed = True

        if dialect == "postgresql":
            # PostgreSQL enforces VARCHAR length; SQLite does not enforce it.
            payment_status_column = next(
                column for column in inspect(connection).get_columns("bookings")
                if column["name"] == "payment_status"
            )
            current_length = getattr(payment_status_column["type"], "length", None)
            if current_length is not None and current_length < 40:
                connection.execute(text(
                    "ALTER TABLE bookings ALTER COLUMN payment_status TYPE VARCHAR(40)"
                ))
                changed = True

        payment_events.create(connection, checkfirst=True)
        if not inspect(connection).has_table("booking_payment_events"):
            raise RuntimeError("Migration 003 failed to create booking_payment_events.")
        changed = changed or not had_payment_events
    return changed


def apply_cancellation_policy_migration(engine) -> bool:
    """Add optional listing policies and immutable booking/cancellation metadata."""
    dialect = engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise ValueError(f"Unsupported database dialect for migration 004: {dialect}")

    timestamp_type = "TIMESTAMP" if dialect == "postgresql" else "DATETIME"
    additions = {
        "listings": {
            "cancellation_policy_text": "TEXT",
            "cancellation_policy_version": "INTEGER NOT NULL DEFAULT 0",
            "cancellation_policy_updated_at": timestamp_type,
        },
        "bookings": {
            "cancellation_policy_snapshot": "TEXT",
            "cancellation_policy_version_snapshot": "INTEGER",
            "cancellation_policy_accepted_at": timestamp_type,
            "expired_at": timestamp_type,
            "cancelled_by": "VARCHAR(20)",
            "cancellation_reason": "VARCHAR(40)",
        },
    }
    changed = False
    with engine.begin() as connection:
        inspector = inspect(connection)
        for table_name, table_additions in additions.items():
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, column_type in table_additions.items():
                if column_name in columns:
                    continue
                if dialect == "postgresql":
                    connection.execute(text(
                        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {column_name} {column_type}"
                    ))
                else:
                    connection.execute(text(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"
                    ))
                changed = True
    return changed


def apply_booking_query_indexes_migration(engine) -> bool:
    """Add indexes used to query booking flow and request expiry.

    Existing correctly defined indexes are left untouched. Name collisions or
    equivalent differently named indexes are reported instead of replaced or
    duplicated. This works on both SQLite and PostgreSQL.
    """
    dialect = engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise ValueError(f"Unsupported database dialect for migration 005: {dialect}")

    expected = (
        ("ix_bookings_payment_flow", "payment_flow"),
        ("ix_bookings_request_expires_at", "request_expires_at"),
    )
    changed = False
    with engine.begin() as connection:
        inspector = inspect(connection)
        if not inspector.has_table("bookings"):
            raise RuntimeError("Migration 005 requires the bookings table.")
        columns = {column["name"] for column in inspector.get_columns("bookings")}
        missing_columns = {column for _, column in expected} - columns
        if missing_columns:
            raise RuntimeError(
                "Migration 005 requires booking columns: "
                + ", ".join(sorted(missing_columns))
            )

        table = Table("bookings", MetaData(), autoload_with=connection)
        indexes = inspector.get_indexes("bookings")
        for name, column in expected:
            named_index = next((item for item in indexes if item["name"] == name), None)
            if named_index:
                correct = (
                    named_index.get("column_names") == [column]
                    and not named_index.get("unique", False)
                    and not named_index.get("dialect_options", {}).get("postgresql_where")
                    and not named_index.get("dialect_options", {}).get("sqlite_where")
                )
                if not correct:
                    raise RuntimeError(
                        f"Index {name} exists with a different definition; "
                        "migration 005 will not replace it."
                    )
                continue

            equivalent = next((
                item for item in indexes
                if item.get("column_names") == [column]
                and not item.get("unique", False)
                and not item.get("dialect_options", {}).get("postgresql_where")
                and not item.get("dialect_options", {}).get("sqlite_where")
            ), None)
            if equivalent:
                raise RuntimeError(
                    f"Booking column {column} already has equivalent index "
                    f"{equivalent['name']}; refusing to create a duplicate."
                )

            Index(name, table.c[column]).create(connection, checkfirst=True)
            changed = True
            indexes = inspect(connection).get_indexes("bookings")

    return changed


def _is_utc_payment_event_default(default) -> bool:
    if not default:
        return False
    # PostgreSQL may deparse the same expression either as
    # ``timezone('UTC'::text, CURRENT_TIMESTAMP)`` or as
    # ``(CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text)``. Strip only harmless
    # formatting and text casts, then compare against a small allowlist of
    # equivalent UTC expressions. Other defaults remain collisions.
    normalized = re.sub(r"::(?:pg_catalog\.)?text\b", "", str(default).lower())
    normalized = "".join(character for character in normalized if not character.isspace())
    normalized = normalized.replace("'", "").replace('"', "").replace("(", "").replace(")", "")
    return normalized in {
        "timezoneutc,current_timestamp",
        "timezoneutc,now",
        "current_timestampattimezoneutc",
        "nowattimezoneutc",
    }


def apply_payment_event_utc_default_migration(engine) -> bool:
    """Set a timezone-independent UTC default for PostgreSQL payment events.

    SQLite's CURRENT_TIMESTAMP is already UTC, so SQLite schemas are left
    unchanged. Existing event values are never rewritten.
    """
    dialect = engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise ValueError(f"Unsupported database dialect for migration 006: {dialect}")

    with engine.begin() as connection:
        inspector = inspect(connection)
        if not inspector.has_table("booking_payment_events"):
            raise RuntimeError("Migration 006 requires the booking_payment_events table.")
        columns = {
            column["name"]: column
            for column in inspector.get_columns("booking_payment_events")
        }
        if "created_at" not in columns:
            raise RuntimeError("Migration 006 requires booking_payment_events.created_at.")

        current_default = columns["created_at"].get("default")
        if dialect == "sqlite":
            # SQLite CURRENT_TIMESTAMP returns UTC; ORM writes also supply UTC.
            return False
        if _is_utc_payment_event_default(current_default):
            return False
        if current_default and str(current_default).strip().lower() not in {
            "current_timestamp", "now()", "now"
        }:
            raise RuntimeError(
                "Unexpected booking_payment_events.created_at default; "
                "migration 006 will not overwrite it."
            )

        connection.execute(text(
            "ALTER TABLE booking_payment_events "
            "ALTER COLUMN created_at SET DEFAULT "
            "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"
        ))
    return True


if __name__ == "__main__":  # pragma: no cover - operator entry point
    import sys

    from app.database import engine

    migration = sys.argv[1:] or ["002"]
    if migration == ["002"]:
        changed = apply_location_confirmation_migration(engine)
    elif migration == ["003"]:
        changed = apply_direct_host_booking_migration(engine)
    elif migration == ["004"]:
        changed = apply_cancellation_policy_migration(engine)
    else:
        raise SystemExit("Usage: python -m migrations.runner [002|003|004]")
    print(f"Migration {migration[0]} applied." if changed else f"Migration {migration[0]} already applied; no change.")
