import json
import os
import sqlite3
from datetime import date as date_type
from contextlib import closing

from fastmcp import FastMCP

DB_PATH = os.environ.get(
    "JOB_TRACKER_DB_PATH", os.path.join(os.path.dirname(__file__), "applications.db")
)

PIPELINE_STAGES = [
    "applied",
    "phone_screen",
    "technical_interview",
    "onsite",
    "offer",
    "rejected",
    "withdrawn",
]

# Allowed forward pipeline transitions; offer/rejected/withdrawn are terminal.
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "applied": {"phone_screen", "technical_interview", "onsite", "offer", "rejected", "withdrawn"},
    "phone_screen": {"technical_interview", "onsite", "offer", "rejected", "withdrawn"},
    "technical_interview": {"onsite", "offer", "rejected", "withdrawn"},
    "onsite": {"offer", "rejected", "withdrawn"},
    "offer": set(),
    "rejected": set(),
    "withdrawn": set(),
}
TERMINAL_STAGES = {stage for stage, nxt in ALLOWED_TRANSITIONS.items() if not nxt}


mcp = FastMCP("JobTracker")


def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    return closing(conn)


def init_db() -> None:
    with _connect() as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS applications(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                date_applied TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'applied',
                job_url TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS followups(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER NOT NULL,
                follow_up_date TEXT NOT NULL,
                note TEXT DEFAULT '',
                done INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (application_id) REFERENCES applications(id)
            )
            """
        )


init_db()


def _validate_date(value: str) -> str:
    try:
        date_type.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"date must be in YYYY-MM-DD format, got {value!r}") from exc
    return value


def _validate_status(value: str) -> str:
    if value not in PIPELINE_STAGES:
        raise ValueError(
            f"status must be one of {PIPELINE_STAGES}, got {value!r}"
        )
    return value


def _require_non_empty(value: str, field_name: str) -> str:
    if not value.strip():
        raise ValueError(f"{field_name} is required")
    return value


def _get_status(conn: sqlite3.Connection, application_id: int) -> str | None:
    row = conn.execute(
        "SELECT status FROM applications WHERE id = ?", (application_id,)
    ).fetchone()
    return None if row is None else row[0]


@mcp.tool()
def add_application(
    company: str,
    role: str,
    date_applied: str,
    status: str = "applied",
    job_url: str = "",
    notes: str = "",
) -> dict:
    """Add a new job application to the tracker."""
    company = _require_non_empty(company, "company")
    role = _require_non_empty(role, "role")
    date_applied = _validate_date(date_applied)
    status = _validate_status(status)

    with _connect() as conn, conn:
        cur = conn.execute(
            """
            INSERT INTO applications(company, role, date_applied, status, job_url, notes)
            VALUES (?,?,?,?,?,?)
            """,
            (company, role, date_applied, status, job_url, notes),
        )
        return {"status": "ok", "id": cur.lastrowid}


@mcp.tool()
def update_status(application_id: int, new_status: str) -> dict:
    """Move an application forward through the pipeline (terminal states are final)."""
    new_status = _validate_status(new_status)

    with _connect() as conn, conn:
        current = _get_status(conn, application_id)
        if current is None:
            raise ValueError(f"no application found with id {application_id}")
        if current in TERMINAL_STAGES:
            raise ValueError(f"{current} is a terminal status and cannot be changed")
        if new_status not in ALLOWED_TRANSITIONS.get(current, set()):
            raise ValueError(
                f"invalid transition: {current} -> {new_status} (moves must go forward)"
            )
        conn.execute(
            "UPDATE applications SET status = ? WHERE id = ?",
            (new_status, application_id),
        )
        return {"status": "ok", "id": application_id, "new_status": new_status}


@mcp.tool()
def list_applications(status: str = "") -> list[dict]:
    """List job applications, optionally filtered by status, newest first."""
    if status:
        status = _validate_status(status)

    with _connect() as conn:
        query = """
            SELECT id, company, role, date_applied, status, job_url, notes
            FROM applications
        """
        params: list[str] = []

        if status:
            query += " WHERE status = ?"
            params.append(status)

        query += " ORDER BY date_applied DESC, id DESC"

        cur = conn.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


@mcp.tool()
def add_followup(application_id: int, follow_up_date: str, note: str = "") -> dict:
    """Schedule a follow-up reminder tied to an application."""
    follow_up_date = _validate_date(follow_up_date)

    with _connect() as conn, conn:
        if _get_status(conn, application_id) is None:
            raise ValueError(f"no application found with id {application_id}")
        cur = conn.execute(
            """
            INSERT INTO followups(application_id, follow_up_date, note)
            VALUES (?,?,?)
            """,
            (application_id, follow_up_date, note),
        )
        return {"status": "ok", "id": cur.lastrowid}


@mcp.tool()
def get_pending_followups(as_of_date: str) -> list[dict]:
    """List follow-ups due on or before the given date that are not done."""
    as_of_date = _validate_date(as_of_date)

    with _connect() as conn:
        cur = conn.execute(
            """
            SELECT f.id, f.application_id, f.follow_up_date, f.note,
                   a.company, a.role
            FROM followups f
            JOIN applications a ON a.id = f.application_id
            WHERE f.follow_up_date <= ? AND f.done = 0
            ORDER BY f.follow_up_date ASC
            """,
            (as_of_date,),
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


@mcp.tool()
def mark_followup_done(followup_id: int) -> dict:
    """Mark a follow-up reminder as completed."""
    with _connect() as conn, conn:
        row = conn.execute(
            "SELECT 1 FROM followups WHERE id = ?", (followup_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"no follow-up found with id {followup_id}")
        conn.execute("UPDATE followups SET done = 1 WHERE id = ?", (followup_id,))
        return {"status": "ok", "id": followup_id}


@mcp.tool()
def pipeline_summary() -> list[dict]:
    """Return counts of applications grouped by pipeline status."""
    with _connect() as conn:
        cur = conn.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM applications
            GROUP BY status
            ORDER BY status ASC
            """
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


@mcp.resource("pipeline://stages", mime_type="application/json")
def pipeline_stages() -> str:
    return json.dumps(PIPELINE_STAGES)


if __name__ == "__main__":
    mcp.run(show_banner=False, log_level="ERROR")
