"""SQLite (WAL) access and numbered migrations from app/migrations/NNN_*.sql.

Usage:
    from app import db
    with db.tx() as conn:
        conn.execute("UPDATE ...")
    rows = db.query("SELECT * FROM jobs WHERE state = ?", ("queued",))

Every call opens a short-lived connection; sqlite3 is fast enough for this app
and short connections are safe across threads and the asyncio loop.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.config import get_config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
_init_lock = threading.Lock()
_db_path_override: Path | None = None


def set_db_path(path: Path | None) -> None:
    """For tests: use a different database file (None = from config)."""
    global _db_path_override
    _db_path_override = path


def db_path() -> Path:
    return _db_path_override or get_config().db_path


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """Connection inside a transaction (BEGIN IMMEDIATE ... COMMIT/ROLLBACK)."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def query(sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
    conn = connect()
    try:
        return conn.execute(sql, params).fetchall()
    except OverflowError:
        # A parameter beyond SQLite's 64-bit INTEGER (e.g. id 999…9 from a URL)
        # cannot equal any stored value, so the honest answer is "no rows".
        return []
    finally:
        conn.close()


def query_one(sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | dict = ()) -> int:
    """Run one statement in its own transaction; returns lastrowid."""
    with tx() as conn:
        cur = conn.execute(sql, params)
        return cur.lastrowid or 0


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    return json.loads(value)


def migration_files() -> list[tuple[int, Path]]:
    found: list[tuple[int, Path]] = []
    for p in MIGRATIONS_DIR.iterdir():
        m = _MIGRATION_RE.match(p.name)
        if m:
            found.append((int(m.group(1)), p))
    found.sort()
    numbers = [n for n, _ in found]
    if len(numbers) != len(set(numbers)):
        raise RuntimeError("Duplicate migration numbers")
    return found


def schema_version(conn: sqlite3.Connection | None = None) -> int:
    own = conn is None
    conn = conn or connect()
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        if own:
            conn.close()


def _applied_migrations(conn: sqlite3.Connection) -> set[int]:
    """Numbers of applied migrations (table schema_migrations).

    Older databases tracked only PRAGMA user_version; on first run every migration up
    to that version is recorded as applied.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(number INTEGER PRIMARY KEY, applied_at REAL NOT NULL)"
    )
    applied = {int(r[0]) for r in conn.execute("SELECT number FROM schema_migrations")}
    legacy = schema_version(conn)
    if not applied and legacy:
        for number, _ in migration_files():
            if number <= legacy:
                conn.execute(
                    "INSERT INTO schema_migrations (number, applied_at) VALUES (?, 0)", (number,)
                )
                applied.add(number)
    return applied


def init() -> int:
    """Apply every migration not yet applied, in number order.

    Migrations are tracked one by one, so a lower number merged after a higher one
    (parallel branches) still runs. user_version mirrors the highest applied number.
    """
    with _init_lock:
        conn = connect()
        _make_private(db_path())
        try:
            applied = _applied_migrations(conn)
            for number, path in migration_files():
                if number in applied:
                    continue
                sql = path.read_text(encoding="utf-8")
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for statement in _split_sql(sql):
                        conn.execute(statement)
                    conn.execute(
                        "INSERT INTO schema_migrations (number, applied_at) "
                        "VALUES (?, strftime('%s','now'))",
                        (number,),
                    )
                    highest = max(applied | {number})
                    conn.execute(f"PRAGMA user_version = {highest:d}")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
                applied.add(number)
            return max(applied, default=0)
        finally:
            conn.close()


def _make_private(path: Path) -> None:
    """Data folder 0700, database and its WAL files 0600: history, links and library
    paths are nobody else's business on a shared machine."""
    path.parent.chmod(0o700)
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if p.exists():
            p.chmod(0o600)


def _split_sql(sql: str) -> list[str]:
    """Split a migration into statements (handles triggers with BEGIN...END)."""
    statements: list[str] = []
    buf: list[str] = []
    for line in sql.splitlines():
        stripped = line.split("--", 1)[0].rstrip()
        if not stripped and not buf:
            continue
        buf.append(line)
        candidate = "\n".join(buf)
        if stripped.endswith(";") and sqlite3.complete_statement(candidate):
            statements.append(candidate.strip())
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements
