"""Explicit-target migration management; never reads application config or .env."""

import argparse
import getpass
import hashlib
import inspect as py_inspect
import ipaddress
import os
import re
import socket
import sys
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    CheckConstraint, Column, DateTime, MetaData, String, Table, create_engine,
    inspect, text,
)
from sqlalchemy.engine import make_url

from migrations import runner

ROOT = Path(__file__).resolve().parent
HISTORY = "schema_migrations"
MIGRATIONS = ("001", "002", "003", "004", "005", "006")
LOCK_KEY = 727551204816


def migration_checksum(migration_id):
    """Include the migration artifact and runner function source in integrity checks."""
    paths = {
        "001": ("001_add_listing_photo_public_id.sql", None),
        "002": ("002_add_listing_location_confirmation.sql", runner.apply_location_confirmation_migration),
        "003": ("003_add_direct_host_booking_lifecycle.sql", runner.apply_direct_host_booking_migration),
        "004": ("004_add_cancellation_policy_infrastructure.sql", runner.apply_cancellation_policy_migration),
        "005": ("005_add_booking_query_indexes.sql", runner.apply_booking_query_indexes_migration),
        "006": ("006_set_payment_event_created_at_utc.sql", runner.apply_payment_event_utc_default_migration),
    }
    filename, function = paths[migration_id]
    payload = (ROOT / filename).read_bytes()
    if function is not None:
        payload += b"\0" + py_inspect.getsource(function).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _columns(connection, table_name):
    if not inspect(connection).has_table(table_name):
        return None
    return {column["name"]: column for column in inspect(connection).get_columns(table_name)}


def _type_name(column):
    return str(column["type"]).lower().replace("character varying", "varchar")


def _default_is(column, expected):
    default = column.get("default")
    if default is None:
        return False
    value = re.sub(
        r"::(?:pg_catalog\.)?(?:text|character\s+varying|varchar(?:\(\d+\))?)\b",
        "", str(default).lower(),
    )
    value = "".join(value.split()).replace("'", "").replace('"', "").replace("(", "").replace(")", "")
    expected = expected.lower().replace("'", "").replace(" ", "").replace("(", "").replace(")", "")
    return value == expected


