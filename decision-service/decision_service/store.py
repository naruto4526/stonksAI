"""Store for runs, polls, sightings and events: PostgreSQL, or SQLite for tests and quick local use.

Store("data/sources.sqlite") opens SQLite; Store("postgresql://user:pass@host:5432/db") opens
PostgreSQL through psycopg 3. The SQL is written once, with ? placeholders, and means the same
on both: text sorts byte by byte (timestamps are ISO-8601 text in UTC), duplicate sightings are
skipped with ON CONFLICT DO NOTHING, and ids come from an identity column.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Mapping

try:  # only needed for PostgreSQL
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - depends on what is installed
    psycopg = None
    dict_row = None

from .models import Filing
from .sources.base import PollResult
from .timeutil import to_iso, utcnow

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    sources TEXT NOT NULL,
    settings TEXT
);
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status INTEGER,
    elapsed_ms REAL,
    wire_bytes INTEGER,
    body_bytes INTEGER,
    not_modified INTEGER NOT NULL DEFAULT 0,
    item_count INTEGER NOT NULL DEFAULT 0,
    new_count INTEGER NOT NULL DEFAULT 0,
    newest_published_at TEXT,
    build_time TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS polls_run_source ON polls(run_id, source, started_at);
CREATE TABLE IF NOT EXISTS sightings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    source TEXT NOT NULL,
    exchange TEXT NOT NULL,
    source_id TEXT NOT NULL,
    match_key TEXT NOT NULL,
    company TEXT,
    company_key TEXT,
    symbol TEXT,
    isin TEXT,
    subject TEXT,
    headline TEXT,
    attachment_url TEXT,
    published_at TEXT,
    filed_at TEXT,
    detected_at TEXT NOT NULL,
    backlog INTEGER NOT NULL DEFAULT 0,
    company_id TEXT,
    event_type TEXT,
    event_id INTEGER,
    UNIQUE (run_id, source, source_id)
);
CREATE INDEX IF NOT EXISTS sightings_run_key ON sightings(run_id, match_key);
CREATE INDEX IF NOT EXISTS sightings_exchange_item ON sightings(exchange, source_id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id TEXT NOT NULL,
    isin TEXT,
    nse_symbol TEXT,
    bse_code TEXT,
    company TEXT,
    event_type TEXT NOT NULL,
    type_exchange TEXT,
    session_date TEXT NOT NULL,
    in_market_hours INTEGER NOT NULL DEFAULT 0,
    news_time TEXT,
    first_seen_at TEXT,
    first_source TEXT,
    first_run_id INTEGER,
    copies INTEGER NOT NULL DEFAULT 1,
    sources TEXT,
    exchanges TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    backlog INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_company_session ON events(company_id, session_date);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    exchange TEXT,
    source TEXT,
    url TEXT,
    kind TEXT,
    bytes INTEGER,
    sha256 TEXT,
    pages INTEGER,
    chars INTEGER,
    scanned INTEGER,
    text TEXT,
    fetched_at TEXT NOT NULL,
    fetch_ms REAL,
    extract_ms REAL
);
CREATE INDEX IF NOT EXISTS documents_event ON documents(event_id);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    mode TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    as_of TEXT,
    entry TEXT,
    series TEXT,
    tradable_intraday INTEGER,
    skip_reason TEXT,
    document_id INTEGER,
    relevant INTEGER,
    new_information INTEGER,
    event_type TEXT,
    direction TEXT,
    confidence INTEGER,
    move_size TEXT,
    surprise_vs_last_quarter TEXT,
    surprise_vs_last_year TEXT,
    horizon TEXT,
    key_facts TEXT,
    reasoning TEXT,
    raw_output TEXT,
    error TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    action TEXT,
    action_reason TEXT,
    started_at TEXT NOT NULL,
    document_ready_at TEXT,
    llm_started_at TEXT,
    llm_finished_at TEXT,
    finished_at TEXT,
    UNIQUE (event_id, mode, model, prompt_version)
);
CREATE INDEX IF NOT EXISTS decisions_event ON decisions(event_id);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL UNIQUE,
    event_id INTEGER NOT NULL,
    isin TEXT,
    nse_symbol TEXT,
    action TEXT NOT NULL,
    entry TEXT,
    session_date TEXT NOT NULL,
    confidence INTEGER,
    move_size TEXT,
    horizon TEXT,
    news_time TEXT,
    decided_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS universe (
    isin TEXT PRIMARY KEY,
    nse_symbol TEXT NOT NULL,
    series TEXT,
    company TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS holidays (
    day TEXT PRIMARY KEY,
    name TEXT,
    updated_at TEXT NOT NULL
);
"""

