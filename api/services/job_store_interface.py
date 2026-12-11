"""Storage contract shared by local and durable report-job backends."""

from __future__ import annotations

from typing import Any, Optional, Protocol


class ReportJobStore(Protocol):
    """Operations used by report submission, polling, and worker adapters."""

    def get(self, rid: str) -> Optional[dict]: ...

    def find_by_fingerprint(self, fprint: str) -> Optional[str]: ...

    def list_for_owner(
        self,
        owner_scope_hash: str,
        *,
        limit: int = 25,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]: ...

    def create(
        self,
        payload: dict,
        idempotency_key: Optional[str],
        *,
        request_fingerprint: Optional[str] = None,
    ) -> str: ...

    def update(
        self, rid: str, *, lease_token: str | None = None, **patch: Any
    ) -> None: ...

    def claim(self, rid: str, *, lease_token: str | None = None) -> bool: ...

    def heartbeat(self, rid: str, *, lease_token: str | None = None) -> bool: ...

    def get_worker_state(self, rid: str) -> Optional[dict[str, Any]]: ...

    def fail_attempt(
        self,
        rid: str,
        *,
        lease_token: str,
        error: str,
        terminal: bool,
        max_attempts: int = 5,
    ) -> None: ...

    def requeue_stale_processing(self, stale_after_seconds: float = 120) -> list[str]: ...

    def queued_ids(self) -> list[str]: ...

    def store_career_report_json(
        self,
        rid: str,
        report_json: dict,
        *,
        lease_token: str | None = None,
    ) -> None: ...

    def get_career_report_json(self, rid: str) -> Optional[dict]: ...

    def store_report_output(
        self,
        rid: str,
        output_type: str,
        output: dict,
        *,
        lease_token: str | None = None,
    ) -> None: ...

    def get_report_output(self, rid: str, output_type: str) -> Optional[dict]: ...

    def restore_completed_file(self, rid: str, file_path: str) -> Optional[dict]: ...
