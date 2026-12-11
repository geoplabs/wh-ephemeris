from __future__ import annotations

import json
import threading

from botocore.exceptions import ClientError

from api.schemas.report_jobs import ReportQueueMessage
from api.services.dynamodb_job_store import (
    DynamoDBReportJobStore,
    ReportJobLeaseLost,
)
from api.jobs import sqs_report_worker
from api.jobs.render_report import _emit_report_worker_metrics


REPORT_ID = "rpt_0123456789abcdef01"
TOKEN = "a" * 32


class RecordingDynamoDB:
    def __init__(self, item: dict) -> None:
        self.item = DynamoDBReportJobStore._encode(item)
        self.calls: list[tuple[str, dict]] = []
        self.cancel_transactions = False

    def get_item(self, **kwargs):
        self.calls.append(("get_item", kwargs))
        return {"Item": self.item}

    def update_item(self, **kwargs):
        self.calls.append(("update_item", kwargs))
        return {}

    def put_item(self, **kwargs):
        self.calls.append(("put_item", kwargs))
        return {}

    def transact_write_items(self, **kwargs):
        self.calls.append(("transact_write_items", kwargs))
        if self.cancel_transactions:
            raise ClientError(
                {"Error": {"Code": "TransactionCanceledException"}},
                "TransactWriteItems",
            )
        return {}


class RecordingS3:
    def __init__(self) -> None:
        self.calls = []

    def put_object(self, **kwargs):
        self.calls.append(kwargs)


def make_job_store(state: str = "queued", token: str | None = None):
    item = {
        "PK": f"REPORT#{REPORT_ID}",
        "SK": "META",
        "report_id": REPORT_ID,
        "state": state,
        "metadata": {"status": state},
        "revision": 3,
        "attempt_count": 1,
    }
    if token:
        item["lease_token"] = token
    ddb = RecordingDynamoDB(item)
    s3 = RecordingS3()
    return (
        DynamoDBReportJobStore(
            "jobs", artifact_bucket="private-reports", ddb_client=ddb, s3_client=s3
        ),
        ddb,
        s3,
    )


def test_dynamodb_claim_and_heartbeat_are_fenced_by_lease_token():
    store, ddb, _s3 = make_job_store()

    assert store.claim(REPORT_ID, lease_token=TOKEN)
    claim = next(kwargs for name, kwargs in ddb.calls if name == "update_item")
    assert "lease_token = :lease_token" in claim["UpdateExpression"]
    assert claim["ExpressionAttributeValues"][":lease_token"]["S"] == TOKEN

    assert store.heartbeat(REPORT_ID, lease_token=TOKEN)
    heartbeat = [kwargs for name, kwargs in ddb.calls if name == "update_item"][-1]
    assert "lease_token = :lease_token" in heartbeat["ConditionExpression"]


def test_old_attempt_cannot_finalize_job_or_publish_typed_output_pointer():
    store, ddb, s3 = make_job_store("processing", token="b" * 32)

    try:
        store.update(
            REPORT_ID,
            lease_token=TOKEN,
            status="done",
            storage_key=f"reports/{REPORT_ID}/attempts/{TOKEN}/{REPORT_ID}.pdf",
        )
    except ReportJobLeaseLost:
        pass
    else:
        raise AssertionError("stale worker unexpectedly finalized the report")

    ddb.cancel_transactions = True
    try:
        store.store_report_output(
            REPORT_ID, "yearly_forecast", {"year": 2027}, lease_token=TOKEN
        )
    except ReportJobLeaseLost:
        pass
    else:
        raise AssertionError("stale worker unexpectedly published its output pointer")
    assert s3.calls[0]["Key"] == f"reports/{REPORT_ID}/attempts/{TOKEN}/outputs/yearly_forecast.json"


class FakeDurableStore:
    def __init__(self, terminal: str = "done") -> None:
        self.status = "queued"
        self.lease_token = None
        self.terminal = terminal

    def get_worker_state(self, _report_id):
        return {"status": self.status, "lease_token": self.lease_token}

    def claim(self, _report_id, *, lease_token):
        if self.status != "queued":
            return False
        self.status = "processing"
        self.lease_token = lease_token
        return True

    def complete(self):
        self.status = self.terminal
        self.lease_token = None

    def fail_attempt(self, _report_id, *, lease_token, **_kwargs):
        assert self.status == "processing"
        assert self.lease_token == lease_token
        self.status = "queued"
        self.lease_token = None


class FakeSQS:
    def __init__(self) -> None:
        self.deleted: list[str] = []
        self.visibility: list[int] = []

    def delete_message(self, *, QueueUrl, ReceiptHandle):
        self.deleted.append(ReceiptHandle)

    def change_message_visibility(self, *, QueueUrl, ReceiptHandle, VisibilityTimeout):
        self.visibility.append(VisibilityTimeout)


class FakeProtection:
    def __init__(self) -> None:
        self.states: list[bool] = []

    def set_protected(self, enabled: bool) -> bool:
        self.states.append(enabled)
        return True


def test_sqs_acknowledges_only_after_durable_done_state(monkeypatch):
    store = FakeDurableStore()
    sqs = FakeSQS()
    protection = FakeProtection()

    def enqueue(_report_id, **_kwargs):
        store.complete()
        completed = threading.Event()
        completed.set()
        return completed

    monkeypatch.setattr(sqs_report_worker, "STORE", store)
    monkeypatch.setattr(sqs_report_worker, "enqueue_claimed_report_job", enqueue)
    queue_message = ReportQueueMessage(
        report_id=REPORT_ID,
        correlation_id="2eab8df1-0560-4b32-a74f-55ef409466cf",
    )
    sqs_report_worker._process_message(
        sqs=sqs,
        queue_url="queue-url",
        message={
            "MessageId": "message-1",
            "ReceiptHandle": "receipt-1",
            "Body": queue_message.model_dump_json(),
            "Attributes": {"ApproximateReceiveCount": "1"},
        },
        protection=protection,
        visibility_timeout=300,
        max_receive_count=5,
        protection_renew_seconds=60,
    )

    assert store.status == "done"
    assert sqs.deleted == ["receipt-1"]
    assert protection.states == [True, False]


def test_sqs_does_not_ack_terminal_error_before_redrive(monkeypatch):
    store = FakeDurableStore(terminal="error")
    sqs = FakeSQS()
    protection = FakeProtection()

    def enqueue(_report_id, **_kwargs):
        store.complete()
        completed = threading.Event()
        completed.set()
        return completed

    monkeypatch.setattr(sqs_report_worker, "STORE", store)
    monkeypatch.setattr(sqs_report_worker, "enqueue_claimed_report_job", enqueue)
    queue_message = ReportQueueMessage(
        report_id=REPORT_ID,
        correlation_id="2eab8df1-0560-4b32-a74f-55ef409466cf",
    )
    sqs_report_worker._process_message(
        sqs=sqs,
        queue_url="queue-url",
        message={
            "MessageId": "message-2",
            "ReceiptHandle": "receipt-2",
            "Body": queue_message.model_dump_json(),
            "Attributes": {"ApproximateReceiveCount": "5"},
        },
        protection=protection,
        visibility_timeout=300,
        max_receive_count=5,
        protection_renew_seconds=60,
    )

    assert sqs.deleted == []
    assert protection.states == [True, False]


def test_sqs_visibility_and_task_protection_are_renewed_during_render(monkeypatch):
    store = FakeDurableStore()
    sqs = FakeSQS()
    protection = FakeProtection()
    queue_message = ReportQueueMessage(
        report_id=REPORT_ID,
        correlation_id="2eab8df1-0560-4b32-a74f-55ef409466cf",
    )

    class CompletingAfterRenewal:
        waits = 0

        def wait(self, _timeout):
            self.waits += 1
            if self.waits == 1:
                return False
            store.complete()
            return True

    completion = CompletingAfterRenewal()

    def enqueue(_report_id, **_kwargs):
        return completion

    monkeypatch.setattr(sqs_report_worker, "STORE", store)
    monkeypatch.setattr(sqs_report_worker, "enqueue_claimed_report_job", enqueue)
    sqs_report_worker._process_message(
        sqs=sqs,
        queue_url="queue-url",
        message={
            "MessageId": "message-long-render",
            "ReceiptHandle": "receipt-long-render",
            "Body": queue_message.model_dump_json(),
            "Attributes": {"ApproximateReceiveCount": "1"},
        },
        protection=protection,
        visibility_timeout=300,
        max_receive_count=5,
        protection_renew_seconds=30,
    )

    assert sqs.visibility == [300]
    assert protection.states == [True, True, False]
    assert sqs.deleted == ["receipt-long-render"]