def _effect_states(connection):
    """Return complete-schema evidence per migration without changing anything."""
    evidence = {}

    def evaluate(mid, checks):
        outcomes = [bool(check()) for check in checks]
        if all(outcomes):
            state = "applied"
        elif not any(outcomes):
            state = "pending"
        else:
            state = "ambiguous"
        evidence[mid] = {"state": state, "effects": outcomes}

    photo = _columns(connection, "listing_photos")
    evaluate("001", [lambda: photo is not None and "public_id" in photo
                      and "varchar(255)" in _type_name(photo["public_id"])
                      and photo["public_id"]["nullable"]])
    if photo is None:
        evidence["001"]["state"] = "ambiguous"
    elif "public_id" in photo:
        col = photo["public_id"]
        good = "varchar(255)" in _type_name(col) and col["nullable"]
        evidence["001"]["state"] = "applied" if good else "ambiguous"

    listings = _columns(connection, "listings")
    evaluate("002", [lambda: listings is not None and "location_confirmed" in listings
                      and "bool" in _type_name(listings["location_confirmed"])
                      and not listings["location_confirmed"]["nullable"]
                      and (_default_is(listings["location_confirmed"], "false")
                           or _default_is(listings["location_confirmed"], "0"))])
    if listings is None:
        evidence["002"]["state"] = "ambiguous"
    elif "location_confirmed" in listings:
        col = listings["location_confirmed"]
        good = "bool" in _type_name(col) and not col["nullable"] and (
            _default_is(col, "false") or _default_is(col, "0")
        )
        evidence["002"]["state"] = "applied" if good else "ambiguous"

    bookings = _columns(connection, "bookings")
    events = _columns(connection, "booking_payment_events")
    timestamp_fragment = "datetime" if connection.dialect.name == "sqlite" else "timestamp"
    def booking_col(name, type_fragment=None, nullable=None, default=None):
        if bookings is None or name not in bookings:
            return False
        col = bookings[name]
        return ((type_fragment is None or type_fragment in _type_name(col))
                and (nullable is None or col["nullable"] is nullable)
                and (default is None or _default_is(col, default)))
    def event_schema_complete():
        if events is None:
            return False
        expected = {
            "id": ("integer", False), "booking_id": ("integer", False),
            "event_type": ("varchar(40)", False), "actor_id": ("integer", False),
            "amount_cents": ("integer", False), "currency": ("varchar(10)", False),
            "method": ("varchar(30)", False), "created_at": (timestamp_fragment, False),
        }
        for name, (kind, nullable) in expected.items():
            if name not in events or kind not in _type_name(events[name]) or events[name]["nullable"] != nullable:
                return False
        if not (
            _default_is(events["created_at"], "current_timestamp")
            or runner._is_utc_payment_event_default(events["created_at"].get("default"))
        ):
            return False
        inspector = inspect(connection)
        unique = inspector.get_unique_constraints("booking_payment_events")
        checks = inspector.get_check_constraints("booking_payment_events")
        fks = inspector.get_foreign_keys("booking_payment_events")
        indexes = inspector.get_indexes("booking_payment_events")
        primary = inspector.get_pk_constraint("booking_payment_events")
        if primary.get("constrained_columns") != ["id"]:
            return False
        unique_ok = any(item.get("name") == "uq_booking_payment_event_type"
                        and item.get("column_names") == ["booking_id", "event_type"] for item in unique)
        check_ok = any(item.get("name") == "ck_booking_payment_event_positive_amount"
                       and "amount_cents > 0" in (item.get("sqltext") or "").replace("`", "") for item in checks)
        fk_cols = {
            item.get("constrained_columns", [None])[0]:
                (item.get("referred_table"), (item.get("options") or {}).get("ondelete"))
            for item in fks
        }
        index_cols = {item.get("name"): item.get("column_names") for item in indexes}
        return (unique_ok and check_ok and fk_cols.get("booking_id") == ("bookings", "CASCADE")
                and fk_cols.get("actor_id") == ("users", "RESTRICT")
                and index_cols.get("ix_booking_payment_events_booking_id") == ["booking_id"]
                and index_cols.get("ix_booking_payment_events_actor_id") == ["actor_id"])
    booking_lifecycle_effects = [
        lambda: booking_col("payment_flow", "varchar(20)", False, "legacy_checkout"),
        lambda: booking_col("request_expires_at", timestamp_fragment, True),
        lambda: booking_col("cancelled_at", timestamp_fragment, True),
        lambda: booking_col("completed_at", timestamp_fragment, True),
        event_schema_complete,
    ]
    if connection.dialect.name == "postgresql":
        # SQLite does not enforce VARCHAR lengths and the runner intentionally
        # leaves this historical declaration unchanged there.
        booking_lifecycle_effects.append(lambda: (
            booking_col("payment_status", "varchar(40)") or
            (bookings is not None and "payment_status" in bookings and
             (getattr(bookings["payment_status"]["type"], "length", None) or 0) >= 40)
        ))
    evaluate("003", booking_lifecycle_effects)
    if bookings is None or not inspect(connection).has_table("users"):
        evidence["003"]["state"] = "ambiguous"
    elif (any(name in bookings for name in ("payment_flow", "request_expires_at", "cancelled_at", "completed_at"))
          or events is not None) and evidence["003"]["state"] != "applied":
        evidence["003"]["state"] = "ambiguous"

    evaluate("004", [
        lambda: listings is not None and "cancellation_policy_text" in listings and "text" in _type_name(listings["cancellation_policy_text"]) and listings["cancellation_policy_text"]["nullable"],
        lambda: listings is not None and "cancellation_policy_version" in listings and "integer" in _type_name(listings["cancellation_policy_version"]) and not listings["cancellation_policy_version"]["nullable"] and _default_is(listings["cancellation_policy_version"], "0"),
        lambda: listings is not None and "cancellation_policy_updated_at" in listings and timestamp_fragment in _type_name(listings["cancellation_policy_updated_at"]) and listings["cancellation_policy_updated_at"]["nullable"],
        lambda: bookings is not None and "cancellation_policy_snapshot" in bookings and "text" in _type_name(bookings["cancellation_policy_snapshot"]) and bookings["cancellation_policy_snapshot"]["nullable"],
        lambda: bookings is not None and "cancellation_policy_version_snapshot" in bookings and "integer" in _type_name(bookings["cancellation_policy_version_snapshot"]) and bookings["cancellation_policy_version_snapshot"]["nullable"],
        lambda: bookings is not None and "cancellation_policy_accepted_at" in bookings and timestamp_fragment in _type_name(bookings["cancellation_policy_accepted_at"]) and bookings["cancellation_policy_accepted_at"]["nullable"],
        lambda: bookings is not None and "expired_at" in bookings and timestamp_fragment in _type_name(bookings["expired_at"]) and bookings["expired_at"]["nullable"],
        lambda: bookings is not None and "cancelled_by" in bookings and "varchar(20)" in _type_name(bookings["cancelled_by"]) and bookings["cancelled_by"]["nullable"],
        lambda: bookings is not None and "cancellation_reason" in bookings and "varchar(40)" in _type_name(bookings["cancellation_reason"]) and bookings["cancellation_reason"]["nullable"],
    ])
    if listings is None or bookings is None:
        evidence["004"]["state"] = "ambiguous"
    elif (any(name in listings for name in ("cancellation_policy_text", "cancellation_policy_version", "cancellation_policy_updated_at"))
          or any(name in bookings for name in ("cancellation_policy_snapshot", "cancellation_policy_version_snapshot", "cancellation_policy_accepted_at", "expired_at", "cancelled_by", "cancellation_reason"))) and evidence["004"]["state"] != "applied":
        evidence["004"]["state"] = "ambiguous"

    indexes = inspect(connection).get_indexes("bookings") if bookings is not None else []
    indexmap = {item["name"]: item for item in indexes}
    evaluate("005", [
        lambda: indexmap.get("ix_bookings_payment_flow", {}).get("column_names") == ["payment_flow"] and not indexmap["ix_bookings_payment_flow"].get("unique", False),
        lambda: indexmap.get("ix_bookings_request_expires_at", {}).get("column_names") == ["request_expires_at"] and not indexmap["ix_bookings_request_expires_at"].get("unique", False),
    ])
    if bookings is None:
        evidence["005"]["state"] = "ambiguous"
    elif any(item.get("name") in {"ix_bookings_payment_flow", "ix_bookings_request_expires_at"}
             for item in indexes) and evidence["005"]["state"] != "applied":
        evidence["005"]["state"] = "ambiguous"
    elif any(item.get("column_names") in (["payment_flow"], ["request_expires_at"])
             for item in indexes) and evidence["005"]["state"] != "applied":
        evidence["005"]["state"] = "ambiguous"

    event_created = events.get("created_at") if events else None
    utc_default = False
    if event_created:
        raw = str(event_created.get("default") or "").lower()
        raw = re.sub(r"::(?:pg_catalog\.)?text\b", "", raw)
        raw = "".join(raw.split()).replace("'", "").replace('"', "").replace("(", "").replace(")", "")
        utc_default = raw in {"timezoneutc,current_timestamp", "timezoneutc,now", "current_timestampattimezoneutc", "nowattimezoneutc"}
    evaluate("006", [lambda: event_created is not None and "timestamp" in _type_name(event_created) and not getattr(event_created["type"], "timezone", False) and utc_default])
    if events is None:
        # Migration 006 depends on the event table introduced by 003. A clean
        # pre-003 schema is pending, while an otherwise-applied 003 with a
        # missing table is a mismatch requiring manual review.
        evidence["006"]["state"] = (
            "pending" if evidence["003"]["state"] == "pending" else "ambiguous"
        )
    elif event_created and event_created.get("default") and not utc_default and not _default_is(event_created, "current_timestamp"):
        evidence["006"]["state"] = "ambiguous"
    return evidence


