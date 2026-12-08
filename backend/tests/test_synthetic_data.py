import sqlite3
from pathlib import Path

import pytest

from app.db.connection import analytics_connection
from app.synthetic.generate import generate_dataset
from app.synthetic.validate import run_all_checks


@pytest.fixture(scope="module")
def generated_dbs(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    base = tmp_path_factory.mktemp("synth")
    a_db = base / "analytics.db"
    r_db = base / "responses.db"
    generate_dataset(a_db, r_db, seed=42)
    return a_db, r_db


def test_invariants_and_patterns_pass(generated_dbs: tuple[Path, Path]) -> None:
    a_db, r_db = generated_dbs
    report = run_all_checks(a_db, r_db)
    failed = [c for c in report.checks if not c.passed]
    assert report.passed, f"Failed checks: {failed}"


def test_analytics_connection_is_read_only(generated_dbs: tuple[Path, Path]) -> None:
    a_db, _ = generated_dbs
    with analytics_connection(a_db) as conn:
        count = conn.execute("SELECT COUNT(*) FROM form_submissions").fetchone()[0]
        assert count == 3000
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM customers")


def test_generator_is_deterministic(tmp_path: Path, generated_dbs: tuple[Path, Path]) -> None:
    a1, r1 = generated_dbs
    a2 = tmp_path / "analytics2.db"
    r2 = tmp_path / "responses2.db"
    generate_dataset(a2, r2, seed=42)

    with analytics_connection(a1) as c1, analytics_connection(a2) as c2:
        e1 = c1.execute(
            "SELECT event_id, submission_id, sequence_no, event_type, field_id, occurred_at, duration_ms FROM analytics_events ORDER BY event_id"
        ).fetchall()
        e2 = c2.execute(
            "SELECT event_id, submission_id, sequence_no, event_type, field_id, occurred_at, duration_ms FROM analytics_events ORDER BY event_id"
        ).fetchall()
        assert [tuple(r) for r in e1] == [tuple(r) for r in e2]

    with sqlite3.connect(r1) as rc1, sqlite3.connect(r2) as rc2:
        rows1 = rc1.execute("SELECT * FROM field_responses ORDER BY submission_id, field_id").fetchall()
        rows2 = rc2.execute("SELECT * FROM field_responses ORDER BY submission_id, field_id").fetchall()
        assert rows1 == rows2