def test_task_scale_in_protection_targets_the_active_ecs_task(monkeypatch):
    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://metadata/task")
    monkeypatch.setenv("REPORT_TASK_PROTECTION_REQUIRED", "true")
    monkeypatch.setenv("REPORT_TASK_PROTECTION_TTL_MINUTES", "45")

    class MetadataResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(
                {
                    "TaskARN": "arn:aws:ecs:us-east-1:123456789012:task/report-cluster/task-id",
                    "Cluster": "report-cluster",
                }
            ).encode()

    monkeypatch.setattr(
        sqs_report_worker.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: MetadataResponse(),
    )

    class ECS:
        def __init__(self):
            self.requests = []

        def update_task_protection(self, **kwargs):
            self.requests.append(kwargs)
            return {"failures": []}

    ecs = ECS()
    protection = sqs_report_worker.TaskScaleInProtection(ecs_client=ecs)
    assert protection.set_protected(True)
    assert protection.set_protected(False)
    assert ecs.requests == [
        {
            "cluster": "report-cluster",
            "tasks": ["arn:aws:ecs:us-east-1:123456789012:task/report-cluster/task-id"],
            "protectionEnabled": True,
            "expiresInMinutes": 45,
        },
        {
            "cluster": "report-cluster",
            "tasks": ["arn:aws:ecs:us-east-1:123456789012:task/report-cluster/task-id"],
            "protectionEnabled": False,
        },
    ]


def test_s3_upload_failure_releases_job_for_sqs_retry(monkeypatch):
    store = FakeDurableStore()
    sqs = FakeSQS()
    protection = FakeProtection()
    upload_attempts = 0

    class FlakyS3:
        def put_pdf(self):
            nonlocal upload_attempts
            upload_attempts += 1
            if upload_attempts == 1:
                raise RuntimeError("transient LocalStack S3 upload failure")

    flaky_s3 = FlakyS3()

    def render_upload(rid, *, lease_token, **_kwargs):
        completion = threading.Event()
        try:
            flaky_s3.put_pdf()
        except RuntimeError:
            store.fail_attempt(
                rid,
                lease_token=lease_token,
                error="REPORT_S3_UPLOAD_FAILED",
                terminal=False,
                max_attempts=5,
            )
        else:
            store.complete()
        completion.set()
        return completion

    queue_message = ReportQueueMessage(
        report_id=REPORT_ID,
        correlation_id="2eab8df1-0560-4b32-a74f-55ef409466cf",
    ).model_dump_json()
    monkeypatch.setattr(sqs_report_worker, "STORE", store)
    monkeypatch.setattr(sqs_report_worker, "enqueue_claimed_report_job", render_upload)

    first = {
        "MessageId": "message-upload-attempt-1",
        "ReceiptHandle": "receipt-upload-attempt-1",
        "Body": queue_message,
        "Attributes": {"ApproximateReceiveCount": "1"},
    }
    sqs_report_worker._process_message(
        sqs=sqs,
        queue_url="queue-url",
        message=first,
        protection=protection,
        visibility_timeout=300,
        max_receive_count=5,
        protection_renew_seconds=30,
    )
    assert store.status == "queued"
    assert sqs.visibility == [0]
    assert sqs.deleted == []

    second = {
        "MessageId": "message-upload-attempt-2",
        "ReceiptHandle": "receipt-upload-attempt-2",
        "Body": queue_message,
        "Attributes": {"ApproximateReceiveCount": "2"},
    }
    sqs_report_worker._process_message(
        sqs=sqs,
        queue_url="queue-url",
        message=second,
        protection=protection,
        visibility_timeout=300,
        max_receive_count=5,
        protection_renew_seconds=30,
    )
    assert upload_attempts == 2
    assert store.status == "done"
    assert sqs.deleted == ["receipt-upload-attempt-2"]


def test_worker_metrics_are_emf_with_low_cardinality_dimensions(capsys, monkeypatch):
    monkeypatch.setenv("REPORT_WORKER_METRIC_NAMESPACE", "Test/ReportWorker")

    _emit_report_worker_metrics(
        REPORT_ID,
        "yearly_forecast_report_pdf",
        "retry",
        1234.5,
    )

    event = json.loads(capsys.readouterr().out)
    directive = event["_aws"]["CloudWatchMetrics"][0]
    assert directive["Namespace"] == "Test/ReportWorker"
    assert directive["Dimensions"] == [[], ["Product", "Outcome"]]
    assert event["ReportJobDurationMs"] == 1234.5
    assert event["RetryableReportFailures"] == 1
    assert event["TerminalReportFailures"] == 0
    assert event["report_id"] == REPORT_ID
