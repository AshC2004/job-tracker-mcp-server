import importlib

import pytest


@pytest.fixture()
def app(tmp_path, monkeypatch):
    """Import main.py against a fresh temp database for each test."""
    db_path = tmp_path / "test_applications.db"
    monkeypatch.setenv("JOB_TRACKER_DB_PATH", str(db_path))

    import main as main_module

    importlib.reload(main_module)
    return main_module


def test_add_application_creates_row(app):
    result = app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    assert result["status"] == "ok"
    assert result["id"] == 1


def test_add_application_defaults_to_applied_status(app):
    app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    rows = app.list_applications.fn()
    assert rows[0]["status"] == "applied"


def test_add_application_rejects_bad_date(app):
    with pytest.raises(ValueError, match="date must be in YYYY-MM-DD format"):
        app.add_application.fn("Acme Corp", "Backend Engineer", "01-07-2026")


def test_add_application_rejects_empty_company(app):
    with pytest.raises(ValueError, match="company is required"):
        app.add_application.fn("", "Backend Engineer", "2026-07-01")


def test_add_application_rejects_empty_role(app):
    with pytest.raises(ValueError, match="role is required"):
        app.add_application.fn("Acme Corp", "", "2026-07-01")


def test_add_application_rejects_invalid_status(app):
    with pytest.raises(ValueError, match="status must be one of"):
        app.add_application.fn(
            "Acme Corp", "Backend Engineer", "2026-07-01", status="ghosted"
        )


def test_update_status_valid_transition(app):
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
    result = app.update_status.fn(added["id"], "phone_screen")
    assert result["new_status"] == "phone_screen"

    rows = app.list_applications.fn()
    assert rows[0]["status"] == "phone_screen"


def test_update_status_rejects_invalid_status(app):
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
    with pytest.raises(ValueError, match="status must be one of"):
        app.update_status.fn(added["id"], "not_a_real_status")


def test_update_status_rejects_unknown_application_id(app):
    with pytest.raises(ValueError, match="no application found with id 999"):
        app.update_status.fn(999, "offer")


def test_list_applications_filters_by_status(app):
    app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-02")
    app.update_status.fn(added["id"], "onsite")

    rows = app.list_applications.fn(status="onsite")
    assert len(rows) == 1
    assert rows[0]["company"] == "Example Inc"


def test_list_applications_orders_by_most_recent_first(app):
    app.add_application.fn("Acme Corp", "Backend Engineer", "2026-06-01")
    app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")

    rows = app.list_applications.fn()
    assert rows[0]["company"] == "Example Inc"
    assert rows[1]["company"] == "Acme Corp"


def test_add_followup_requires_existing_application(app):
    with pytest.raises(ValueError, match="no application found with id 999"):
        app.add_followup.fn(999, "2026-07-10")


def test_add_followup_creates_row(app):
    added = app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    result = app.add_followup.fn(added["id"], "2026-07-10", "check in with recruiter")
    assert result["status"] == "ok"
    assert result["id"] == 1


def test_get_pending_followups_returns_due_and_overdue(app):
    added = app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    app.add_followup.fn(added["id"], "2026-07-10", "past due")
    app.add_followup.fn(added["id"], "2026-07-15", "due today")
    app.add_followup.fn(added["id"], "2026-07-20", "not yet due")

    pending = app.get_pending_followups.fn("2026-07-15")
    notes = {row["note"] for row in pending}
    assert notes == {"past due", "due today"}


def test_get_pending_followups_excludes_done(app):
    added = app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    followup = app.add_followup.fn(added["id"], "2026-07-10", "check in")
    app.mark_followup_done.fn(followup["id"])

    pending = app.get_pending_followups.fn("2026-07-15")
    assert pending == []


def test_mark_followup_done_rejects_unknown_id(app):
    with pytest.raises(ValueError, match="no follow-up found with id 999"):
        app.mark_followup_done.fn(999)


def test_pipeline_summary_groups_by_status(app):
    app.add_application.fn("Acme Corp", "Backend Engineer", "2026-07-01")
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-02")
    app.update_status.fn(added["id"], "offer")
    app.add_application.fn("Globex", "Data Scientist", "2026-07-03")
    added2 = app.add_application.fn("Initech", "Platform Engineer", "2026-07-04")
    app.update_status.fn(added2["id"], "offer")

    summary = {row["status"]: row["count"] for row in app.pipeline_summary.fn()}
    assert summary["applied"] == 2
    assert summary["offer"] == 2


def test_update_status_rejects_backward_move(app):
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
    app.update_status.fn(added["id"], "phone_screen")
    with pytest.raises(ValueError, match="invalid transition"):
        app.update_status.fn(added["id"], "applied")


def test_update_status_rejects_same_status(app):
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
    with pytest.raises(ValueError, match="invalid transition"):
        app.update_status.fn(added["id"], "applied")


def test_update_status_allows_forward_skip(app):
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
    result = app.update_status.fn(added["id"], "onsite")
    assert result["new_status"] == "onsite"


def test_update_status_allows_rejection_any_stage(app):
    added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
    app.update_status.fn(added["id"], "technical_interview")
    result = app.update_status.fn(added["id"], "rejected")
    assert result["new_status"] == "rejected"


def test_update_status_terminal_states_are_final(app):
    for terminal in ("offer", "rejected", "withdrawn"):
        added = app.add_application.fn("Example Inc", "ML Engineer", "2026-07-01")
        app.update_status.fn(added["id"], terminal)
        with pytest.raises(ValueError, match="terminal status"):
            app.update_status.fn(added["id"], "phone_screen")


def test_init_db_enables_foreign_keys(app, monkeypatch):
    import sqlite3

    real_connect = sqlite3.connect
    observed: list[int] = []

    class ProbeConn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            cur = self._conn.execute(sql, *args)
            if sql.strip() == "PRAGMA foreign_keys = ON":
                observed.append(self._conn.execute("PRAGMA foreign_keys").fetchone()[0])
            return cur

        def __enter__(self):
            self._conn.__enter__()
            return self

        def __exit__(self, *exc):
            return self._conn.__exit__(*exc)

        def close(self):
            self._conn.close()

    def wrapped_connect(*args, **kwargs):
        return ProbeConn(real_connect(*args, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", wrapped_connect)
    app.init_db()
    assert observed == [1]  # pragma actually took effect on init_db's connection
