import json
import os
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

from models import Job, Status


DEFAULT_DB_PATH = Path(__file__).with_name("gridforge.db")


def database_path() -> Path:
    return Path(os.getenv("GRIDFORGE_DB_PATH", DEFAULT_DB_PATH))


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(database_path())
    connection.row_factory = sqlite3.Row
    return connection


def check_health() -> bool:
    try:
        with get_connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
            ).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def init_db() -> None:
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                gpu_type TEXT NOT NULL,
                gpus INTEGER NOT NULL,
                priority INTEGER NOT NULL,
                sim TEXT NOT NULL,
                created_at REAL NOT NULL,
                error TEXT,
                attempts INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(jobs)").fetchall()
        }
        if "attempts" not in columns:
            connection.execute(
                "ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0"
            )


def save_job(job: Job) -> None:
    init_db()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO jobs
                (id, status, gpu_type, gpus, priority, sim, created_at, error, attempts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.id,
                job.status.value,
                job.gpu_type,
                job.gpus,
                job.priority,
                json.dumps(job.sim),
                job.created_at,
                job.error,
                job.attempts,
            ),
        )


def get_job(job_id: str) -> Optional[Job]:
    init_db()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()

    if row is None:
        return None

    return _job_from_row(row)


def list_queued_jobs() -> List[Job]:
    init_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM jobs
            WHERE status = ?
            ORDER BY priority DESC, created_at ASC, rowid ASC
            """,
            ("queued",),
        ).fetchall()

    return [_job_from_row(row) for row in rows]


def list_jobs(limit: int = 100) -> List[Job]:
    init_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM jobs
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [_job_from_row(row) for row in rows]


def job_counts_by_status() -> Dict[str, int]:
    init_db()
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT status, COUNT(*) AS count FROM jobs GROUP BY status"
        ).fetchall()
    counts = {status.value: 0 for status in Status}
    counts.update({row["status"]: row["count"] for row in rows})
    return counts


def recover_interrupted_jobs() -> List[Job]:
    init_db()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE jobs
            SET status = 'queued'
            WHERE status IN ('scheduled', 'running')
            """
        )

    return list_queued_jobs()


def _job_from_row(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        status=row["status"],
        gpu_type=row["gpu_type"],
        gpus=row["gpus"],
        priority=row["priority"],
        sim=json.loads(row["sim"]),
        created_at=row["created_at"],
        error=row["error"],
        attempts=row["attempts"],
    )
