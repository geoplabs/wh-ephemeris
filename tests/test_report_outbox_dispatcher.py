from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "infra"
    / "lambda"
    / "report_dispatcher.py"
)
SPEC = importlib.util.spec_from_file_location("report_dispatcher", MODULE_PATH)
assert SPEC and SPEC.loader
report_dispatcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report_dispatcher)


REPORT_ID = "rpt_0123456789abcdef01"
CORRELATION_ID = "2eab8df1-0560-4b32-a74f-55ef409466cf"


class FakeDynamoDB:
    def __init__(self, *, claim_succeeds: bool = True) -> None:
        self.claim_succeeds = claim_succeeds
        self.calls: list[tuple[str, dict]] = []

    def update_item(self, **kwargs):
        self.calls.append(("update_item", kwargs))
        if "ReturnValues" in kwargs:
            if not self.claim_succeeds:
                raise report_dispatcher.ClientError(
                    {"Error": {"Code": "ConditionalCheckFailedException"}},
                    "UpdateItem",
                )
            return {
                "Attributes": report_dispatcher._encode(
                    {
                        "report_id": REPORT_ID,
                        "state": "leased",
                        "attempt_count": 1,
                    }
                )
            }
        return {}

    def transact_write_items(self, **kwargs):
        self.calls.append(("transact_write_items", kwargs))
        return {}


class FakeSQS:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[dict] = []

    def send_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("simulated SQS failure")
        return {"MessageId": "msg-1"}


class DueOutboxDynamoDB(FakeDynamoDB):
    def query(self, **_kwargs):
        return {
            "Items": [
                report_dispatcher._encode(
                    {
                        "PK": f"REPORT#{REPORT_ID}",
                        "SK": "OUTBOX",
                        "record_type": "outbox",
                        "report_id": REPORT_ID,
                        "correlation_id": CORRELATION_ID,
                        "state": "pending",
                    }
                )
            ]
        }


def test_dispatch_sends_only_the_versioned_report_reference() -> None:
    ddb = FakeDynamoDB()
    sqs = FakeSQS()

    sent = report_dispatcher.dispatch_report(
        REPORT_ID,
        CORRELATION_ID,
        ddb=ddb,
        sqs=sqs,
        table_name="report-jobs",
        queue_url="https://sqs.example/queue",
        now=100,
    )

    assert sent is True
    assert len(sqs.calls) == 1
    assert sqs.calls[0]["QueueUrl"] == "https://sqs.example/queue"
    assert json.loads(sqs.calls[0]["MessageBody"]) == {
        "schema_version": 1,
        "report_id": REPORT_ID,
        "correlation_id": CORRELATION_ID,
    }
    assert [name for name, _ in ddb.calls] == ["update_item", "transact_write_items"]


def test_dispatch_does_not_send_when_another_dispatcher_owns_the_lease() -> None:
    ddb = FakeDynamoDB(claim_succeeds=False)
    sqs = FakeSQS()

    sent = report_dispatcher.dispatch_report(
        REPORT_ID,
        CORRELATION_ID,
        ddb=ddb,
        sqs=sqs,
        table_name="report-jobs",
        queue_url="https://sqs.example/queue",
        now=100,
    )

    assert sent is False
    assert sqs.calls == []


def test_dispatch_releases_lease_for_retry_when_sqs_send_fails() -> None:
    ddb = FakeDynamoDB()
    sqs = FakeSQS(fail=True)

    with pytest.raises(RuntimeError, match="simulated SQS failure"):
        report_dispatcher.dispatch_report(
            REPORT_ID,
            CORRELATION_ID,
            ddb=ddb,
            sqs=sqs,
            table_name="report-jobs",
            queue_url="https://sqs.example/queue",
            now=100,
        )

    assert [name for name, _ in ddb.calls] == ["update_item", "update_item"]
    retry_update = ddb.calls[-1][1]
    assert "next_attempt_at" in retry_update["UpdateExpression"]
    assert retry_update["ExpressionAttributeValues"][":due"]["N"] == "115"


