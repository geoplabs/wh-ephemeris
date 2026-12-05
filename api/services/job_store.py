"""SQLite-backed job metadata for asynchronous report rendering.

The report API and its renderer may run in different Uvicorn worker processes.
An in-memory dictionary made a report disappear as soon as a request was routed
to another process (or the server restarted), even though its PDF still existed.
SQLite gives those processes a shared, durable job index without adding a
service dependency. Set ``REPORT_JOB_STORE_PATH`` to a persistent path visible
to all processes on the same host; by default it lives under
``$HOME/data/report-state``.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional


def _default_db_path() -> Path:
    configured = os.getenv("REPORT_JOB_STORE_PATH")
    if configured:
        return Path(configured).expanduser()
    return Path(os.getenv("HOME", "/opt/app")) / "data" / "report-state" / "report_jobs.sqlite3"


class JobStore:
    """Process-safe report job metadata store backed by SQLite."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else _default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(str(self.db_path), timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS report_jobs (
                    report_id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    heartbeat_at REAL,
                    career_report_json TEXT
                )
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(report_jobs)").fetchall()
            }
            if "heartbeat_at" not in columns:
                try:
                    connection.execute(
                        "ALTER TABLE report_jobs ADD COLUMN heartbeat_at REAL"
                    )
                except sqlite3.OperationalError as exc:
                    # Multiple API workers can initialize the same database
                    # concurrently during rollout.
                    if "duplicate column name" not in str(exc).casefold():
                        raise
            if "career_report_json" not in columns:
                try:
                    connection.execute(
                        "ALTER TABLE report_jobs ADD COLUMN career_report_json TEXT"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc).casefold():
                        raise
            connection.execute(
                "CREATE INDEX IF NOT EXISTS ix_report_jobs_status ON report_jobs(status)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS ix_report_jobs_heartbeat "
                "ON report_jobs(status, heartbeat_at)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS report_outputs ("
                "report_id TEXT NOT NULL, output_type TEXT NOT NULL, payload_json TEXT NOT NULL, "
                "PRIMARY KEY(report_id, output_type))"
            )

    def _hash(self, payload: dict) -> str:
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def get(self, rid: str) -> Optional[dict]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT metadata_json FROM report_jobs WHERE report_id = ?", (rid,)
            ).fetchone()
        return json.loads(row["metadata_json"]) if row else None

    def find_by_fingerprint(self, fprint: str) -> Optional[str]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT report_id FROM report_jobs WHERE fingerprint = ?", (fprint,)
            ).fetchone()
        return row["report_id"] if row else None

    def create(
        self,
        payload: dict,
        idempotency_key: Optional[str],
        *,
        request_fingerprint: Optional[str] = None,
    ) -> str:
        """Create a queued job, returning the prior ID for an identical request."""

        # Products that generate nondeterministic prose can supply an identity
        # derived from the original request, rather than from generated output.
        fingerprint = request_fingerprint or self._hash(
            {"payload": payload, "idk": idempotency_key or ""}
        )
        report_id = f"rpt_{uuid.uuid4().hex[:18]}"
        now = time.time()
        metadata = {
            "status": "queued",
            "payload": payload,
            "product": payload.get("product"),
            "created_at": now,
            "fingerprint": fingerprint,
            "file_path": None,
            "error": None,
        }

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT report_id, metadata_json FROM report_jobs WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
            if existing:
                metadata = json.loads(existing["metadata_json"])
                if metadata.get("status") == "error":
                    # Retry a failed job from the fresh request payload. Its
                    # prior validated JSON may belong to an incomplete attempt.
                    metadata.update({
                        "status": "queued",
                        "payload": payload,
                        "product": payload.get("product"),
                        "created_at": now,
                        "file_path": None,
                        "error": None,
                        "download_url": None,
                        "storage_key": None,
                        "owner_segment": None,
                    })
                    connection.execute(
                        "UPDATE report_jobs SET status = 'queued', metadata_json = ?, career_report_json = NULL "
                        "WHERE report_id = ?",
                        (
                            json.dumps(metadata, separators=(",", ":"), default=str),
                            existing["report_id"],
                        ),
                    )
                    connection.execute(
                        "DELETE FROM report_outputs WHERE report_id = ?",
                        (existing["report_id"],),
                    )
                connection.commit()
                return existing["report_id"]
            connection.execute(
                "INSERT INTO report_jobs(report_id, fingerprint, status, metadata_json) "
                "VALUES (?, ?, ?, ?)",
                (
                    report_id,
                    fingerprint,
                    "queued",
                    json.dumps(metadata, separators=(",", ":"), default=str),
                ),
            )
            connection.commit()
        return report_id

    def update(self, rid: str, **patch: Any) -> None:
        """Atomically update job metadata from the API or renderer process."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT metadata_json FROM report_jobs WHERE report_id = ?", (rid,)
            ).fetchone()
            if not row:
                connection.commit()
                return
            metadata = json.loads(row["metadata_json"])
            metadata.update(patch)
            status = metadata.get("status", "queued")
            connection.execute(
                "UPDATE report_jobs SET status = ?, metadata_json = ? WHERE report_id = ?",
                (
                    status,
                    json.dumps(metadata, separators=(",", ":"), default=str),
                    rid,
                ),
            )
            connection.commit()

    def claim(self, rid: str) -> bool:
        """Atomically move a queued job to processing in only one worker."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT metadata_json FROM report_jobs WHERE report_id = ? AND status = 'queued'",
                (rid,),
            ).fetchone()
            if not row:
                connection.commit()
                return False
            metadata = json.loads(row["metadata_json"])
            metadata["status"] = "processing"
            now = time.time()
            connection.execute(
                "UPDATE report_jobs SET status = 'processing', metadata_json = ?, heartbeat_at = ? "
                "WHERE report_id = ? AND status = 'queued'",
                (json.dumps(metadata, separators=(",", ":"), default=str), now, rid),
            )
            claimed = connection.total_changes > 0
            connection.commit()
        return claimed

    def heartbeat(self, rid: str) -> None:
        """Refresh a processing lease without rewriting its report payload."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE report_jobs SET heartbeat_at = ? "
                "WHERE report_id = ? AND status = 'processing'",
                (time.time(), rid),
            )

    def store_career_report_json(self, rid: str, report_json: dict) -> None:
        """Persist the validated JSON separately from frequently read job state."""
        serialized = json.dumps(report_json, separators=(",", ":"), default=str)
        with self._connect() as connection:
            connection.execute(
                "UPDATE report_jobs SET career_report_json = ? WHERE report_id = ?",
                (serialized, rid),
            )

    def get_career_report_json(self, rid: str) -> Optional[dict]:
        """Load validated report content only for its dedicated download route."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT career_report_json FROM report_jobs WHERE report_id = ?",
                (rid,),
            ).fetchone()
        if not row or not row["career_report_json"]:
            return None
        return json.loads(row["career_report_json"])

    def store_report_output(self, rid: str, output_type: str, output: dict) -> None:
        """Persist a structured report output independently from job metadata."""

        serialized = json.dumps(output, separators=(",", ":"), default=str)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO report_outputs(report_id, output_type, payload_json) "
                "VALUES (?, ?, ?) ON CONFLICT(report_id, output_type) "
                "DO UPDATE SET payload_json = excluded.payload_json",
                (rid, output_type, serialized),
            )

    def get_report_output(self, rid: str, output_type: str) -> Optional[dict]:
        """Load one typed structured output for a report job."""

        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM report_outputs "
                "WHERE report_id = ? AND output_type = ?",
                (rid, output_type),
            ).fetchone()
        if not row or not row["payload_json"]:
            return None
        return json.loads(row["payload_json"])

    def requeue_stale_processing(self, stale_after_seconds: float = 120) -> list[str]:
        """Recover jobs whose worker stopped refreshing its processing lease."""
        cutoff = time.time() - max(1.0, stale_after_seconds)
        recovered: list[str] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT report_id, metadata_json FROM report_jobs "
                "WHERE status = 'processing' AND (heartbeat_at IS NULL OR heartbeat_at < ?)",
                (cutoff,),
            ).fetchall()
            for row in rows:
                metadata = json.loads(row["metadata_json"])
                metadata["status"] = "queued"
                connection.execute(
                    "UPDATE report_jobs SET status = 'queued', metadata_json = ?, heartbeat_at = NULL "
                    "WHERE report_id = ? AND status = 'processing'",
                    (
                        json.dumps(metadata, separators=(",", ":"), default=str),
                        row["report_id"],
                    ),
                )
                recovered.append(row["report_id"])
            connection.commit()
        return recovered

    def queued_ids(self) -> list[str]:
        """Return queued jobs so a process restart can repopulate its local queue."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT report_id FROM report_jobs WHERE status = 'queued' ORDER BY rowid"
            ).fetchall()
        return [row["report_id"] for row in rows]

    def restore_completed_file(self, rid: str, file_path: str) -> Optional[dict]:
        """Re-index an existing PDF left by a pre-persistence in-memory job."""

        path = Path(file_path)
        if not path.is_file():
            return None
        fingerprint = f"recovered-local-pdf:{rid}"
        metadata = {
            "status": "done",
            "payload": None,
            "created_at": path.stat().st_ctime,
            "fingerprint": fingerprint,
            "file_path": str(path),
            "error": None,
            "download_url": None,
            "storage_key": None,
        }
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO report_jobs(report_id, fingerprint, status, metadata_json) "
                "VALUES (?, ?, 'done', ?)",
                (rid, fingerprint, json.dumps(metadata, separators=(",", ":"))),
            )
        return self.get(rid)


# Shared by API routes and the in-process worker; SQLite makes the underlying
# records visible across Uvicorn worker processes as well.
STORE = JobStore()
