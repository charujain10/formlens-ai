"""SQLite connection helpers.

Separation of concerns
----------------------
* ``connect_analytics(read_only=True)`` is the ONLY connection the analytics
  layer (and, later, the Gemini agent tools) will use.
* ``responses.db`` (synthetic electrical readings / observations) has no
  read helper here on purpose. Only the synthetic data generator writes it,
  and only the data-quality checker attaches it, to verify the separation.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from app.core.config import get_settings

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
ANALYTICS_SCHEMA = SCHEMA_DIR / "analytics.sql"
RESPONSES_SCHEMA = SCHEMA_DIR / "responses.sql"


def _ro_uri(path: Path) -> str:
    return f"file:{quote(path.resolve().as_posix())}?mode=ro"


def connect_analytics(path: Path, *, read_only: bool = True) -> sqlite3.Connection:
    """Open analytics.db. Read-only by default so analytics code cannot mutate data."""
    if not path.exists():
        raise FileNotFoundError(
            f"Analytics database not found at {path}. "
            "Generate it with: python -m app.synthetic.generate"
        )
    if read_only:
        conn = sqlite3.connect(_ro_uri(path), uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_database(path: Path, schema_file: Path) -> sqlite3.Connection:
    """Create a fresh database file from a schema script (used by the generator)."""
    if path.exists():
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(schema_file.read_text(encoding="utf-8"))
    return conn


def readonly_uri(path: Path) -> str:
    """Read-only SQLite URI (used by the data-quality checker for ATTACH)."""
    return _ro_uri(path)


@contextmanager
def analytics_connection(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager opening analytics.db in read-only mode."""
    target = path if path is not None else get_settings().analytics_db
    conn = connect_analytics(target, read_only=True)
    try:
        yield conn
    finally:
        conn.close()