def test_due_outbox_reconciliation_passes_dynamodb_client_to_dispatch():
    ddb = DueOutboxDynamoDB()
    sqs = FakeSQS()

    sent = report_dispatcher._reconcile_due_outbox(
        ddb=ddb,
        sqs=sqs,
        table_name="report-jobs",
        queue_url="https://sqs.example/queue",
    )

    assert sent == 1
    assert len(sqs.calls) == 1
    assert [name for name, _ in ddb.calls] == ["update_item", "transact_write_items"]


def test_stream_filter_ignores_non_outbox_records() -> None:
    record = {
        "dynamodb": {
            "NewImage": report_dispatcher._encode(
                {"PK": "REPORT#x", "SK": "META", "record_type": "job"}
            )
        }
    }

    assert report_dispatcher._outbox_from_stream_record(record) is None


def test_stream_decoder_returns_outbox_item() -> None:
    item = {
        "PK": "REPORT#" + REPORT_ID,
        "SK": "OUTBOX",
        "record_type": "outbox",
        "report_id": REPORT_ID,
        "correlation_id": CORRELATION_ID,
        "state": "pending",
    }
    record = {"dynamodb": {"NewImage": report_dispatcher._encode(item)}}

    assert report_dispatcher._outbox_from_stream_record(record) == item


class ExpiredLeaseDynamoDB:
    def __init__(self, *, attempt_count: int) -> None:
        self.attempt_count = attempt_count
        self.transactions: list[list[dict]] = []
        self.queries = 0

    def query(self, **_kwargs):
        self.queries += 1
        return {
            "Items": [
                report_dispatcher._encode(
                    {
                        "PK": f"REPORT#{REPORT_ID}",
                        "SK": "META",
                        "report_id": REPORT_ID,
                        "record_type": "job",
                        "state": "processing",
                        "lease_expires_at": 100,
                        "attempt_count": self.attempt_count,
                    }
                )
            ]
        }

    def transact_write_items(self, *, TransactItems):
        self.transactions.append(TransactItems)


def test_expired_worker_lease_requeues_job_and_outbox_atomically(monkeypatch):
    monkeypatch.setenv("REPORT_QUEUE_MAX_RECEIVE_COUNT", "5")
    ddb = ExpiredLeaseDynamoDB(attempt_count=2)

    recovered = report_dispatcher._reconcile_expired_processing(
        ddb=ddb, table_name="jobs", now=200
    )

    assert recovered == 1
    assert len(ddb.transactions) == 1
    transaction = ddb.transactions[0]
    assert len(transaction) == 2
    job_update = transaction[0]["Update"]
    outbox_update = transaction[1]["Update"]
    assert "#state = :processing AND lease_expires_at <= :now" in job_update[
        "ConditionExpression"
    ]
    assert "REMOVE lease_token" in job_update["UpdateExpression"]
    assert "#state = :sent" == outbox_update["ConditionExpression"]
    assert outbox_update["ExpressionAttributeValues"][":pending"]["S"] == "pending"


def test_expired_job_at_attempt_limit_becomes_terminal_error(monkeypatch):
    monkeypatch.setenv("REPORT_QUEUE_MAX_RECEIVE_COUNT", "5")
    ddb = ExpiredLeaseDynamoDB(attempt_count=5)

    recovered = report_dispatcher._reconcile_expired_processing(
        ddb=ddb, table_name="jobs", now=200
    )

    assert recovered == 1
    transaction = ddb.transactions[0]
    assert len(transaction) == 1
    job_update = transaction[0]["Update"]
    assert job_update["ExpressionAttributeValues"][":target"]["S"] == "error"
    assert job_update["ExpressionAttributeValues"][":error"]["S"] == "REPORT_WORKER_LEASE_EXPIRED"
    assert "request_payload" in job_update["UpdateExpression"]