# Columns added after the first release; older databases get them on open.
SIGHTING_MIGRATIONS = {"company_id": "TEXT", "event_type": "TEXT", "event_id": "INTEGER"}
EVENT_MIGRATIONS = {"type_exchange": "TEXT"}
EVENT_COLUMNS = (
    "company_id", "isin", "nse_symbol", "bse_code", "company", "event_type", "type_exchange", "session_date",
    "in_market_hours", "news_time", "first_seen_at", "first_source", "first_run_id", "copies",
    "sources", "exchanges", "status", "backlog",
)


log = logging.getLogger(__name__)
TABLES = ("runs", "polls", "sightings", "events", "documents", "decisions", "signals")  # an order that keeps references valid
# Reference data for the trading service, rewritten by `init` from the files in data/securities
# (so not copied by `migrate`): the stocks the decider covers, and NSE's trading holidays.
REFERENCE_TABLES = ("universe", "holidays")
# The trading service's contract: a live buy or sell decision gets a row in signals, written in
# the same transaction as the decision, and on PostgreSQL a NOTIFY on this channel with the
# decision id, delivered when that transaction commits. See trading-service/README.md.
SIGNAL_ACTIONS = ("buy", "sell")
SIGNAL_MODE = "live"
SIGNAL_CHANNEL = "stonks_signals"
SIGNAL_INSERT = """INSERT INTO signals (decision_id, event_id, isin, nse_symbol, action, entry, session_date,
       confidence, move_size, horizon, news_time, decided_at, created_at)
SELECT d.id, d.event_id, e.isin, e.nse_symbol, d.action, d.entry, e.session_date,
       d.confidence, d.move_size, d.horizon, e.news_time, COALESCE(d.finished_at, ?), ?
FROM decisions d JOIN events e ON e.id = d.event_id
WHERE d.id = ?"""
DOCUMENT_COLUMNS = ("event_id", "exchange", "source", "url", "kind", "bytes", "sha256", "pages", "chars",
                    "scanned", "text", "fetched_at", "fetch_ms", "extract_ms")
DECISION_COLUMNS = (
    "event_id", "mode", "model", "prompt_version", "as_of", "entry", "series", "tradable_intraday",
    "skip_reason", "document_id", "relevant", "new_information", "event_type", "direction", "confidence",
    "move_size", "surprise_vs_last_quarter", "surprise_vs_last_year", "horizon", "key_facts", "reasoning",
    "raw_output", "error", "input_tokens", "output_tokens", "cost_usd", "action", "action_reason",
    "started_at", "document_ready_at", "llm_started_at", "llm_finished_at", "finished_at",
)
CONNECT_TIMEOUT_S = 10  # fail fast on a wrong address rather than hang for minutes
POSTGRES_DRIVER_MISSING = 'PostgreSQL needs the psycopg driver: py -m pip install "psycopg[binary]"'
Row = Mapping[str, Any]


def is_postgres_url(target: str | Path) -> bool:
    return str(target).startswith(("postgresql://", "postgres://"))


def describe_target(target: str | Path) -> str:
    """The database to show in messages: a file's full path, or a URL without its password."""
    if is_postgres_url(target):
        return re.sub(r"://([^:/@]+):[^@]*@", r"://\1:***@", str(target))
    return str(Path(target).resolve()) if str(target) != ":memory:" else ":memory:"


def _pg_type(kind: str) -> str:
    return {"TEXT": 'TEXT COLLATE "C"', "INTEGER": "BIGINT"}.get(kind, kind)