def migration_history_table(metadata=None):
    metadata = metadata or MetaData()
    return Table(
        HISTORY, metadata,
        Column("migration_id", String(3), primary_key=True),
        Column("applied_at", DateTime(timezone=True), nullable=False),
        Column("checksum", String(64), nullable=False),
        Column("execution_status", String(16), nullable=False),
        CheckConstraint("execution_status = 'applied'", name="ck_schema_migrations_applied"),
    )


def inspect_migrations(connection):
    evidence = _effect_states(connection)
    has_history = inspect(connection).has_table(HISTORY)
    history = {}
    if has_history:
        table = migration_history_table()
        history = {row.migration_id: row for row in connection.execute(table.select()).all()}
    results = []
    for mid in MIGRATIONS:
        current = evidence[mid]["state"]
        record = history.get(mid)
        checksum = migration_checksum(mid)
        if record:
            if record.checksum != checksum:
                current = "checksum-mismatch"
            elif record.execution_status != "applied" or current != "applied":
                current = "history-schema-mismatch"
            else:
                current = "applied"
        elif current == "applied":
            current = "applied-untracked"
        results.append({"id": mid, "state": current, "evidence": evidence[mid]["effects"], "checksum": checksum})
    return results, has_history


class BoundEngine:
    """Engine-shaped adapter so existing helpers participate in our transaction."""
    def __init__(self, connection):
        self.connection = connection
        self.dialect = connection.dialect

    def begin(self):
        return nullcontext(self.connection)


