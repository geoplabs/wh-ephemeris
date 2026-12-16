from __future__ import annotations

import copy
import re

from botocore.exceptions import ClientError

from api.services import dynamodb_job_store as dynamodb_job_store_module
from api.services.dynamodb_job_store import DynamoDBReportJobStore


class FakeDynamoDB:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}
        self.transactions = []

    @staticmethod
    def _decode_key(store: DynamoDBReportJobStore, key: dict) -> tuple[str, str]:
        decoded = store._decode(key)
        return decoded["PK"], decoded["SK"]

    def transact_write_items(self, *, TransactItems):
        self.transactions.append(copy.deepcopy(TransactItems))
        decoded_items = []
        for action in TransactItems:
            item = DynamoDBReportJobStore._decode(action["Put"]["Item"])
            key = (item["PK"], item["SK"])
            if key in self.items:
                raise ClientError(
                    {"Error": {"Code": "TransactionCanceledException"}},
                    "TransactWriteItems",
                )
            decoded_items.append((key, action["Put"]["Item"]))
        for key, item in decoded_items:
            self.items[key] = copy.deepcopy(item)
        return {}

    def get_item(self, *, Key, **_kwargs):
        key = self._decode_key(DynamoDBReportJobStore, Key)
        item = self.items.get(key)
        return {"Item": copy.deepcopy(item)} if item else {}

    def put_item(self, *, Item, ConditionExpression=None, **_kwargs):
        item = DynamoDBReportJobStore._decode(Item)
        key = (item["PK"], item["SK"])
        if ConditionExpression and key in self.items:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem"
            )
        self.items[key] = copy.deepcopy(Item)
        return {}

    def update_item(self, *, Key, ConditionExpression=None, **kwargs):
        raise AssertionError(f"Unexpected fake update: {ConditionExpression}")


class FakeS3:
    class _Exceptions:
        NoSuchKey = KeyError

    exceptions = _Exceptions()


def make_store() -> tuple[DynamoDBReportJobStore, FakeDynamoDB]:
    ddb = FakeDynamoDB()
    return (
        DynamoDBReportJobStore(
            "report-jobs",
            artifact_bucket="private-reports",
            ddb_client=ddb,
            s3_client=FakeS3(),
        ),
        ddb,
    )


def test_aws_clients_use_explicit_localstack_endpoint_only_when_configured(monkeypatch):
    calls = []

    def fake_client(service, **kwargs):
        calls.append((service, kwargs))
        return object()

    monkeypatch.setattr(dynamodb_job_store_module.boto3, "client", fake_client)
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://localstack-report:4566")
    monkeypatch.setenv("DYNAMODB_ENDPOINT_URL", "http://dynamodb-local:8000")
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://s3-local:4566")

    dynamodb_job_store_module._aws_client("dynamodb")
    dynamodb_job_store_module._aws_client("s3")

    assert calls[0][1]["endpoint_url"] == "http://dynamodb-local:8000"
    assert calls[1][1]["endpoint_url"] == "http://s3-local:4566"
    assert calls[1][1]["config"].s3["addressing_style"] == "path"


def test_durable_create_uses_the_application_scope_by_default() -> None:
    store, ddb = make_store()

    report_id = store.create(
        {"product": "yearly"}, None, request_fingerprint="fp"
    )

    owner_scope = dynamodb_job_store_module._APPLICATION_SCOPE_HASH
    assert (f"OWNER#{owner_scope}", "IDEMPOTENCY#fp") in ddb.items
    assert store.find_by_fingerprint("fp") == report_id


def test_create_atomically_persists_job_outbox_and_application_idempotency() -> None:
    store, ddb = make_store()
    owner_scope = dynamodb_job_store_module._APPLICATION_SCOPE_HASH

    report_id = store.create(
        {"product": "yearly_forecast_report_pdf", "chart_input": {"date": "1984-01-24"}},
        "request-key",
        request_fingerprint="yearly-fingerprint-v1",
    )

    assert re.fullmatch(r"rpt_[0-9a-f]{18}", report_id)
    assert len(ddb.transactions) == 1
    assert len(ddb.transactions[0]) == 3
    job = DynamoDBReportJobStore._decode(
        ddb.items[(f"REPORT#{report_id}", "META")]
    )
    outbox = DynamoDBReportJobStore._decode(
        ddb.items[(f"REPORT#{report_id}", "OUTBOX")]
    )
    idempotency = DynamoDBReportJobStore._decode(
        ddb.items[(f"OWNER#{owner_scope}", "IDEMPOTENCY#yearly-fingerprint-v1")]
    )
    assert job["state"] == "dispatch_pending"
    assert job["metadata"]["status"] == "queued"
    assert job["request_payload"]["chart_input"]["date"] == "1984-01-24"
    assert outbox["state"] == "pending"
    assert outbox["GSI1PK"] == "OUTBOX#DUE"
    assert idempotency["report_id"] == report_id


def test_duplicate_request_reuses_id_in_the_application_scope() -> None:
    store, _ = make_store()
    payload = {"product": "natal", "chart_input": {"date": "1985-11-23"}}

    first = store.create(payload, None, request_fingerprint="same-request")
    duplicate = store.create(payload, None, request_fingerprint="same-request")

    assert duplicate == first
    assert store.find_by_fingerprint("same-request") == first


def test_claim_retries_when_dispatcher_queues_the_job_during_claim(monkeypatch) -> None:
    store, ddb = make_store()
    report_id = store.create(
        {"product": "yearly"},
        None,
        request_fingerprint="dispatch-claim-race",
    )
    original_update = ddb.update_item
    updates = 0

    def update_item(*, Key, **kwargs):
        nonlocal updates
        updates += 1
        key = ddb._decode_key(DynamoDBReportJobStore, Key)
        if updates == 1:
            item = DynamoDBReportJobStore._decode(ddb.items[key])
            item["state"] = "queued"
            item["metadata"]["status"] = "queued"
            item["revision"] += 1
            ddb.items[key] = DynamoDBReportJobStore._encode(item)
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
            )

        item = DynamoDBReportJobStore._decode(ddb.items[key])
        values = DynamoDBReportJobStore._decode(kwargs["ExpressionAttributeValues"])
        item["state"] = values[":processing"]
        item["metadata"]["status"] = values[":processing"]
        item["updated_at"] = values[":now"]
        item["heartbeat_at"] = values[":now"]
        item["lease_expires_at"] = values[":expiry"]
        item["GSI1PK"] = values[":lease_pk"]
        item["GSI1SK"] = values[":lease_sk"]
        item["lease_token"] = values[":lease_token"]
        item["attempt_count"] += 1
        item["revision"] += 1
        ddb.items[key] = DynamoDBReportJobStore._encode(item)
        return {}

    monkeypatch.setattr(ddb, "update_item", update_item)
    assert store.claim(report_id, lease_token="d" * 32)
    state = store.get_worker_state(report_id)
    assert state["status"] == "processing"
    assert state["lease_token"] == "d" * 32
    assert updates == 2
    monkeypatch.setattr(ddb, "update_item", original_update)
