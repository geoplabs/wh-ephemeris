"""DynamoDB outbox dispatcher for report jobs.

The stream is the low-latency path. The scheduled pass repairs missed stream
deliveries and retries outbox records whose previous send failed. SQS may
receive duplicates if the Lambda stops after SendMessage; consumers must claim
the report atomically before rendering.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

LOGGER = logging.getLogger()
LOGGER.setLevel(logging.INFO)

_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()
_OUTBOX_PK = "OUTBOX#DUE"
_JOB_LEASE_PK = "JOB#LEASE"
_LEASE_SECONDS = 60
_MAX_BACKOFF_SECONDS = 900


def _encode(value: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {key: _SERIALIZER.serialize(item) for key, item in value.items()}


def _decode(value: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {key: _DESERIALIZER.deserialize(item) for key, item in value.items()}


def _is_conditional_failure(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") in {
        "ConditionalCheckFailedException",
        "TransactionCanceledException",
    }


def _outbox_from_stream_record(record: dict[str, Any]) -> dict[str, Any] | None:
    dynamodb = record.get("dynamodb") or {}
    image = dynamodb.get("NewImage") or {}
    if not image:
        return None
    item = _decode(image)
    if item.get("record_type") != "outbox":
        return None
    return item


def _claim_outbox(
    ddb: Any,
    table_name: str,
    report_id: str,
    *,
    now: int,
    owner: str,
) -> dict[str, Any] | None:
    try:
        response = ddb.update_item(
            TableName=table_name,
            Key=_encode({"PK": f"REPORT#{report_id}", "SK": "OUTBOX"}),
            UpdateExpression=(
                "SET #state = :leased, lease_owner = :owner, "
                "lease_expires_at = :expiry, GSI1SK = :lease_sk, updated_at = :now "
                "ADD attempt_count :one"
            ),
            ConditionExpression=(
                "(#state = :pending AND next_attempt_at <= :now) OR "
                "(#state = :leased AND lease_expires_at <= :now)"
            ),
            ExpressionAttributeNames={"#state": "state"},
            ExpressionAttributeValues=_encode(
                {
                    ":leased": "leased",
                    ":owner": owner,
                    ":expiry": now + _LEASE_SECONDS,
                    ":lease_sk": f"{now + _LEASE_SECONDS:010d}#{report_id}",
                    ":now": now,
                    ":pending": "pending",
                    ":one": 1,
                }
            ),
            ReturnValues="ALL_NEW",
        )
        return _decode(response["Attributes"])
    except ClientError as exc:
        if _is_conditional_failure(exc):
            return None
        raise


def _release_for_retry(
    ddb: Any,
    table_name: str,
    report_id: str,
    *,
    owner: str,
    now: int,
    attempt_count: int,
) -> None:
    backoff = min(15 * (2 ** min(max(attempt_count - 1, 0), 6)), _MAX_BACKOFF_SECONDS)
    due = now + backoff
    ddb.update_item(
        TableName=table_name,
        Key=_encode({"PK": f"REPORT#{report_id}", "SK": "OUTBOX"}),
        UpdateExpression=(
            "SET #state = :pending, next_attempt_at = :due, "
            "GSI1PK = :index_pk, GSI1SK = :index_sk, updated_at = :now "
            "REMOVE lease_owner, lease_expires_at"
        ),
        ConditionExpression="#state = :leased AND lease_owner = :owner",
        ExpressionAttributeNames={"#state": "state"},
        ExpressionAttributeValues=_encode(
            {
                ":pending": "pending",
                ":leased": "leased",
                ":owner": owner,
                ":due": due,
                ":index_pk": _OUTBOX_PK,
                ":index_sk": f"{due:010d}#{report_id}",
                ":now": now,
            }
        ),
    )


def _mark_sent_and_queue_job(
    ddb: Any,
    table_name: str,
    report_id: str,
    *,
    owner: str,
    now: int,
) -> None:
    """Persist dispatch and job state together after SQS accepts the message."""
    transact = {
        "TransactItems": [
            {
                "Update": {
                    "TableName": table_name,
                    "Key": _encode({"PK": f"REPORT#{report_id}", "SK": "OUTBOX"}),
                    "UpdateExpression": (
                        "SET #state = :sent, sent_at = :now, updated_at = :now "
                        "REMOVE lease_owner, lease_expires_at, GSI1PK, GSI1SK"
                    ),
                    "ConditionExpression": "#state = :leased AND lease_owner = :owner",
                    "ExpressionAttributeNames": {"#state": "state"},
                    "ExpressionAttributeValues": _encode(
                        {":sent": "sent", ":leased": "leased", ":owner": owner, ":now": now}
                    ),
                }
            },
            {
                "Update": {
                    "TableName": table_name,
                    "Key": _encode({"PK": f"REPORT#{report_id}", "SK": "META"}),
                    "UpdateExpression": (
                        "SET #state = :queued, updated_at = :now, "
                        "#metadata.#status = :queued ADD revision :one"
                    ),
                    "ConditionExpression": "#state = :dispatch_pending",
                    "ExpressionAttributeNames": {
                        "#state": "state",
                        "#metadata": "metadata",
                        "#status": "status",
                    },
                    "ExpressionAttributeValues": _encode(
                        {
                            ":queued": "queued",
                            ":dispatch_pending": "dispatch_pending",
                            ":now": now,
                            ":one": 1,
                        }
                    ),
                }
            },
        ]
    }
    try:
        ddb.transact_write_items(**transact)
    except ClientError as exc:
        if not _is_conditional_failure(exc):
            raise
        # A worker can claim the job immediately after SQS accepts it. In that
        # race the job is already processing or terminal, so only finalize the
        # outbox item; never overwrite the worker's newer job state.
        job_response = ddb.get_item(
            TableName=table_name,
            Key=_encode({"PK": f"REPORT#{report_id}", "SK": "META"}),
            ConsistentRead=True,
        )
        job = _decode(job_response.get("Item") or {})
        if job.get("state") not in {"queued", "processing", "done", "error"}:
            raise
        ddb.update_item(
            TableName=table_name,
            Key=_encode({"PK": f"REPORT#{report_id}", "SK": "OUTBOX"}),
            UpdateExpression=(
                "SET #state = :sent, sent_at = :now, updated_at = :now "
                "REMOVE lease_owner, lease_expires_at, GSI1PK, GSI1SK"
            ),
            ConditionExpression="#state = :leased AND lease_owner = :owner",
            ExpressionAttributeNames={"#state": "state"},
            ExpressionAttributeValues=_encode(
                {":sent": "sent", ":leased": "leased", ":owner": owner, ":now": now}
            ),
        )


def dispatch_report(
    report_id: str,
    correlation_id: str,
    *,
    ddb: Any,
    sqs: Any,
    table_name: str,
    queue_url: str,
    now: int | None = None,
) -> bool:
    """Claim and enqueue one report ID; return False if another dispatcher owns it."""
    if not re.fullmatch(r"rpt_[0-9a-f]{18}", report_id):
        raise ValueError("Outbox report_id does not match the supported report ID format.")
    correlation_id = str(uuid.UUID(str(correlation_id)))
    now = int(time.time()) if now is None else int(now)
    owner = str(uuid.uuid4())
    leased = _claim_outbox(ddb, table_name, report_id, now=now, owner=owner)
    if leased is None:
        return False

    try:
        sqs.send_message(
            QueueUrl=queue_url,
            MessageBody=json.dumps(
                {
                    "schema_version": 1,
                    "report_id": report_id,
                    "correlation_id": correlation_id,
                },
                separators=(",", ":"),
            ),
        )
    except Exception:
        try:
            _release_for_retry(
                ddb,
                table_name,
                report_id,
                owner=owner,
                now=now,
                attempt_count=int(leased.get("attempt_count", 1)),
            )
        except Exception:
            LOGGER.exception("REPORT_OUTBOX_RELEASE_FAILED report_id=%s", report_id)
        LOGGER.exception("REPORT_OUTBOX_SEND_FAILED report_id=%s", report_id)
        raise

    _mark_sent_and_queue_job(ddb, table_name, report_id, owner=owner, now=now)
    LOGGER.info("REPORT_OUTBOX_SENT report_id=%s", report_id)
    return True


def _dispatch_stream_record(record: dict[str, Any], **clients: Any) -> None:
    outbox = _outbox_from_stream_record(record)
    if not outbox or outbox.get("state") not in {"pending", "leased"}:
        return
    dispatch_report(
        outbox["report_id"],
        str(outbox["correlation_id"]),
        **clients,
    )


def _reconcile_due_outbox(*, ddb: Any, **clients: Any) -> int:
    now = int(time.time())
    table_name = clients["table_name"]
    sent = 0
    last_key = None
    while True:
        request: dict[str, Any] = {
            "TableName": table_name,
            "IndexName": "report-jobs-work-index",
            "KeyConditionExpression": "GSI1PK = :pk AND GSI1SK <= :max",
            "ExpressionAttributeValues": _encode(
                {":pk": _OUTBOX_PK, ":max": f"{now:010d}#~"}
            ),
            "ProjectionExpression": "report_id, correlation_id, record_type, #state, next_attempt_at, lease_expires_at",
            "ExpressionAttributeNames": {"#state": "state"},
            "Limit": 100,
        }
        if last_key:
            request["ExclusiveStartKey"] = last_key
        response = ddb.query(**request)
        for raw_item in response.get("Items", []):
            item = _decode(raw_item)
            if item.get("record_type") != "outbox":
                continue
            if dispatch_report(
                item["report_id"],
                str(item["correlation_id"]),
                ddb=ddb,
                **clients,
            ):
                sent += 1
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return sent


def _reconcile_expired_processing(*, ddb: Any, table_name: str, now: int) -> int:
    """Requeue crashed workers and reset their sent outbox atomically.

    A worker can die after its SQS message has been moved to the DLQ. In that
    case no normal-queue delivery remains to reclaim the expired job. Returning
    both the job and its outbox to queued/pending lets the existing dispatcher
    create a fresh minimal SQS delivery without losing the request payload.
    """
    recovered = 0
    max_attempts = max(1, int(os.getenv("REPORT_QUEUE_MAX_RECEIVE_COUNT", "5")))
    last_key = None
    while True:
        request: dict[str, Any] = {
            "TableName": table_name,
            "IndexName": "report-jobs-work-index",
            "KeyConditionExpression": "GSI1PK = :pk AND GSI1SK <= :max",
            "ExpressionAttributeValues": _encode(
                {":pk": _JOB_LEASE_PK, ":max": f"{now:010d}#~"}
            ),
            "ProjectionExpression": "report_id, record_type, lease_expires_at, attempt_count",
            "Limit": 100,
        }
        if last_key:
            request["ExclusiveStartKey"] = last_key
        response = ddb.query(**request)
        for raw_item in response.get("Items", []):
            item = _decode(raw_item)
            report_id = item.get("report_id")
            if item.get("record_type") != "job" or not report_id:
                continue
            exhausted = int(item.get("attempt_count") or 0) >= max_attempts
            job_update = {
                "Update": {
                    "TableName": table_name,
                    "Key": _encode({"PK": f"REPORT#{report_id}", "SK": "META"}),
                    "UpdateExpression": (
                        "SET #state = :target, #metadata.#status = :target, "
                        "updated_at = :now ADD revision :one "
                        "REMOVE lease_token, lease_expires_at, heartbeat_at, GSI1PK, GSI1SK"
                        + (", request_payload" if exhausted else "")
                    ),
                    "ConditionExpression": "#state = :processing AND lease_expires_at <= :now",
                    "ExpressionAttributeNames": {
                        "#state": "state",
                        "#metadata": "metadata",
                        "#status": "status",
                    },
                    "ExpressionAttributeValues": _encode(
                        {
                            ":processing": "processing",
                            ":target": "error" if exhausted else "queued",
                            ":now": now,
                            ":one": 1,
                        }
                    ),
                }
            }
            if exhausted:
                job_update["Update"]["UpdateExpression"] = job_update["Update"][
                    "UpdateExpression"
                ].replace(
                    "SET #state = :target, #metadata.#status = :target,",
                    "SET #state = :target, #metadata.#status = :target, #metadata.#error = :error,",
                )
                job_update["Update"]["ExpressionAttributeNames"]["#error"] = "error"
                job_update["Update"]["ExpressionAttributeValues"] = _encode(
                    {
                        ":processing": "processing",
                        ":target": "error",
                        ":error": "REPORT_WORKER_LEASE_EXPIRED",
                        ":now": now,
                        ":one": 1,
                    }
                )
            transaction_items = [job_update]
            if not exhausted:
                transaction_items.append(
                    {
                        "Update": {
                            "TableName": table_name,
                            "Key": _encode({"PK": f"REPORT#{report_id}", "SK": "OUTBOX"}),
                            "UpdateExpression": (
                                "SET #state = :pending, next_attempt_at = :now, "
                                "GSI1PK = :outbox_pk, GSI1SK = :outbox_sk, "
                                "updated_at = :now REMOVE sent_at, lease_owner, lease_expires_at"
                            ),
                            "ConditionExpression": "#state = :sent",
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": _encode(
                                {
                                    ":sent": "sent",
                                    ":pending": "pending",
                                    ":outbox_pk": _OUTBOX_PK,
                                    ":outbox_sk": f"{now:010d}#{report_id}",
                                    ":now": now,
                                }
                            ),
                        }
                    }
                )
            try:
                ddb.transact_write_items(TransactItems=transaction_items)
                recovered += 1
                if exhausted:
                    LOGGER.error(
                        "REPORT_JOB_TERMINAL_FAILURE report_id=%s reason=lease_expired",
                        report_id,
                    )
            except ClientError as exc:
                if not _is_conditional_failure(exc):
                    raise
                # A heartbeat/reclaim or dispatch transition won the race.
                continue
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return recovered


def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Lambda entry point for DynamoDB Streams and scheduled reconciliation."""
    table_name = os.environ["REPORT_JOBS_TABLE"]
    queue_url = os.environ["REPORT_JOBS_QUEUE_URL"]
    client_options: dict[str, Any] = {
        "region_name": os.getenv("AWS_REGION") or "us-east-1"
    }
    # Production leaves this unset and uses the standard AWS SDK provider
    # chain. The local validation stack pins both clients to LocalStack.
    endpoint = os.getenv("AWS_ENDPOINT_URL")
    if endpoint:
        client_options["endpoint_url"] = endpoint
    ddb = boto3.client("dynamodb", **client_options)
    sqs = boto3.client("sqs", **client_options)
    clients = {
        "ddb": ddb,
        "sqs": sqs,
        "table_name": table_name,
        "queue_url": queue_url,
    }

    if event.get("source") == "aws.events":
        count = _reconcile_due_outbox(**clients)
        recovered = _reconcile_expired_processing(
            ddb=ddb, table_name=table_name, now=int(time.time())
        )
        LOGGER.info(
            "REPORT_OUTBOX_RECONCILED sent_count=%s recovered_expired_jobs=%s",
            count,
            recovered,
        )
        return {"sent_count": count, "recovered_expired_jobs": recovered}

    failures = []
    for record in event.get("Records") or []:
        try:
            _dispatch_stream_record(record, **clients)
        except Exception:
            LOGGER.exception("REPORT_OUTBOX_STREAM_RECORD_FAILED")
            sequence = (record.get("dynamodb") or {}).get("SequenceNumber")
            if sequence:
                failures.append({"itemIdentifier": sequence})
    return {"batchItemFailures": failures}
