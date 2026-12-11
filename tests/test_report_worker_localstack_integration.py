"""Opt-in integration checks against the isolated Phase 6 LocalStack stack.

Run from the repository with the validation Compose file, or set
RUN_REPORT_LOCALSTACK_INTEGRATION=1 and point AWS_ENDPOINT_URL at LocalStack.
The product-render matrix and LLM health test are separate explicit opt-ins
because they generate real PDFs and the LLM case incurs API cost.
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
import uuid
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

import boto3
import pytest


if os.getenv("RUN_REPORT_LOCALSTACK_INTEGRATION") != "1":
    pytest.skip(
        "Set RUN_REPORT_LOCALSTACK_INTEGRATION=1 to run LocalStack integration checks.",
        allow_module_level=True,
    )

from api.jobs import sqs_report_worker  # noqa: E402
from api.schemas.report_jobs import ReportQueueMessage  # noqa: E402
from api.scripts.init_localstack import _ensure_table  # noqa: E402
from api.services.dynamodb_job_store import DynamoDBReportJobStore  # noqa: E402


ENDPOINT = os.getenv("AWS_ENDPOINT_URL", "http://localhost:4567")
REGION = os.getenv("AWS_REGION", "us-east-1")
TABLE = os.getenv("REPORT_JOBS_TABLE", "wh-report-jobs-local")
BUCKET = os.getenv("S3_BUCKET", "wh-report-artifacts-local")
QUEUE_URL = os.getenv(
    "REPORT_JOBS_QUEUE_URL",
    "http://localhost:4567/000000000000/wh-report-jobs-local",
)


def _client(service: str):
    return boto3.client(
        service,
        endpoint_url=ENDPOINT,
        region_name=REGION,
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
    )


def _dispatcher_module():
    path = Path(__file__).resolve().parents[1] / "infra" / "lambda" / "report_dispatcher.py"
    spec = importlib.util.spec_from_file_location(
        f"phase6_report_dispatcher_{uuid.uuid4().hex}", path
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_localstack_bootstrap_created_durable_report_resources():
    ddb = _client("dynamodb")
    sqs = _client("sqs")
    s3 = _client("s3")

    table = ddb.describe_table(TableName=TABLE)["Table"]
    indexes = {item["IndexName"] for item in table.get("GlobalSecondaryIndexes", [])}
    assert {"report-jobs-work-index", "report-jobs-owner-index"} <= indexes
    assert table.get("StreamSpecification", {}).get("StreamViewType") == "NEW_AND_OLD_IMAGES"

    main_queue = sqs.get_queue_attributes(
        QueueUrl=QUEUE_URL,
        AttributeNames=["QueueArn", "RedrivePolicy", "VisibilityTimeout"],
    )["Attributes"]
    redrive = json.loads(main_queue["RedrivePolicy"])
    assert redrive["maxReceiveCount"] == "5"
    assert main_queue["VisibilityTimeout"] == "300"
    assert redrive["deadLetterTargetArn"].endswith("wh-report-jobs-local-dlq")
    s3.head_bucket(Bucket=BUCKET)


def test_dynamodb_outbox_sqs_worker_s3_and_duplicate_delivery(monkeypatch):
    """Exercise real LocalStack transactions and queue operations in isolation."""
    suffix = uuid.uuid4().hex[:12]
    table_name = f"phase6-jobs-{suffix}"
    queue_name = f"phase6-queue-{suffix}"
    ddb = _client("dynamodb")
    sqs = _client("sqs")
    s3 = _client("s3")
    _ensure_table(ddb, table_name)
    queue_url = sqs.create_queue(
        QueueName=queue_name,
        Attributes={"VisibilityTimeout": "300", "ReceiveMessageWaitTimeSeconds": "0"},
    )["QueueUrl"]
    store = DynamoDBReportJobStore(
        table_name,
        artifact_bucket=BUCKET,
        ddb_client=ddb,
        s3_client=s3,
        lease_seconds=300,
    )
    owner = uuid.uuid4().hex + uuid.uuid4().hex
    payload = {
        "product": "phase6_integration_probe",
        "chart_input": {"system": "western", "date": "1985-11-23"},
    }
    fingerprint = f"phase6:{suffix}"
    token = "g" + uuid.uuid4().hex + uuid.uuid4().hex
    try:
        report_id = store.create(
            payload=payload,
            idempotency_key=f"retry-{suffix}",
            request_fingerprint=fingerprint,
            owner_scope_hash=owner,
            guest_access_token=token,
        )
        duplicate_id = store.create(
            payload=payload,
            idempotency_key=f"retry-{suffix}",
            request_fingerprint=fingerprint,
            owner_scope_hash=owner,
            guest_access_token=token,
        )
        assert duplicate_id == report_id

        job = store.get(report_id)
        correlation_id = job["correlation_id"]
        dispatcher = _dispatcher_module()
        assert dispatcher.dispatch_report(
            report_id,
            correlation_id,
            ddb=ddb,
            sqs=sqs,
            table_name=table_name,
            queue_url=queue_url,
        )
        # An already-sent outbox cannot enqueue a second copy from a retry.
        assert not dispatcher.dispatch_report(
            report_id,
            correlation_id,
            ddb=ddb,
            sqs=sqs,
            table_name=table_name,
            queue_url=queue_url,
        )

        messages = sqs.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=2,
            AttributeNames=["ApproximateReceiveCount"],
        ).get("Messages", [])
        assert len(messages) == 1
        message = messages[0]
        assert ReportQueueMessage.model_validate_json(message["Body"]).report_id == report_id

        worker_s3_key = f"phase6/{report_id}/report.pdf"
        render_calls: list[str] = []

        class Protection:
            states: list[bool] = []

            def set_protected(self, enabled: bool) -> bool:
                self.states.append(enabled)
                return True

        def complete_report(rid: str, *, lease_token: str, **_kwargs):
            render_calls.append(rid)
            s3.put_object(Bucket=BUCKET, Key=worker_s3_key, Body=b"%PDF-1.4 phase6")
            store.update(
                rid,
                lease_token=lease_token,
                status="done",
                storage_key=worker_s3_key,
            )
            done = Event()
            done.set()
            return done

        monkeypatch.setattr(sqs_report_worker, "STORE", store)
        monkeypatch.setattr(sqs_report_worker, "enqueue_claimed_report_job", complete_report)
        protection = Protection()
        sqs_report_worker._process_message(
            sqs=sqs,
            queue_url=queue_url,
            message=message,
            protection=protection,
            visibility_timeout=300,
            max_receive_count=5,
            protection_renew_seconds=30,
        )

        assert store.get_worker_state(report_id)["status"] == "done"
        assert s3.get_object(Bucket=BUCKET, Key=worker_s3_key)["Body"].read().startswith(b"%PDF-")
        assert render_calls == [report_id]
        assert protection.states == [True, False]

        # Simulate SQS redelivery after the durable terminal update. The
        # consumer must acknowledge it without invoking the renderer twice.
        sqs.send_message(QueueUrl=queue_url, MessageBody=message["Body"])
        duplicate_message = sqs.receive_message(
            QueueUrl=queue_url, MaxNumberOfMessages=1, WaitTimeSeconds=2
        )["Messages"][0]
        sqs_report_worker._process_message(
            sqs=sqs,
            queue_url=queue_url,
            message=duplicate_message,
            protection=Protection(),
            visibility_timeout=300,
            max_receive_count=5,
            protection_renew_seconds=30,
        )
        assert render_calls == [report_id]
    finally:
        try:
            sqs.delete_queue(QueueUrl=queue_url)
        finally:
            try:
                ddb.delete_table(TableName=table_name)
            except ddb.exceptions.ResourceNotFoundException:
                pass


def test_localstack_sqs_redrives_unacknowledged_messages_to_dlq():
    sqs = _client("sqs")
    suffix = uuid.uuid4().hex[:12]
    source_name = f"phase6-redrive-{suffix}"
    dlq_name = f"phase6-dead-{suffix}"
    dlq_url = sqs.create_queue(QueueName=dlq_name)["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(
        QueueUrl=dlq_url, AttributeNames=["QueueArn"]
    )["Attributes"]["QueueArn"]
    source_url = sqs.create_queue(
        QueueName=source_name,
        Attributes={
            "VisibilityTimeout": "1",
            "RedrivePolicy": json.dumps(
                {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "2"}
            ),
        },
    )["QueueUrl"]
    try:
        body = f"phase6-redrive-{suffix}"
        sqs.send_message(QueueUrl=source_url, MessageBody=body)
        deadline = time.monotonic() + 30
        dead_message = None
        while time.monotonic() < deadline and dead_message is None:
            source_messages = sqs.receive_message(
                QueueUrl=source_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=1,
                AttributeNames=["ApproximateReceiveCount"],
            ).get("Messages", [])
            if source_messages:
                sqs.change_message_visibility(
                    QueueUrl=source_url,
                    ReceiptHandle=source_messages[0]["ReceiptHandle"],
                    VisibilityTimeout=0,
                )
            dead_messages = sqs.receive_message(
                QueueUrl=dlq_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=1,
                AttributeNames=["ApproximateReceiveCount"],
            ).get("Messages", [])
            if dead_messages:
                dead_message = dead_messages[0]
        assert dead_message is not None, "SQS did not redrive the repeatedly received message."
        assert dead_message["Body"] == body
        sqs.delete_message(
            QueueUrl=dlq_url, ReceiptHandle=dead_message["ReceiptHandle"]
        )
    finally:
        sqs.delete_queue(QueueUrl=source_url)
        sqs.delete_queue(QueueUrl=dlq_url)


def _chart(system: str) -> dict:
    chart = {
        "system": system,
        "date": "1985-11-23",
        "time": "11:45:23",
        "time_known": True,
        "place": {"lat": 32.102905, "lon": 76.271286, "tz": "Asia/Kolkata"},
    }
    chart["options"] = (
        {"house_system": "whole_sign", "ayanamsha": "lahiri"}
        if system == "vedic"
        else {"house_system": "whole_sign"}
    )
    return chart


def _product_requests() -> list[tuple[str, dict]]:
    requests: list[tuple[str, dict]] = []
    for system in ("western", "vedic"):
        chart = _chart(system)
        requests.extend(
            [
                (
                    "/v1/products/career-forecast/report",
                    {
                        "chart_input": chart,
                        "name": "Phase 6",
                        "place_label": "Kangra, India",
                        "options": {"tone": "professional", "length": "short", "language": "en"},
                        "include_remedies": False,
                        "include_dasha": False,
                        "llm": False,
                    },
                ),
                (
                    "/v1/products/yearly-forecast/report",
                    {
                        "chart_input": chart,
                        "name": "Phase 6",
                        "place_label": "Kangra, India",
                        "options": {
                            "year": 2027,
                            "step_days": 14,
                            "transit_bodies": ["Sun", "Mars", "Jupiter", "Saturn"],
                            "progressions": {"secondary": False, "solar_arc": False},
                        },
                        "llm": False,
                    },
                ),
                (
                    "/v1/products/monthly-forecast/report",
                    {
                        "chart_input": chart,
                        "name": "Phase 6",
                        "place_label": "Kangra, India",
                        "options": {
                            "year": 2027,
                            "month": 3,
                            "transit_bodies": ["Sun", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Moon"],
                        },
                        "llm": False,
                    },
                ),
                (
                    "/v1/products/natal/report",
                    {
                        "chart_input": chart,
                        "name": "Phase 6",
                        "place_label": "Kangra, India",
                        "options": {"tone": "professional", "length": "short", "language": "en"},
                        "include_interpretation": False,
                        "include_remedies": False,
                        "include_dasha": False,
                        "llm": False,
                    },
                ),
            ]
        )
    return requests


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(url, data=data, method=method, headers=headers or {})
    with urlopen(request, timeout=30) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _submit_and_wait(path: str, body: dict, *, timeout_seconds: int) -> dict:
    base = os.getenv("REPORT_VALIDATION_API_URL", "http://localhost:8082").rstrip("/")
    headers = {
        "Authorization": f"Bearer {os.getenv('REPORT_VALIDATION_API_KEY', 'local-report-api-key')}",
        "X-Report-Access-Mode": "guest",
        "Content-Type": "application/json",
    }
    status_code, submitted = _http_json(
        f"{base}{path}", method="POST", body=body, headers=headers
    )
    assert status_code == 202
    report_id = submitted["report_id"]
    guest_url = submitted.get("guest_access_url") or ""
    token = urlparse(guest_url).fragment
    assert token
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        _, current = _http_json(
            f"{base}/v1/reports/{report_id}",
            headers={"X-Report-Access-Token": token},
        )
        if current.get("status") == "done":
            assert current.get("download_url") == f"/v1/reports/{report_id}/download"
            return {"report_id": report_id, "token": token, "status": current}
        assert current.get("status") != "error", current
        time.sleep(2)
    raise AssertionError(f"Report {report_id} did not finish within {timeout_seconds}s")


def test_all_queued_products_render_and_download_for_both_chart_systems():
    if os.getenv("REPORT_LOCALSTACK_FULL_RENDER") != "1":
        pytest.skip("Set REPORT_LOCALSTACK_FULL_RENDER=1 to generate the 8 PDF regression matrix.")

    base = os.getenv("REPORT_VALIDATION_API_URL", "http://localhost:8082").rstrip("/")
    timeout = int(os.getenv("REPORT_LOCALSTACK_REPORT_TIMEOUT_SECONDS", "900"))
    results = []
    # Submit the matrix concurrently to exercise request-store isolation and
    # queued API latency; the single local worker renders jobs sequentially.
    from concurrent.futures import ThreadPoolExecutor

    specs = _product_requests()
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(_submit_and_wait, path, body, timeout_seconds=timeout) for path, body in specs]
        for future in futures:
            results.append(future.result())
    assert len({item["report_id"] for item in results}) == len(specs)

    if len(results) > 1:
        with pytest.raises(HTTPError) as forbidden:
            _http_json(
                f"{base}/v1/reports/{results[1]['report_id']}",
                headers={"X-Report-Access-Token": results[0]["token"]},
            )
        assert forbidden.value.code == 404

    for result in results:
        # Follow the authorized API download redirect and validate the actual
        # PDF. S3 is internal to Compose for this test profile.
        url = f"{base}/v1/reports/{result['report_id']}/download"
        request = Request(url, headers={"X-Report-Access-Token": result["token"]})

        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self, *_args, **_kwargs):
                return None

        try:
            with build_opener(NoRedirect()).open(request, timeout=60) as response:
                content = response.read()
        except HTTPError as response:
            if response.code not in {301, 302, 303, 307, 308}:
                raise
            location = response.headers["Location"]
            # The API is configured to return host-usable links. This test
            # container reaches the same LocalStack through its Compose DNS.
            location = location.replace("localhost:4567", "localstack-report:4566")
            with urlopen(location, timeout=60) as download:
                content = download.read()
        assert content.startswith(b"%PDF-")


def test_api_health_and_submission_stay_responsive_during_llm_report():
    if os.getenv("REPORT_LOCALSTACK_LLM_LOAD_TEST") != "1":
        pytest.skip("Set REPORT_LOCALSTACK_LLM_LOAD_TEST=1 to run the LLM-backed health check.")
    if not os.getenv("OPENAI_API_KEY"):
        pytest.skip("OPENAI_API_KEY is required for the explicitly opted-in LLM load test.")

    base = os.getenv("REPORT_VALIDATION_API_URL", "http://localhost:8082").rstrip("/")
    headers = {
        "Authorization": f"Bearer {os.getenv('REPORT_VALIDATION_API_KEY', 'local-report-api-key')}",
        "X-Report-Access-Mode": "guest",
        "Content-Type": "application/json",
    }
    request_specs = _product_requests()
    yearly_path, yearly_body = next(
        (path, body) for path, body in request_specs
        if path.endswith("yearly-forecast/report") and body["chart_input"]["system"] == "western"
    )
    yearly_body["llm"] = True
    _, submitted = _http_json(f"{base}{yearly_path}", method="POST", body=yearly_body, headers=headers)
    report_id = submitted["report_id"]
    token = urlparse(submitted.get("guest_access_url") or "").fragment
    assert token

    processing_deadline = time.monotonic() + 90
    while time.monotonic() < processing_deadline:
        _, current = _http_json(
            f"{base}/v1/reports/{report_id}",
            headers={"X-Report-Access-Token": token},
        )
        if current.get("status") == "processing":
            break
        assert current.get("status") != "error", current
        if current.get("status") == "done":
            pytest.fail("LLM report finished before the health-under-load interval began.")
        time.sleep(1)
    else:
        pytest.fail("LLM report did not enter processing within 90 seconds.")

    health_latencies = []
    for _ in range(5):
        started = time.perf_counter()
        status, _ = _http_json(f"{base}/__health")
        health_latencies.append(time.perf_counter() - started)
        assert status == 200
        time.sleep(1)
    assert max(health_latencies) < 2.0

    # A second queued request should return promptly while the worker is busy.
    career_path, career_body = request_specs[0]
    started = time.perf_counter()
    status, second_submission = _http_json(
        f"{base}{career_path}", method="POST", body=career_body, headers=headers
    )
    assert status == 202
    assert time.perf_counter() - started < 3.0

    second_report_id = second_submission["report_id"]
    second_token = urlparse(second_submission.get("guest_access_url") or "").fragment
    assert second_token
    deadline = time.monotonic() + int(
        os.getenv("REPORT_LOCALSTACK_REPORT_TIMEOUT_SECONDS", "1800")
    )
    for report_id_to_wait, access_token in ((report_id, token), (second_report_id, second_token)):
        while time.monotonic() < deadline:
            _, current = _http_json(
                f"{base}/v1/reports/{report_id_to_wait}",
                headers={"X-Report-Access-Token": access_token},
            )
            if current.get("status") == "done":
                break
            assert current.get("status") != "error", current
            time.sleep(2)
        else:
            raise AssertionError(f"Report {report_id_to_wait} did not finish during the LLM load test.")