def _apply_001(connection):
    if connection.dialect.name == "sqlite":
        if not inspect(connection).has_table("listing_photos"):
            raise RuntimeError("Migration 001 requires listing_photos.")
        connection.execute(text("ALTER TABLE listing_photos ADD COLUMN public_id VARCHAR(255)"))
        return
    sql = (ROOT / "001_add_listing_photo_public_id.sql").read_text(encoding="utf-8")
    # Remove full-line SQL comments before splitting; comments may contain
    # semicolons that are not statement boundaries.
    sql_without_comments = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    statements = []
    for part in sql_without_comments.split(";"):
        statement = part.strip()
        if statement and statement.upper() not in {"BEGIN", "COMMIT"}:
            statements.append(statement)
    if len(statements) != 1 or not statements[0].startswith("ALTER TABLE listing_photos"):
        raise RuntimeError("Migration 001 SQL did not match the expected single schema change.")
    connection.execute(text(statements[0]))


def run_migration(connection, migration_id):
    functions = {
        "002": runner.apply_location_confirmation_migration,
        "003": runner.apply_direct_host_booking_migration,
        "004": runner.apply_cancellation_policy_migration,
        "005": runner.apply_booking_query_indexes_migration,
        "006": runner.apply_payment_event_utc_default_migration,
    }
    if migration_id == "001":
        _apply_001(connection)
    else:
        functions[migration_id](BoundEngine(connection))


def ensure_history_table(connection):
    if inspect(connection).has_table(HISTORY):
        columns = {item["name"]: item for item in inspect(connection).get_columns(HISTORY)}
        required = {"migration_id", "applied_at", "checksum", "execution_status"}
        if not required.issubset(columns) or columns["migration_id"]["nullable"]:
            raise RuntimeError("Migration history table has an unexpected schema; manual review required.")
    else:
        migration_history_table().create(connection)


def record_applied(connection, migration_id, checksum):
    table = migration_history_table()
    if connection.execute(table.select().where(table.c.migration_id == migration_id)).first():
        raise RuntimeError(f"Migration {migration_id} already has a history record; refusing to overwrite it.")
    connection.execute(table.insert().values(
        migration_id=migration_id,
        applied_at=datetime.now(timezone.utc),
        checksum=checksum,
        execution_status="applied",
    ))


def _target_identity(connection, dialect):
    if dialect == "postgresql":
        row = connection.execute(text(
            "SELECT current_database(), host(inet_server_addr()), inet_server_port(), "
            "current_setting('server_version')"
        )).one()
        return {"database": row[0], "server_host": row[1], "server_port": row[2], "version": row[3]}
    return {"database": connection.engine.url.database, "server_host": "local", "server_port": 0, "version": "SQLite"}


def verify_target(connection, url, expected_database, expected_host, expected_port, environment):
    dialect = connection.dialect.name
    if dialect == "sqlite":
        if environment == "production":
            raise RuntimeError("SQLite is not permitted for production migration operations.")
        if expected_host != "local" or str(expected_port) != "0":
            raise RuntimeError("SQLite target confirmation must use host 'local' and port 0.")
        actual_db = url.database or ":memory:"
        if Path(actual_db).name != expected_database and actual_db != expected_database:
            raise RuntimeError("SQLite database does not match the expected target.")
        return {"database": actual_db, "server_host": "local", "server_port": 0, "version": "SQLite"}
    if dialect != "postgresql":
        raise RuntimeError("Only PostgreSQL and local SQLite targets are supported.")
    if (url.database != expected_database or url.host != expected_host or int(url.port or 5432) != int(expected_port)):
        raise RuntimeError("Supplied connection target does not match the expected target.")
    actual = _target_identity(connection, dialect)
    if actual["database"] != expected_database or actual["server_port"] != int(expected_port):
        raise RuntimeError("Connected PostgreSQL target did not match the expected database and port.")
    if expected_host:
        try:
            ipaddress.ip_address(expected_host)
        except ValueError:
            # For DNS endpoints, the connected server must still report an address.
            if not actual["server_host"]:
                raise RuntimeError("Connected PostgreSQL server address could not be verified.")
        else:
            if actual["server_host"] != expected_host:
                raise RuntimeError("Connected PostgreSQL server address did not match the expected host.")
    return actual


