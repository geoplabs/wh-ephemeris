"""Versioned wire and state contracts for durable, queued report jobs.

The DynamoDB adapter and opt-in API use these states while the default local
configuration continues to use the SQLite/in-process queue.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReportJobState(str, Enum):
    """Internal job states; ``dispatch_pending`` is exposed as ``queued``."""

    DISPATCH_PENDING = "dispatch_pending"
    QUEUED = "queued"
    PROCESSING = "processing"
    DONE = "done"
    ERROR = "error"

    @property
    def is_terminal(self) -> bool:
        return self in {ReportJobState.DONE, ReportJobState.ERROR}


PUBLIC_REPORT_STATUS: Dict[ReportJobState, str] = {
    ReportJobState.DISPATCH_PENDING: "queued",
    ReportJobState.QUEUED: "queued",
    ReportJobState.PROCESSING: "processing",
    ReportJobState.DONE: "done",
    ReportJobState.ERROR: "error",
}


_ALLOWED_TRANSITIONS = {
    ReportJobState.DISPATCH_PENDING: {
        ReportJobState.QUEUED,
        # SQS can deliver immediately after SendMessage, before the dispatcher
        # records the successful send on the job item.
        ReportJobState.PROCESSING,
        ReportJobState.ERROR,
    },
    ReportJobState.QUEUED: {
        ReportJobState.PROCESSING,
        ReportJobState.ERROR,
    },
    ReportJobState.PROCESSING: {
        ReportJobState.QUEUED,
        ReportJobState.DONE,
        ReportJobState.ERROR,
    },
    ReportJobState.DONE: set(),
    ReportJobState.ERROR: {ReportJobState.DISPATCH_PENDING},
}


def validate_report_job_transition(
    current: ReportJobState | str,
    target: ReportJobState | str,
    *,
    explicit_retry: bool = False,
    stale_lease_recovery: bool = False,
) -> ReportJobState:
    """Validate a conditional state transition before persisting it.

    Requeueing a processing job is reserved for stale-lease recovery. Reopening
    a terminal error is reserved for an explicit retry. A completed report is
    immutable; a new report version gets a new fingerprint and report ID.
    """

    current_state = ReportJobState(current)
    target_state = ReportJobState(target)
    if current_state == target_state:
        return target_state
    if target_state not in _ALLOWED_TRANSITIONS[current_state]:
        raise ValueError(
            f"Illegal report-job transition: {current_state.value} -> {target_state.value}"
        )
    if (
        current_state == ReportJobState.PROCESSING
        and target_state == ReportJobState.QUEUED
        and not stale_lease_recovery
    ):
        raise ValueError("A processing job may be requeued only after lease recovery.")
    if (
        current_state == ReportJobState.ERROR
        and target_state == ReportJobState.DISPATCH_PENDING
        and not explicit_retry
    ):
        raise ValueError("An errored job may be reopened only by an explicit retry.")
    return target_state


def public_report_status(state: ReportJobState | str) -> Literal[
    "queued", "processing", "done", "error"
]:
    """Map internal dispatch state to the existing public report-status contract."""

    return PUBLIC_REPORT_STATUS[ReportJobState(state)]  # type: ignore[return-value]


class ReportQueueMessage(BaseModel):
    """Minimal SQS message; chart data and report payloads stay out of SQS."""

    schema_version: Literal[1] = 1
    report_id: str = Field(pattern=r"^rpt_[0-9a-f]{18}$")
    correlation_id: UUID

    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportOutboxState(str, Enum):
    PENDING = "pending"
    LEASED = "leased"
    SENT = "sent"


class ReportOutboxRecord(BaseModel):
    """DynamoDB outbox item used to dispatch a job durably to SQS."""

    record_version: Literal[1] = 1
    report_id: str = Field(pattern=r"^rpt_[0-9a-f]{18}$")
    correlation_id: UUID
    state: ReportOutboxState = ReportOutboxState.PENDING
    attempt_count: int = Field(default=0, ge=0)
    next_attempt_at: int = Field(ge=0)
    lease_owner: Optional[str] = Field(default=None, min_length=1, max_length=128)
    lease_expires_at: Optional[int] = Field(default=None, ge=0)
    sent_at: Optional[int] = Field(default=None, ge=0)
    created_at: datetime

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_outbox_state(self) -> "ReportOutboxRecord":
        if self.state == ReportOutboxState.LEASED:
            if not self.lease_owner or self.lease_expires_at is None:
                raise ValueError("A leased outbox item must have owner and lease expiry.")
            if self.sent_at is not None:
                raise ValueError("A leased outbox item cannot have sent_at.")
        elif self.state == ReportOutboxState.SENT:
            if self.sent_at is None:
                raise ValueError("A sent outbox item must have sent_at.")
            if self.lease_owner is not None or self.lease_expires_at is not None:
                raise ValueError("A sent outbox item cannot retain an active lease.")
        elif self.lease_owner is not None or self.lease_expires_at is not None or self.sent_at is not None:
            raise ValueError("A pending outbox item cannot retain lease or sent fields.")
        return self


class ReportArtifactPointer(BaseModel):
    """Private object-store references for completed report artifacts."""

    pdf_key: str = Field(min_length=1, max_length=1024)
    typed_json_key: Optional[str] = Field(default=None, min_length=1, max_length=1024)
    pdf_sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportJobRecord(BaseModel):
    """DynamoDB job-record shape, excluding large rendered artifacts."""

    record_version: Literal[1] = 1
    report_id: str = Field(pattern=r"^rpt_[0-9a-f]{18}$")
    product: str = Field(min_length=1, max_length=80)
    state: ReportJobState
    request_payload: Dict[str, Any]
    request_fingerprint: str = Field(min_length=1, max_length=256)
    owner_scope_hash: Optional[str] = Field(default=None, min_length=1, max_length=128)
    idempotency_key_hash: Optional[str] = Field(default=None, min_length=1, max_length=128)
    correlation_id: UUID
    created_at: datetime
    updated_at: datetime
    attempt_count: int = Field(default=0, ge=0)
    heartbeat_at: Optional[int] = Field(default=None, ge=0)
    lease_expires_at: Optional[int] = Field(default=None, ge=0)
    artifact: Optional[ReportArtifactPointer] = None
    error_code: Optional[str] = Field(default=None, max_length=120)
    # DynamoDB TTL is an optional Unix epoch timestamp. Nonterminal jobs must
    # not receive TTL; terminal retention is tied to the artifact policy.
    expires_at: Optional[int] = Field(default=None, ge=0)

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_state_fields(self) -> "ReportJobRecord":
        if not self.state.is_terminal and self.expires_at is not None:
            raise ValueError("Nonterminal report jobs must not have a DynamoDB TTL.")
        if self.state == ReportJobState.PROCESSING and self.lease_expires_at is None:
            raise ValueError("A processing report job must have an active lease expiry.")
        if self.state != ReportJobState.PROCESSING and self.lease_expires_at is not None:
            raise ValueError("Only a processing report job may have an active lease.")
        if self.state == ReportJobState.DONE and self.artifact is None:
            raise ValueError("A completed report job must have a durable artifact pointer.")
        return self
