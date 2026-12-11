from datetime import datetime, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from api.schemas.report_jobs import (
    ReportArtifactPointer,
    ReportJobRecord,
    ReportJobState,
    ReportOutboxRecord,
    ReportOutboxState,
    ReportQueueMessage,
    public_report_status,
    validate_report_job_transition,
)


REPORT_ID = "rpt_0123456789abcdef01"
CORRELATION_ID = UUID("2eab8df1-0560-4b32-a74f-55ef409466cf")


def test_queue_message_is_minimal_and_versioned():
    message = ReportQueueMessage(
        schema_version=1,
        report_id=REPORT_ID,
        correlation_id=CORRELATION_ID,
    )

    assert message.model_dump(mode="json") == {
        "schema_version": 1,
        "report_id": REPORT_ID,
        "correlation_id": str(CORRELATION_ID),
    }
    with pytest.raises(ValidationError):
        ReportQueueMessage(
            schema_version=1,
            report_id=REPORT_ID,
            correlation_id=CORRELATION_ID,
            chart_input={"date": "1984-01-24"},
        )


def test_dispatch_pending_is_reported_as_queued():
    assert public_report_status(ReportJobState.DISPATCH_PENDING) == "queued"
    assert public_report_status("processing") == "processing"


def test_report_job_transitions_require_explicit_recovery_and_retry():
    assert validate_report_job_transition("dispatch_pending", "processing") == ReportJobState.PROCESSING
    with pytest.raises(ValueError, match="lease recovery"):
        validate_report_job_transition("processing", "queued")
    assert validate_report_job_transition(
        "processing", "queued", stale_lease_recovery=True
    ) == ReportJobState.QUEUED
    with pytest.raises(ValueError, match="explicit retry"):
        validate_report_job_transition("error", "dispatch_pending")
    assert validate_report_job_transition(
        "error", "dispatch_pending", explicit_retry=True
    ) == ReportJobState.DISPATCH_PENDING
    with pytest.raises(ValueError, match="Illegal"):
        validate_report_job_transition("done", "queued")


def test_job_record_rejects_ttl_on_live_work_and_requires_artifact_on_success():
    base = {
        "report_id": REPORT_ID,
        "product": "yearly_forecast_report_pdf",
        "request_payload": {"name": "Sample"},
        "request_fingerprint": "versioned-fingerprint",
        "correlation_id": CORRELATION_ID,
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    with pytest.raises(ValidationError, match="must not have a DynamoDB TTL"):
        ReportJobRecord(**base, state="queued", expires_at=2_000_000_000)
    with pytest.raises(ValidationError, match="must have an active lease expiry"):
        ReportJobRecord(**base, state="processing")
    with pytest.raises(ValidationError, match="durable artifact pointer"):
        ReportJobRecord(**base, state="done")

    done = ReportJobRecord(
        **base,
        state="done",
        artifact=ReportArtifactPointer(pdf_key="reports/cust/rpt.pdf"),
        expires_at=2_000_000_000,
    )
    assert done.state == ReportJobState.DONE


def test_outbox_lease_fields_match_outbox_state():
    common = {
        "report_id": REPORT_ID,
        "correlation_id": CORRELATION_ID,
        "next_attempt_at": 1_800_000_000,
        "created_at": datetime.now(timezone.utc),
    }
    leased = ReportOutboxRecord(
        **common,
        state=ReportOutboxState.LEASED,
        lease_owner="dispatcher-1",
        lease_expires_at=1_800_000_300,
    )
    assert leased.state == ReportOutboxState.LEASED

    with pytest.raises(ValidationError, match="must have owner and lease expiry"):
        ReportOutboxRecord(**common, state="leased")
    with pytest.raises(ValidationError, match="must have sent_at"):
        ReportOutboxRecord(**common, state="sent")