def open_explicit_engine(connection_url, expected_database, expected_host, expected_port, environment):
    """Open only the operator-supplied URL; callers must never pass application settings."""
    url = make_url(connection_url)
    engine = create_engine(url, pool_pre_ping=True, future=True, hide_parameters=True)
    try:
        connection = engine.connect()
        actual = verify_target(connection, url, expected_database, expected_host, expected_port, environment)
        return engine, connection, actual
    except Exception:
        engine.dispose()
        raise RuntimeError("Could not verify the supplied database target; connection details were not shown.")


def _history_records(connection):
    if not inspect(connection).has_table(HISTORY):
        return {}
    table = migration_history_table()
    return {row.migration_id: row for row in connection.execute(table.select()).all()}


def _migration_lock(connection):
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": LOCK_KEY})
        connection.commit()
        return "postgresql"
    return None


def _unlock(connection, lock):
    if lock == "postgresql":
        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
        connection.commit()


def status_rows(connection):
    return inspect_migrations(connection)


def apply_selected(engine, connection, migration_ids):
    if not migration_ids or any(mid not in MIGRATIONS for mid in migration_ids):
        raise RuntimeError("Select one or more known migration identifiers explicitly.")
    if list(migration_ids) != sorted(set(migration_ids), key=MIGRATIONS.index):
        raise RuntimeError("Migration identifiers must be unique and in migration order.")
    lock = _migration_lock(connection)
    try:
        rows, _ = inspect_migrations(connection)
        initial_states = {item["id"]: item["state"] for item in rows}
        for mid in migration_ids:
            if initial_states[mid] != "pending":
                raise RuntimeError(f"Migration {mid} is {initial_states[mid]}; apply is allowed only for clearly pending migrations.")
            for prior in MIGRATIONS[:MIGRATIONS.index(mid)]:
                if prior in migration_ids:
                    if initial_states[prior] != "pending":
                        raise RuntimeError(f"Earlier selected migration {prior} is not clearly pending.")
                elif initial_states[prior] != "applied":
                    raise RuntimeError(f"Earlier migration {prior} must be applied or baselined first.")
        ensure_history_table(connection)
        connection.commit()
        for mid in migration_ids:
            with connection.begin():
                rows, _ = inspect_migrations(connection)
                states = {item["id"]: item["state"] for item in rows}
                for prior in MIGRATIONS[:MIGRATIONS.index(mid)]:
                    if prior in migration_ids:
                        # Earlier selected migrations have already completed in
                        # this same batch by the time this iteration is reached.
                        if states[prior] != "applied":
                            raise RuntimeError(f"Earlier selected migration {prior} was not applied in this batch.")
                    elif states[prior] != "applied":
                        raise RuntimeError(f"Earlier migration {prior} must be applied or baselined first.")
                state = states[mid]
                if state != "pending":
                    raise RuntimeError(f"Migration {mid} is {state}; apply is allowed only for clearly pending migrations.")
                checksum = migration_checksum(mid)
                run_migration(connection, mid)
                verified_state = _effect_states(connection)[mid]["state"]
                if verified_state != "applied":
                    raise RuntimeError(f"Migration {mid} did not produce its complete expected schema effects.")
                record_applied(connection, mid, checksum)
    finally:
        _unlock(connection, lock)


def baseline_selected(connection, migration_ids):
    if not migration_ids or any(mid not in MIGRATIONS for mid in migration_ids):
        raise RuntimeError("Select one or more known migration identifiers explicitly.")
    if list(migration_ids) != sorted(set(migration_ids), key=MIGRATIONS.index):
        raise RuntimeError("Migration identifiers must be unique and in migration order.")
    lock = _migration_lock(connection)
    try:
        with connection.begin():
            rows, _ = inspect_migrations(connection)
            states = {row["id"]: row["state"] for row in rows}
            for mid in migration_ids:
                if states[mid] != "applied-untracked":
                    raise RuntimeError(f"Migration {mid} cannot be baselined because its state is {states[mid]}.")
            # Validate before creating even an empty history table; keep table
            # creation and baseline rows atomic on supported databases.
            ensure_history_table(connection)
            for mid in migration_ids:
                record_applied(connection, mid, migration_checksum(mid))
    finally:
        _unlock(connection, lock)