def _pg_schema(schema: str) -> str:
    """The SQLite schema in PostgreSQL types. COLLATE "C" sorts text byte by byte, like SQLite."""
    s = schema.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    s = re.sub(r"\b(run_id|event_id|first_run_id|decision_id) INTEGER\b", r"\1 BIGINT", s)
    s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s)
    return re.sub(r"\bTEXT\b", 'TEXT COLLATE "C"', s)


def _statements(script: str) -> list[str]:
    return [statement.strip() for statement in script.split(";") if statement.strip()]


class Store:
    """Runs, polls, sightings and events, in SQLite (a file or ":memory:") or PostgreSQL (a URL).

    One connection is shared by the poller's threads; every call takes self._lock, and each
    write is one transaction.
    """

    def __init__(self, target: str | Path) -> None:
        target = str(target)
        self.target = target
        self.dialect = "postgres" if is_postgres_url(target) else "sqlite"
        self._lock = threading.Lock()
        if self.dialect == "postgres":
            if psycopg is None:
                raise RuntimeError(POSTGRES_DRIVER_MISSING)
            self._conn = psycopg.connect(target, autocommit=True, row_factory=dict_row, connect_timeout=CONNECT_TIMEOUT_S)
            schema = _pg_schema(SCHEMA)
        else:
            if target != ":memory:":
                Path(target).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(target, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            schema = SCHEMA
        with self._lock, self._tx():
            # Older databases lack columns added since: add them, then the index that uses them.
            for statement in _statements(schema):
                self._run(statement)
            for table, migrations in (("sightings", SIGHTING_MIGRATIONS), ("events", EVENT_MIGRATIONS)):
                existing = set(self._column_list(table))
                for column, kind in migrations.items():
                    if column not in existing:
                        kind = _pg_type(kind) if self.dialect == "postgres" else kind
                        self._run(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self._run("CREATE INDEX IF NOT EXISTS sightings_event ON sightings(event_id)")

    # Plumbing: the only place that knows which database this is ---------------------
    # A lost connection (PostgreSQL restarted, network cut) is never repaired here: every later
    # statement fails. `lost` turns True, and the long-running commands then exit, so that
    # Docker or Kubernetes starts a fresh process with a fresh connection.
    lost = False

    def _note_failure(self) -> None:
        if self.dialect != "postgres" or self.lost:
            return
        if getattr(self._conn, "broken", False) or getattr(self._conn, "closed", False):
            self.lost = True
            log.error("lost the database connection to %s", describe_target(self.target))

    @contextmanager
    def _tx(self):
        """One transaction, committed at the end or rolled back on error. Callers hold self._lock."""
        try:
            if self.dialect == "postgres":
                with self._conn.transaction():
                    yield
            else:
                with self._conn:
                    yield
        except Exception:
            self._note_failure()
            raise

    def _run(self, sql: str, params: Iterable = ()):
        try:
            if self.dialect == "postgres":
                params = tuple(params)
                return self._conn.execute(sql.replace("?", "%s"), params if params else None)
            return self._conn.execute(sql, tuple(params))
        except Exception:
            self._note_failure()
            raise

    def _run_many(self, sql: str, rows: list[tuple]) -> None:
        if not rows:
            return
        try:
            if self.dialect == "postgres":
                with self._conn.cursor() as cursor:
                    cursor.executemany(sql.replace("?", "%s"), rows)
            else:
                self._conn.executemany(sql, rows)
        except Exception:
            self._note_failure()
            raise

    def hold_lock(self, name: str) -> bool:
        """Take a lock called `name` for as long as this connection lives; False if another
        connection holds it. PostgreSQL advisory lock, released when the process ends, even by a
        crash. SQLite has no such lock: always True."""
        if self.dialect != "postgres":
            return True
        key = int.from_bytes(hashlib.sha256(f"stonks:{name}".encode()).digest()[:8], "big", signed=True)
        with self._lock:
            row = self._run("SELECT pg_try_advisory_lock(?) AS ok", (key,)).fetchone()
        return bool(row["ok"])

    def _insert_id(self, sql: str, params: Iterable) -> int:
        if self.dialect == "postgres":
            return int(self._run(sql + " RETURNING id", params).fetchone()["id"])
        return int(self._run(sql, params).lastrowid)

    def _column_list(self, table: str) -> list[str]:
        if self.dialect == "postgres":
            rows = self._run(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position",
                (table,),
            ).fetchall()
        else:
            rows = self._run(f"PRAGMA table_info({table})").fetchall()
        return [row["name"] for row in rows]

    def column_names(self, table: str) -> list[str]:
        with self._lock:
            return self._column_list(table)

    def count(self, table: str) -> int:
        if table not in TABLES and table not in REFERENCE_TABLES:
            raise ValueError(f"unknown table {table}")
        return int(self._query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"])

    def replace_reference(self, universe: list[dict] | None, holidays: list[dict] | None) -> None:
        """Replace the universe and/or holidays tables, in one transaction, so a reader never
        sees one half-written. None leaves that table as it is.

        universe rows: isin, nse_symbol, series, company. holidays rows: day (YYYY-MM-DD), name.
        """
        now = to_iso(utcnow())
        with self._lock, self._tx():
            if universe is not None:
                self._run("DELETE FROM universe")
                self._run_many("INSERT INTO universe (isin, nse_symbol, series, company, updated_at) VALUES (?, ?, ?, ?, ?)",
                               [(r["isin"], r["nse_symbol"], r.get("series"), r.get("company"), now) for r in universe])
            if holidays is not None:
                self._run("DELETE FROM holidays")
                self._run_many("INSERT INTO holidays (day, name, updated_at) VALUES (?, ?, ?)",
                               [(r["day"], r.get("name"), now) for r in holidays])

    def universe(self) -> list[Row]:
        return self._query("SELECT * FROM universe ORDER BY nse_symbol")

    def holidays(self) -> list[Row]:
        return self._query("SELECT * FROM holidays ORDER BY day")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # Writes ------------------------------------------------------------------------
    def start_run(self, sources: Iterable[str], settings: dict | None = None) -> int:
        with self._lock, self._tx():
            return self._insert_id(
                "INSERT INTO runs (started_at, sources, settings) VALUES (?, ?, ?)",
                (to_iso(utcnow()), ",".join(sources), json.dumps(settings or {})),
            )

    def record_poll(self, run_id: int, result: PollResult, new_count: int) -> None:
        newest = max((f.published_at for f in result.filings if f.published_at), default=None)
        with self._lock, self._tx():
            self._run(
                """INSERT INTO polls (run_id, source, started_at, finished_at, status, elapsed_ms,
                       wire_bytes, body_bytes, not_modified, item_count, new_count,
                       newest_published_at, build_time, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    result.source,
                    to_iso(result.started_at),
                    to_iso(result.finished_at),
                    result.status,
                    result.elapsed_ms,
                    result.wire_bytes,
                    result.body_bytes,
                    int(result.not_modified),
                    len(result.filings),
                    new_count,
                    to_iso(newest),
                    to_iso(result.build_time),
                    result.error,
                ),
            )

    def record_sightings(self, run_id: int, filings: Iterable[Filing], detected_at, backlog: bool) -> int:
        rows = [
            (
                run_id,
                f.source,
                f.exchange,
                f.source_id,
                f.match_key,
                f.company,
                f.company_key,
                f.symbol,
                f.isin,
                f.subject,
                f.headline,
                f.attachment_url,
                to_iso(f.published_at),
                to_iso(f.filed_at),
                to_iso(detected_at),
                int(backlog),
            )
            for f in filings
        ]
        if not rows:
            return 0
        sql = """INSERT INTO sightings (run_id, source, exchange, source_id, match_key,
                     company, company_key, symbol, isin, subject, headline, attachment_url,
                     published_at, filed_at, detected_at, backlog)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                 ON CONFLICT DO NOTHING"""
        with self._lock, self._tx():
            return sum(max(self._run(sql, row).rowcount, 0) for row in rows)

    # Events ------------------------------------------------------------------------
    def get_event(self, event_id: int) -> Row | None:
        rows = self._query("SELECT * FROM events WHERE id = ?", (event_id,))
        return rows[0] if rows else None

    def linked_event(self, exchange: str, source_id: str) -> Row | None:
        """The event an earlier sighting of this exact item (same exchange, file and timestamp) belongs to."""
        rows = self._query(
            """SELECT e.* FROM sightings s JOIN events e ON e.id = s.event_id
               WHERE s.exchange = ? AND s.source_id = ? ORDER BY s.id LIMIT 1""",
            (exchange, source_id),
        )
        return rows[0] if rows else None

    def find_events(self, company_id: str, session_date: str) -> list[Row]:
        return self._query(
            "SELECT * FROM events WHERE company_id = ? AND session_date = ? ORDER BY id", (company_id, session_date)
        )

    def create_event(self, **fields) -> int:
        unknown = set(fields) - set(EVENT_COLUMNS)
        if unknown:
            raise ValueError(f"unknown event fields: {sorted(unknown)}")
        now = to_iso(utcnow())
        columns = [*fields, "created_at", "updated_at"]
        with self._lock, self._tx():
            return self._insert_id(
                f"INSERT INTO events ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                (*fields.values(), now, now),
            )

    def update_event(self, event_id: int, **fields) -> None:
        unknown = set(fields) - set(EVENT_COLUMNS)
        if unknown:
            raise ValueError(f"unknown event fields: {sorted(unknown)}")
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._lock, self._tx():
            self._run(
                f"UPDATE events SET {assignments}, updated_at = ? WHERE id = ?",
                (*fields.values(), to_iso(utcnow()), event_id),
            )

    def set_sighting_events(self, run_id: int, links: list[tuple[str, str, int, str, str]]) -> None:
        """links: (source, source_id, event_id, company_id, event_type)."""
        if not links:
            return
        with self._lock, self._tx():
            self._run_many(
                """UPDATE sightings SET event_id = ?, company_id = ?, event_type = ?
                   WHERE run_id = ? AND source = ? AND source_id = ?""",
                [(event_id, company_id, event_type, run_id, source, source_id)
                 for source, source_id, event_id, company_id, event_type in links],
            )

    def clear_events(self, from_run: int | None = None) -> None:
        """Delete events and unlink sightings, for all runs or for one run and every later run.

        Later runs go too because their sightings can belong to events an earlier run created.
        """
        with self._lock, self._tx():
            if from_run is None:
                self._run("DELETE FROM events")
                self._run("UPDATE sightings SET event_id = NULL, company_id = NULL, event_type = NULL")
            else:
                self._run("DELETE FROM events WHERE first_run_id >= ?", (from_run,))
                self._run(
                    "UPDATE sightings SET event_id = NULL, company_id = NULL, event_type = NULL WHERE run_id >= ?",
                    (from_run,),
                )

    # Documents and decisions ---------------------------------------------------------
    def _insert(self, table: str, allowed: tuple[str, ...], fields: dict) -> int:
        unknown = set(fields) - set(allowed)
        if unknown:
            raise ValueError(f"unknown {table} fields: {sorted(unknown)}")
        with self._lock, self._tx():
            return self._insert_row(table, fields)

    def _insert_row(self, table: str, fields: dict) -> int:
        """The INSERT itself. Callers hold self._lock, inside a transaction."""
        columns = list(fields)
        return self._insert_id(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
            tuple(fields.values()),
        )

    def save_document(self, **fields) -> int:
        return self._insert("documents", DOCUMENT_COLUMNS, fields)

    def document_for_event(self, event_id: int) -> Row | None:
        rows = self._query("SELECT * FROM documents WHERE event_id = ? ORDER BY id DESC LIMIT 1", (event_id,))
        return rows[0] if rows else None

    def save_decision(self, **fields) -> int:
        """Save a decision. A live buy or sell also gets its signals row in the same transaction,
        so the trading service never sees one without the other, and on PostgreSQL a NOTIFY that
        PostgreSQL delivers only once the transaction commits."""
        unknown = set(fields) - set(DECISION_COLUMNS)
        if unknown:
            raise ValueError(f"unknown decisions fields: {sorted(unknown)}")
        with self._lock, self._tx():
            decision_id = self._insert_row("decisions", fields)
            if fields.get("mode") == SIGNAL_MODE and fields.get("action") in SIGNAL_ACTIONS:
                now = to_iso(utcnow())
                if self._run(SIGNAL_INSERT, (now, now, decision_id)).rowcount and self.dialect == "postgres":
                    self._run("SELECT pg_notify(?, ?)", (SIGNAL_CHANNEL, str(decision_id)))
            return decision_id

    def signals(self, since: str | None = None) -> list[Row]:
        """Signals for the trading service, oldest first; created on or after `since` (ISO UTC) if given."""
        if since is None:
            return self._query("SELECT * FROM signals ORDER BY id")
        return self._query("SELECT * FROM signals WHERE created_at >= ? ORDER BY id", (since,))

    def find_decision(self, event_id: int, mode: str, model: str, prompt_version: str) -> Row | None:
        rows = self._query(
            "SELECT * FROM decisions WHERE event_id = ? AND mode = ? AND model = ? AND prompt_version = ?",
            (event_id, mode, model, prompt_version),
        )
        return rows[0] if rows else None

    def session_actions(self, company_id: str, session_date: str, mode: str, model: str, prompt_version: str) -> list[Row]:
        """Buy and sell decisions already taken for a company's events in one trading session."""
        return self._query(
            "SELECT d.id, d.event_id, d.action, d.as_of, e.news_time FROM decisions d JOIN events e ON e.id = d.event_id "
            "WHERE e.company_id = ? AND e.session_date = ? AND d.mode = ? AND d.model = ? AND d.prompt_version = ? "
            "AND d.action IN ('buy', 'sell') ORDER BY d.as_of, e.news_time, d.event_id",
            (company_id, session_date, mode, model, prompt_version),
        )

    # The live queue: events.status goes new -> deciding -> decided (or failed, out_of_scope).
    # The tracker still attaches late copies to a claimed event but never reopens it.
    def claim_event(self, event_id: int) -> bool:
        """Take a new event for deciding. Only one caller can win, across threads and processes."""
        with self._lock, self._tx():
            cursor = self._run("UPDATE events SET status = 'deciding', updated_at = ? WHERE id = ? AND status = 'new'",
                               (to_iso(utcnow()), event_id))
            return cursor.rowcount == 1

    def set_event_status(self, event_id: int, status: str, expect: str | None = None) -> bool:
        sql, params = "UPDATE events SET status = ?, updated_at = ? WHERE id = ?", [status, to_iso(utcnow()), event_id]
        if expect is not None:
            sql += " AND status = ?"
            params.append(expect)
        with self._lock, self._tx():
            return self._run(sql, tuple(params)).rowcount == 1

    def release_stale_claims(self, before: str, keep: set[int] | frozenset = frozenset()) -> list[int]:
        """Put events claimed before `before` (ISO UTC) back to new: their decider probably died.
        `keep`: events this process is still working on."""
        rows = self._query("SELECT id FROM events WHERE status = 'deciding' AND updated_at < ?", (before,))
        released = []
        for row in rows:
            if row["id"] not in keep and self.set_event_status(row["id"], "new", expect="deciding"):
                released.append(row["id"])
        return released

    def pending_events(self, since_session: str) -> list[Row]:
        """New (not routine, not yet claimed) events for sessions on or after since_session."""
        return self._query("SELECT * FROM events WHERE status = 'new' AND session_date >= ? ORDER BY news_time, id",
                           (since_session,))

    def spent_since(self, since: str, mode: str = "live") -> float:
        rows = self._query("SELECT SUM(cost_usd) AS spent FROM decisions WHERE mode = ? AND started_at >= ?",
                           (mode, since))
        return float(rows[0]["spent"] or 0.0) if rows else 0.0

    def decisions_since(self, since: str, mode: str = "live", model: str | None = None) -> list[Row]:
        sql, params = "SELECT * FROM decisions WHERE mode = ? AND started_at >= ?", [mode, since]
        if model:
            sql += " AND model = ?"
            params.append(model)
        return self._query(sql + " ORDER BY id", tuple(params))

    def decisions_for_runs(self, from_run: int | None = None) -> int:
        """How many decisions refer to events first seen in from_run or later (all runs if None)."""
        rows = self._query(
            "SELECT COUNT(*) AS n FROM decisions d JOIN events e ON e.id = d.event_id WHERE e.first_run_id >= ?",
            (from_run or 0,))
        return int(rows[0]["n"]) if rows else 0

    def delete_decisions_for_runs(self, from_run: int | None = None) -> int:
        """Delete the decisions, signals and documents of events first seen in from_run or later."""
        with self._lock, self._tx():
            subquery = "SELECT id FROM events WHERE first_run_id >= ?"
            self._run(f"DELETE FROM signals WHERE event_id IN ({subquery})", (from_run or 0,))
            removed = self._run(f"DELETE FROM decisions WHERE event_id IN ({subquery})", (from_run or 0,)).rowcount
            self._run(f"DELETE FROM documents WHERE event_id IN ({subquery})", (from_run or 0,))
            return removed

    def delete_decision(self, decision_id: int) -> None:
        with self._lock, self._tx():
            self._run("DELETE FROM signals WHERE decision_id = ?", (decision_id,))
            self._run("DELETE FROM decisions WHERE id = ?", (decision_id,))

    def decisions(self, mode: str | None = None, model: str | None = None) -> list[Row]:
        sql, params = "SELECT * FROM decisions WHERE 1 = 1", []
        if mode:
            sql += " AND mode = ?"
            params.append(mode)
        if model:
            sql += " AND model = ?"
            params.append(model)
        return self._query(sql + " ORDER BY id", tuple(params))

    def event_copies(self, event_id: int) -> list[Row]:
        """Every sighting linked to an event, in the order they were seen."""
        return self._query("SELECT * FROM sightings WHERE event_id = ? ORDER BY detected_at, id", (event_id,))

    def company_events(self, company_id: str, since: str, before: str, exclude_id: int | None = None) -> list[Row]:
        """A company's events with news_time in [since, before), oldest first."""
        return self._query(
            "SELECT * FROM events WHERE company_id = ? AND id <> ? AND news_time >= ? AND news_time < ? "
            "ORDER BY news_time, id",
            (company_id, exclude_id or 0, since, before),
        )

    def events(self, run_id: int | None = None) -> list[Row]:
        if run_id is None:
            return self._query("SELECT * FROM events ORDER BY news_time, id")
        return self._query("SELECT * FROM events WHERE first_run_id = ? ORDER BY news_time, id", (run_id,))

    # Reads -------------------------------------------------------------------------
    def _query(self, sql: str, params: tuple = ()) -> list[Row]:
        with self._lock:
            return list(self._run(sql, params).fetchall())

    def runs(self) -> list[Row]:
        return self._query("SELECT * FROM runs ORDER BY id")

    def run(self, run_id: int) -> Row | None:
        rows = self._query("SELECT * FROM runs WHERE id = ?", (run_id,))
        return rows[0] if rows else None

    def latest_run_id(self) -> int | None:
        rows = self._query("SELECT MAX(id) AS id FROM runs")
        return rows[0]["id"] if rows and rows[0]["id"] is not None else None

    def polls(self, run_id: int) -> list[Row]:
        return self._query("SELECT * FROM polls WHERE run_id = ? ORDER BY started_at, id", (run_id,))

    def sightings(self, run_id: int) -> list[Row]:
        return self._query("SELECT * FROM sightings WHERE run_id = ? ORDER BY detected_at, id", (run_id,))


def copy_database(source: Store, target: Store, replace: bool = False) -> dict[str, int]:
    """Copy every table from one store to another, keeping ids, in one transaction.

    The target must be empty unless replace is set, which empties it first. Returns the row
    count of each table in the target afterwards.
    """
    if not replace:
        filled = {table: target.count(table) for table in TABLES if target.count(table)}
        if filled:
            raise ValueError(f"the target already has rows: {filled}")
    plan = []
    for table in TABLES:
        wanted = set(target.column_names(table))
        columns = [c for c in source.column_names(table) if c in wanted]
        rows = source._query(f"SELECT {', '.join(columns)} FROM {table} ORDER BY id")
        plan.append((table, columns, [tuple(row[c] for c in columns) for row in rows]))
    with target._lock, target._tx():
        if replace:
            for table in reversed(TABLES):
                target._run(f"DELETE FROM {table}")
        for table, columns, rows in plan:
            target._run_many(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})", rows)
        if target.dialect == "postgres":  # carry on numbering after the copied ids
            for table in TABLES:
                target._run(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                            f"COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)")
    return {table: target.count(table) for table in TABLES}