@contextmanager
def _sqlite_process_lock(url):
    if not url.database or url.database == ":memory:":
        yield
        return
    import fcntl
    lock_name = hashlib.sha256(os.path.abspath(url.database).encode()).hexdigest()
    path = Path("/tmp") / f"stayjabalpur-migrations-{lock_name}.lock"
    with path.open("a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _parse_ids(raw):
    return [value.strip() for value in raw.split(",") if value.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Explicit-target StayJabalpur migration manager")
    parser.add_argument("command", choices=("status", "plan", "apply", "baseline"))
    parser.add_argument("--environment", choices=("production", "development", "test"), required=True)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--expected-host", required=True)
    parser.add_argument("--expected-port", required=True, type=int)
    parser.add_argument("--migrations", help="Comma-separated migration IDs; required for apply/baseline")
    args = parser.parse_args(argv)
    ids = _parse_ids(args.migrations or "")
    if args.command in {"apply", "baseline"} and not ids:
        parser.error("apply and baseline require an explicit --migrations list")
    connection_string = getpass.getpass("Database connection URL (input hidden): ")
    try:
        url = make_url(connection_string)
        if url.database != args.expected_database:
            raise RuntimeError("Connection URL database does not match expected database.")
        if url.get_backend_name() == "sqlite":
            if args.environment == "production":
                raise RuntimeError("SQLite is not permitted for production migration operations.")
            if args.expected_host != "local" or args.expected_port != 0:
                raise RuntimeError("SQLite target must be confirmed as local:0.")
        elif url.host != args.expected_host or int(url.port or 5432) != args.expected_port:
            raise RuntimeError("Connection URL host/port does not match expected target.")
        target_confirmation = f"{args.expected_database}@{args.expected_host}:{args.expected_port}"
        if input(f"Confirm expected target by typing {target_confirmation}: ") != target_confirmation:
            raise RuntimeError("Target confirmation did not match; no operation performed.")
        engine, connection, actual = open_explicit_engine(
            connection_string, args.expected_database, args.expected_host,
            args.expected_port, args.environment,
        )
        try:
            print(f"Verified target: {actual['database']} at {actual['server_host']}:{actual['server_port']} ({actual['version']}).")
            rows, has_history = status_rows(connection)
            if args.command == "status":
                print(f"History table present: {has_history}")
                for row in rows:
                    print(f"{row['id']}: {row['state']} evidence={row['evidence']}")
                if any(row["state"] in {"ambiguous", "checksum-mismatch", "history-schema-mismatch"} for row in rows):
                    raise RuntimeError("Ambiguous migration state; manual inspection required.")
                return 0
            if args.command == "plan":
                for row in rows:
                    if row["state"] == "pending":
                        print(f"pending: {row['id']}")
                    else:
                        print(f"{row['id']}: {row['state']}")
                if any(row["state"] in {"ambiguous", "checksum-mismatch", "history-schema-mismatch"} for row in rows):
                    raise RuntimeError("Ambiguous migration state; manual inspection required.")
                return 0
            requested = ids
            selected_rows = [row for row in rows if row["id"] in requested]
            print("Selected migration evidence:")
            for row in selected_rows:
                print(f"{row['id']}: {row['state']} evidence={row['evidence']}")
            if args.command == "apply":
                if any(row["state"] != "pending" for row in selected_rows) or len(selected_rows) != len(requested):
                    raise RuntimeError("Apply selection includes a non-pending or unknown migration.")
                confirmation = f"APPLY {target_confirmation} {' '.join(requested)}"
            else:
                if any(row["state"] != "applied-untracked" for row in selected_rows) or len(selected_rows) != len(requested):
                    raise RuntimeError("Baseline selection includes a migration not verified as applied-untracked.")
                confirmation = f"BASELINE {target_confirmation} {' '.join(requested)}"
            if input(f"Confirm selected operation by typing {confirmation}: ") != confirmation:
                raise RuntimeError("Operation confirmation did not match; no changes made.")
            if url.get_backend_name() == "sqlite":
                with _sqlite_process_lock(url):
                    if args.command == "apply":
                        apply_selected(engine, connection, requested)
                    else:
                        baseline_selected(connection, requested)
            elif args.command == "apply":
                apply_selected(engine, connection, requested)
            else:
                baseline_selected(connection, requested)
            print("Operation completed.")
            return 0
        finally:
            connection.close()
            engine.dispose()
    except Exception as exc:
        # Only a controlled message/type is emitted; never include URL or driver error text.
        print(f"Migration operation stopped: {type(exc).__name__}: target was not changed unless a transaction completed.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
