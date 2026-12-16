"""DynamoDB/S3 adapter for durable report job state."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from copy import deepcopy
from decimal import Decimal
from typing import Any, Optional

import boto3
from botocore.config import Config
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from ..schemas.report_jobs import ReportJobState, public_report_status, validate_report_job_transition


_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()
_OWNER_SCOPE_PATTERN = re.compile(r"^[a-f0-9]{64}$")
_REPORT_ID_PATTERN = re.compile(r"^rpt_[0-9a-f]{18}$")
_OWNER_CURSOR_PATTERN = re.compile(r"^\d{20}#rpt_[0-9a-f]{18}$")
_APPLICATION_SCOPE_HASH = hashlib.sha256(b"wh-ephemeris-application").hexdigest()


def _aws_client(service: str) -> Any:
    """Build production AWS clients or endpoint-pinned LocalStack clients.

    Keeping the endpoint opt-in means production continues to use the normal
    SDK credential/provider chain. Local durable-report Compose sets
    ``AWS_ENDPOINT_URL`` so API and worker always use the same local services.
    """
    kwargs: dict[str, Any] = {"region_name": os.getenv("AWS_REGION") or "us-east-1"}
    endpoint = (
        os.getenv(f"{service.upper()}_ENDPOINT_URL")
        or os.getenv("AWS_ENDPOINT_URL")
    )
    if endpoint:
        kwargs["endpoint_url"] = endpoint
        if service == "s3":
            kwargs["config"] = Config(s3={"addressing_style": "path"})
    return boto3.client(service, **kwargs)


class ReportJobIdempotencyConflict(RuntimeError):
    """A scoped idempotency key was reused for a different complete request."""


class ReportJobLeaseLost(RuntimeError):
    """The caller no longer owns the active processing attempt for a report."""


class DynamoDBReportJobStore:
    """DynamoDB job/outbox store with S3-backed typed report outputs.

    Reports belong to the calling application. The fixed scope below is only
    used to preserve the table's idempotency key layout; it is not an identity
    or an authorization credential.
    """

    def __init__(
        self,
        table_name: str,
        *,
        artifact_bucket: str,
        ddb_client: Any | None = None,
        s3_client: Any | None = None,
        lease_seconds: int = 300,
    ) -> None:
        if not table_name.strip():
            raise ValueError("A DynamoDB report-job table name is required.")
        if not artifact_bucket.strip():
            raise ValueError("An S3 report-artifact bucket is required.")
        if lease_seconds < 30 or lease_seconds > 43200:
            raise ValueError("Job lease duration must be between 30 and 43,200 seconds.")
        self.table_name = table_name
        self.artifact_bucket = artifact_bucket
        self.ddb = ddb_client or _aws_client("dynamodb")
        self.s3 = s3_client or _aws_client("s3")
        self.lease_seconds = lease_seconds

    @staticmethod
    def _hash(value: Any) -> str:
        serialized = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _validate_scope(owner_scope_hash: str | None) -> str:
        if not isinstance(owner_scope_hash, str) or not _OWNER_SCOPE_PATTERN.fullmatch(owner_scope_hash):
            raise ValueError(
                "DynamoDB report jobs require a server-derived 64-character owner scope hash."
            )
        return owner_scope_hash

    @classmethod
    def _to_ddb(cls, value: Any) -> Any:
        if isinstance(value, float):
            return Decimal(str(value))
        if isinstance(value, dict):
            return {str(key): cls._to_ddb(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [cls._to_ddb(item) for item in value]
        return value

    @classmethod
    def _from_ddb(cls, value: Any) -> Any:
        if isinstance(value, Decimal):
            if value % 1 == 0:
                return int(value)
            return float(value)
        if isinstance(value, dict):
            return {key: cls._from_ddb(item) for key, item in value.items()}
        if isinstance(value, list):
            return [cls._from_ddb(item) for item in value]
        return value

    @classmethod
    def _encode(cls, item: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {key: _SERIALIZER.serialize(cls._to_ddb(value)) for key, value in item.items()}

    @classmethod
    def _decode(cls, item: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return cls._from_ddb({key: _DESERIALIZER.deserialize(value) for key, value in item.items()})

    @staticmethod
    def _report_key(rid: str, sort_key: str = "META") -> dict[str, str]:
        return {"PK": f"REPORT#{rid}", "SK": sort_key}

    def _scoped_fingerprint(
        self, request_fingerprint: str, idempotency_key: Optional[str]
    ) -> str:
        # Product request fingerprints already include the idempotency key
        # where it is part of the complete request. Preserve the fingerprint
        # unchanged so lookup and create derive the same DynamoDB key.
        del idempotency_key
        return request_fingerprint

    def get(self, rid: str) -> Optional[dict]:
        if not _REPORT_ID_PATTERN.fullmatch(rid):
            return None
        response = self.ddb.get_item(
            TableName=self.table_name,
            Key=self._encode(self._report_key(rid)),
            ConsistentRead=True,
        )
        raw_item = response.get("Item")
        if not raw_item:
            return None
        item = self._decode(raw_item)
        metadata = deepcopy(item.get("metadata") or {})
        metadata["status"] = public_report_status(item["state"])
        metadata["payload"] = item.get("request_payload")
        metadata["product"] = item.get("product")
        metadata["created_at"] = item.get("created_at")
        metadata["fingerprint"] = item.get("request_fingerprint")
        metadata["owner_scope_hash"] = item.get("owner_scope_hash")
        metadata["correlation_id"] = item.get("correlation_id")
        metadata["attempt_count"] = item.get("attempt_count", 0)
        return metadata

    def find_by_fingerprint(
        self, fprint: str, *, owner_scope_hash: str | None = None,
        idempotency_key: str | None = None,
    ) -> Optional[str]:
        owner_scope_hash = self._validate_scope(
            owner_scope_hash or _APPLICATION_SCOPE_HASH
        )
        scoped = self._scoped_fingerprint(fprint, idempotency_key)
        response = self.ddb.get_item(
            TableName=self.table_name,
            Key=self._encode(
                {"PK": f"OWNER#{owner_scope_hash}", "SK": f"IDEMPOTENCY#{scoped}"}
            ),
            ConsistentRead=True,
        )
        item = self._decode(response.get("Item") or {})
        return item.get("report_id")

    def list_for_owner(
        self,
        owner_scope_hash: str,
        *,
        limit: int = 25,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """List minimal report summaries for one verified registered account."""
        owner_scope_hash = self._validate_scope(owner_scope_hash)
        page_size = max(1, min(int(limit), 100))
        query: dict[str, Any] = {
            "TableName": self.table_name,
            "IndexName": "report-jobs-owner-index",
            "KeyConditionExpression": "GSI2PK = :owner",
            "ExpressionAttributeValues": self._encode(
                {":owner": f"OWNER#{owner_scope_hash}"}
            ),
            "ProjectionExpression": "PK, SK, GSI2PK, GSI2SK, report_id, product, #state, created_at, updated_at",
            "ExpressionAttributeNames": {"#state": "state"},
            "ScanIndexForward": False,
            "Limit": page_size,
        }
        if cursor:
            if not isinstance(cursor, str) or not _OWNER_CURSOR_PATTERN.fullmatch(cursor):
                raise ValueError("Invalid report-list cursor.")
            report_id = cursor.rsplit("#", 1)[1]
            query["ExclusiveStartKey"] = self._encode(
                {
                    "PK": f"REPORT#{report_id}",
                    "SK": "META",
                    "GSI2PK": f"OWNER#{owner_scope_hash}",
                    "GSI2SK": cursor,
                }
            )
        response = self.ddb.query(**query)
        summaries = []
        for raw in response.get("Items", []):
            item = self._decode(raw)
            summaries.append(
                {
                    "report_id": item.get("report_id"),
                    "product": item.get("product"),
                    "status": public_report_status(item["state"]),
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                }
            )
        last_key = self._decode(response.get("LastEvaluatedKey") or {})
        next_cursor = last_key.get("GSI2SK") if last_key else None
        return summaries, next_cursor

    def create(
        self,
        payload: dict,
        idempotency_key: Optional[str],
        *,
        request_fingerprint: Optional[str] = None,
        owner_scope_hash: str | None = None,
    ) -> str:
        owner_scope_hash = self._validate_scope(
            owner_scope_hash or _APPLICATION_SCOPE_HASH
        )
        fingerprint = request_fingerprint or self._hash(
            {"payload": payload, "idempotency_key": idempotency_key or ""}
        )
        scoped_fingerprint = self._scoped_fingerprint(fingerprint, idempotency_key)
        idempotency_key_hash = (
            hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
            if idempotency_key
            else None
        )
        report_id = f"rpt_{uuid.uuid4().hex[:18]}"
        correlation_id = str(uuid.uuid4())
        now = time.time()
        now_epoch = int(now)
        product = str(payload.get("product") or "unknown")
        metadata = {
            "status": "queued",
            "product": product,
            "created_at": now,
            "fingerprint": fingerprint,
            "file_path": None,
            "error": None,
        }
        job_item = {
            **self._report_key(report_id),
            "record_type": "job",
            "report_id": report_id,
            "product": product,
            "state": ReportJobState.DISPATCH_PENDING.value,
            "metadata": metadata,
            "request_payload": payload,
            "request_fingerprint": fingerprint,
            "owner_scope_hash": owner_scope_hash,
            "GSI2PK": f"OWNER#{owner_scope_hash}",
            "GSI2SK": f"{int(now * 1_000_000):020d}#{report_id}",
            "idempotency_key_hash": idempotency_key_hash,
            "correlation_id": correlation_id,
            "created_at": now,
            "updated_at": now_epoch,
            "attempt_count": 0,
            "revision": 1,
        }
        outbox_item = {
            **self._report_key(report_id, "OUTBOX"),
            "record_type": "outbox",
            "report_id": report_id,
            "correlation_id": correlation_id,
            "state": "pending",
            "attempt_count": 0,
            "next_attempt_at": now_epoch,
            "created_at": now_epoch,
            "updated_at": now_epoch,
            "GSI1PK": "OUTBOX#DUE",
            "GSI1SK": f"{now_epoch:010d}#{report_id}",
        }
        idempotency_item = {
            "PK": f"OWNER#{owner_scope_hash}",
            "SK": f"IDEMPOTENCY#{scoped_fingerprint}",
            "record_type": "idempotency",
            "report_id": report_id,
            "request_fingerprint": fingerprint,
            "idempotency_key_hash": idempotency_key_hash,
            "created_at": now_epoch,
        }
        transaction = [
            {
                "Put": {
                    "TableName": self.table_name,
                    "Item": self._encode(job_item),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
            {
                "Put": {
                    "TableName": self.table_name,
                    "Item": self._encode(outbox_item),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
            {
                "Put": {
                    "TableName": self.table_name,
                    "Item": self._encode(idempotency_item),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
        ]
        try:
            self.ddb.transact_write_items(TransactItems=transaction)
            return report_id
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            existing = self.ddb.get_item(
                TableName=self.table_name,
                Key=self._encode(
                    {
                        "PK": f"OWNER#{owner_scope_hash}",
                        "SK": f"IDEMPOTENCY#{scoped_fingerprint}",
                    }
                ),
                ConsistentRead=True,
            )
            record = self._decode(existing.get("Item") or {})
            if (
                record.get("report_id")
                and record.get("request_fingerprint") == fingerprint
            ):
                existing_id = str(record["report_id"])
                existing_job = self.ddb.get_item(
                    TableName=self.table_name,
                    Key=self._encode(self._report_key(existing_id)),
                    ConsistentRead=True,
                )
                existing_item = self._decode(existing_job.get("Item") or {})
                if existing_item.get("state") == ReportJobState.ERROR.value:
                    self._retry_failed_job(
                        existing_id,
                        existing_item,
                        payload=payload,
                        product=product,
                        fingerprint=fingerprint,
                        owner_scope_hash=owner_scope_hash,
                        idempotency_key_hash=idempotency_key_hash,
                    )
                return existing_id
            raise ReportJobIdempotencyConflict(
                "The idempotency record exists but does not match the complete request."
            ) from exc

    def _retry_failed_job(
        self,
        report_id: str,
        item: dict[str, Any],
        *,
        payload: dict,
        product: str,
        fingerprint: str,
        owner_scope_hash: str,
        idempotency_key_hash: str | None,
    ) -> None:
        """Atomically reopen an errored idempotent job and its outbox record."""
        now = time.time()
        now_epoch = int(now)
        correlation_id = str(uuid.uuid4())
        metadata = {
            "status": "queued",
            "product": product,
            "created_at": now,
            "fingerprint": fingerprint,
            "file_path": None,
            "error": None,
        }
        old_revision = int(item.get("revision", 0))
        try:
            self.ddb.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._encode(self._report_key(report_id)),
                            "UpdateExpression": (
                                "SET #state = :dispatch_pending, metadata = :metadata, "
                                "request_payload = :payload, request_fingerprint = :fingerprint, "
                                "owner_scope_hash = :owner, idempotency_key_hash = :idk, "
                                "correlation_id = :correlation, updated_at = :now, "
                                "attempt_count = :zero REMOVE heartbeat_at, "
                                "lease_expires_at, GSI1PK, GSI1SK ADD revision :one"
                            ),
                            "ConditionExpression": (
                                "#state = :error AND revision = :revision"
                            ),
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": self._encode(
                                {
                                    ":dispatch_pending": ReportJobState.DISPATCH_PENDING.value,
                                    ":error": ReportJobState.ERROR.value,
                                    ":metadata": metadata,
                                    ":payload": payload,
                                    ":fingerprint": fingerprint,
                                    ":owner": owner_scope_hash,
                                    ":idk": idempotency_key_hash,
                                    ":correlation": correlation_id,
                                    ":now": now_epoch,
                                    ":zero": 0,
                                    ":one": 1,
                                    ":revision": old_revision,
                                }
                            ),
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._encode(self._report_key(report_id, "OUTBOX")),
                            "UpdateExpression": (
                                "SET #state = :pending, correlation_id = :correlation, "
                                "attempt_count = :zero, next_attempt_at = :now, "
                                "updated_at = :now, GSI1PK = :due_pk, GSI1SK = :due_sk "
                                "REMOVE lease_owner, lease_expires_at, sent_at"
                            ),
                            "ConditionExpression": "attribute_exists(PK)",
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": self._encode(
                                {
                                    ":pending": "pending",
                                    ":correlation": correlation_id,
                                    ":zero": 0,
                                    ":now": now_epoch,
                                    ":due_pk": "OUTBOX#DUE",
                                    ":due_sk": f"{now_epoch:010d}#{report_id}",
                                }
                            ),
                        }
                    },
                ]
            )
        except ClientError as exc:
            # A concurrent retry or worker transition won. The caller can
            # safely return the stable report ID; dispatch/claim remains
            # protected by the job revision and outbox lease conditions.
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            latest = self.ddb.get_item(
                TableName=self.table_name,
                Key=self._encode(self._report_key(report_id)),
                ConsistentRead=True,
            )
            latest_item = self._decode(latest.get("Item") or {})
            if latest_item.get("state") == ReportJobState.ERROR.value:
                raise RuntimeError("Could not safely reopen the failed report job.") from exc

    def update(
        self, rid: str, *, lease_token: str | None = None, **patch: Any
    ) -> None:
        if not _REPORT_ID_PATTERN.fullmatch(rid):
            return
        for _ in range(5):
            response = self.ddb.get_item(
                TableName=self.table_name,
                Key=self._encode(self._report_key(rid)),
                ConsistentRead=True,
            )
            if not response.get("Item"):
                return
            item = self._decode(response["Item"])
            metadata = deepcopy(item.get("metadata") or {})
            previous = ReportJobState(item["state"])
            if previous == ReportJobState.PROCESSING:
                current_token = item.get("lease_token")
                if current_token:
                    if not lease_token or not hmac.compare_digest(current_token, lease_token):
                        raise ReportJobLeaseLost(
                            f"Worker no longer owns report job {rid}."
                        )
                elif lease_token:
                    raise ReportJobLeaseLost(
                        f"Worker lease for report job {rid} changed."
                    )
            if previous == ReportJobState.DONE:
                if all(metadata.get(key) == value for key, value in patch.items()):
                    return
                raise ValueError("Completed report jobs are immutable.")
            next_state = previous
            requested_status = patch.get("status")
            if requested_status is not None:
                status_value = str(requested_status)
                next_state = ReportJobState(status_value)
                validate_report_job_transition(previous, next_state)
            metadata.update(patch)
            if next_state == ReportJobState.DONE:
                metadata.pop("error", None)
                metadata.pop("last_attempt_error", None)
            metadata["status"] = public_report_status(next_state)
            item["state"] = next_state.value
            item["metadata"] = metadata
            item["updated_at"] = int(time.time())
            item["revision"] = int(item.get("revision", 0)) + 1
            if patch.get("payload", object()) is None:
                item.pop("request_payload", None)
            elif "payload" in patch:
                item["request_payload"] = patch["payload"]
            if next_state == ReportJobState.PROCESSING:
                expiry = int(item.get("lease_expires_at") or (time.time() + self.lease_seconds))
                item["lease_expires_at"] = expiry
                item["heartbeat_at"] = int(time.time())
                item["GSI1PK"] = "JOB#LEASE"
                item["GSI1SK"] = f"{expiry:010d}#{rid}"
            else:
                for key in (
                    "lease_token",
                    "lease_expires_at",
                    "heartbeat_at",
                    "GSI1PK",
                    "GSI1SK",
                ):
                    item.pop(key, None)
            if next_state == ReportJobState.DONE:
                if not (metadata.get("storage_key") or metadata.get("artifact")):
                    raise ValueError("A durable report cannot complete without an S3 artifact key.")
                item.pop("request_payload", None)
            elif next_state == ReportJobState.ERROR:
                item.pop("request_payload", None)
            old_revision = int(item.get("revision", 1)) - 1
            condition = "revision = :revision"
            values: dict[str, Any] = {":revision": old_revision}
            request: dict[str, Any] = {}
            if previous == ReportJobState.PROCESSING:
                condition += " AND #state = :processing"
                request["ExpressionAttributeNames"] = {"#state": "state"}
                if lease_token:
                    condition += " AND lease_token = :lease_token"
                    values[":lease_token"] = lease_token
                else:
                    condition += " AND attribute_not_exists(lease_token)"
            try:
                self.ddb.put_item(
                    TableName=self.table_name,
                    Item=self._encode(item),
                    ConditionExpression=condition,
                    ExpressionAttributeValues=self._encode(
                        {
                            **values,
                            **(
                                {":processing": ReportJobState.PROCESSING.value}
                                if previous == ReportJobState.PROCESSING
                                else {}
                            ),
                        }
                    ),
                    **request,
                )
                return
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    continue
                raise
        raise RuntimeError(f"Could not update report job {rid} after concurrent changes.")

    def claim(self, rid: str, *, lease_token: str | None = None) -> bool:
        if not _REPORT_ID_PATTERN.fullmatch(rid):
            return False
        if lease_token and not re.fullmatch(r"[a-f0-9]{32,64}", lease_token):
            raise ValueError("A report worker lease token must be 32 to 64 lowercase hex characters.")
        # SQS can deliver immediately after the dispatcher sends a message,
        # while that dispatcher is still changing the job from
        # dispatch_pending to queued. Retry a conditional conflict against a
        # strongly consistent read so that this expected handoff race does not
        # strand a valid message until its visibility timeout expires.
        for _attempt in range(3):
            response = self.ddb.get_item(
                TableName=self.table_name,
                Key=self._encode(self._report_key(rid)),
                ConsistentRead=True,
            )
            if not response.get("Item"):
                return False
            item = self._decode(response["Item"])
            state = item.get("state")
            now = int(time.time())
            can_claim_queued = state in {
                ReportJobState.DISPATCH_PENDING.value,
                ReportJobState.QUEUED.value,
            }
            can_reclaim_expired = (
                state == ReportJobState.PROCESSING.value
                and int(item.get("lease_expires_at") or 0) <= now
            )
            if not can_claim_queued and not can_reclaim_expired:
                return False
            expiry = now + self.lease_seconds
            condition = "#state = :current AND revision = :revision"
            if can_reclaim_expired:
                condition += " AND lease_expires_at <= :now"
            update_expression = (
                "SET #state = :processing, updated_at = :now, heartbeat_at = :now, "
                "lease_expires_at = :expiry, GSI1PK = :lease_pk, GSI1SK = :lease_sk, "
                "#metadata.#status = :processing ADD attempt_count :one, revision :one"
            )
            if lease_token:
                update_expression = update_expression.replace(
                    "#metadata.#status = :processing",
                    "lease_token = :lease_token, #metadata.#status = :processing",
                )
            try:
                self.ddb.update_item(
                    TableName=self.table_name,
                    Key=self._encode(self._report_key(rid)),
                    UpdateExpression=update_expression,
                    ConditionExpression=condition,
                    ExpressionAttributeNames={
                        "#state": "state",
                        "#metadata": "metadata",
                        "#status": "status",
                    },
                    ExpressionAttributeValues=self._encode(
                        {
                            ":processing": ReportJobState.PROCESSING.value,
                            ":current": state,
                            ":now": now,
                            ":expiry": expiry,
                            ":lease_pk": "JOB#LEASE",
                            ":lease_sk": f"{expiry:010d}#{rid}",
                            ":revision": int(item.get("revision", 0)),
                            ":one": 1,
                            **({":lease_token": lease_token} if lease_token else {}),
                        }
                    ),
                )
                return True
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                    raise
        return False

    def heartbeat(self, rid: str, *, lease_token: str | None = None) -> bool:
        now = int(time.time())
        expiry = now + self.lease_seconds
        try:
            self.ddb.update_item(
                TableName=self.table_name,
                Key=self._encode(self._report_key(rid)),
                UpdateExpression=(
                    "SET heartbeat_at = :now, lease_expires_at = :expiry, "
                    "GSI1PK = :lease_pk, GSI1SK = :lease_sk, updated_at = :now "
                    "ADD revision :one"
                ),
                ConditionExpression=(
                    "#state = :processing AND lease_token = :lease_token"
                    if lease_token
                    else "#state = :processing AND attribute_not_exists(lease_token)"
                ),
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues=self._encode(
                    {
                        ":now": now,
                        ":expiry": expiry,
                        ":lease_pk": "JOB#LEASE",
                        ":lease_sk": f"{expiry:010d}#{rid}",
                        ":processing": ReportJobState.PROCESSING.value,
                        ":one": 1,
                        **({":lease_token": lease_token} if lease_token else {}),
                    }
                ),
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def get_worker_state(self, rid: str) -> Optional[dict[str, Any]]:
        """Read only the fields needed to coordinate SQS acknowledgement."""
        if not _REPORT_ID_PATTERN.fullmatch(rid):
            return None
        response = self.ddb.get_item(
            TableName=self.table_name,
            Key=self._encode(self._report_key(rid)),
            ConsistentRead=True,
            ProjectionExpression="#state, lease_token, lease_expires_at",
            ExpressionAttributeNames={"#state": "state"},
        )
        item = self._decode(response.get("Item") or {})
        if not item:
            return None
        return {
            "status": public_report_status(item["state"]),
            "state": item["state"],
            "lease_token": item.get("lease_token"),
            "lease_expires_at": item.get("lease_expires_at"),
        }

    def fail_attempt(
        self,
        rid: str,
        *,
        lease_token: str,
        error: str,
        terminal: bool,
        max_attempts: int = 5,
    ) -> None:
        """Release a failed attempt for SQS retry or persist its terminal error."""
        if not _REPORT_ID_PATTERN.fullmatch(rid):
            raise ValueError("Invalid report ID for worker failure update.")
        max_attempts = max(1, int(max_attempts))
        now = int(time.time())
        for _ in range(5):
            response = self.ddb.get_item(
                TableName=self.table_name,
                Key=self._encode(self._report_key(rid)),
                ConsistentRead=True,
            )
            raw = response.get("Item")
            if not raw:
                raise ReportJobLeaseLost(f"Report job {rid} no longer exists.")
            item = self._decode(raw)
            if (
                item.get("state") != ReportJobState.PROCESSING.value
                or not hmac.compare_digest(str(item.get("lease_token") or ""), lease_token)
            ):
                raise ReportJobLeaseLost(f"Worker no longer owns report job {rid}.")
            is_terminal = terminal or int(item.get("attempt_count") or 0) >= max_attempts
            target = ReportJobState.ERROR if is_terminal else ReportJobState.QUEUED
            metadata = deepcopy(item.get("metadata") or {})
            metadata["status"] = public_report_status(target)
            if is_terminal:
                metadata["error"] = error
            else:
                metadata.pop("error", None)
            item["state"] = target.value
            item["metadata"] = metadata
            item["updated_at"] = now
            item["revision"] = int(item.get("revision", 0)) + 1
            for key in ("lease_token", "lease_expires_at", "heartbeat_at", "GSI1PK", "GSI1SK"):
                item.pop(key, None)
            if is_terminal:
                item.pop("request_payload", None)
            try:
                self.ddb.put_item(
                    TableName=self.table_name,
                    Item=self._encode(item),
                    ConditionExpression=(
                        "revision = :revision AND #state = :processing "
                        "AND lease_token = :lease_token"
                    ),
                    ExpressionAttributeNames={"#state": "state"},
                    ExpressionAttributeValues=self._encode(
                        {
                            ":revision": int(item["revision"]) - 1,
                            ":processing": ReportJobState.PROCESSING.value,
                            ":lease_token": lease_token,
                        }
                    ),
                )
                return
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                if code == "ConditionalCheckFailedException":
                    continue
                raise
        raise ReportJobLeaseLost(f"Could not persist failure for report job {rid}.")

    def requeue_stale_processing(self, stale_after_seconds: float = 120) -> list[str]:
        """Release expired processing leases; SQS visibility controls redelivery."""
        del stale_after_seconds  # DynamoDB lease expiry is the authoritative cutoff.
        now = int(time.time())
        due_sort_key = f"{now:010d}#~"
        recovered: list[str] = []
        last_key = None
        while True:
            query: dict[str, Any] = {
                "TableName": self.table_name,
                "IndexName": "report-jobs-work-index",
                "KeyConditionExpression": "GSI1PK = :lease_pk AND GSI1SK <= :now",
                "ExpressionAttributeValues": self._encode(
                    {":lease_pk": "JOB#LEASE", ":now": due_sort_key}
                ),
                "ProjectionExpression": "PK, SK, report_id, lease_expires_at",
                "Limit": 100,
            }
            if last_key:
                query["ExclusiveStartKey"] = last_key
            response = self.ddb.query(**query)
            for raw in response.get("Items", []):
                item = self._decode(raw)
                rid = item.get("report_id")
                if not rid:
                    continue
                try:
                    self.ddb.update_item(
                        TableName=self.table_name,
                        Key=self._encode(self._report_key(rid)),
                        UpdateExpression=(
                            "SET #state = :queued, #metadata.#status = :queued, "
                            "updated_at = :now ADD revision :one "
                            "REMOVE lease_token, heartbeat_at, lease_expires_at, GSI1PK, GSI1SK"
                        ),
                        ConditionExpression=(
                            "#state = :processing AND lease_expires_at <= :now"
                        ),
                        ExpressionAttributeNames={
                            "#state": "state",
                            "#metadata": "metadata",
                            "#status": "status",
                        },
                        ExpressionAttributeValues=self._encode(
                            {
                                ":queued": ReportJobState.QUEUED.value,
                                ":processing": ReportJobState.PROCESSING.value,
                                ":now": now,
                                ":one": 1,
                            }
                        ),
                    )
                    recovered.append(rid)
                except ClientError as exc:
                    if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                        raise
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                return recovered

    def queued_ids(self) -> list[str]:
        """SQS is authoritative in durable mode; do not scan DynamoDB for work."""
        return []

    def store_career_report_json(
        self,
        rid: str,
        report_json: dict,
        *,
        lease_token: str | None = None,
    ) -> None:
        self.store_report_output(
            rid, "career_forecast", report_json, lease_token=lease_token
        )

    def get_career_report_json(self, rid: str) -> Optional[dict]:
        return self.get_report_output(rid, "career_forecast")

    def store_report_output(
        self,
        rid: str,
        output_type: str,
        output: dict,
        *,
        lease_token: str | None = None,
    ) -> None:
        if not _REPORT_ID_PATTERN.fullmatch(rid):
            raise ValueError("Invalid report ID for typed output storage.")
        if not re.fullmatch(r"[a-z0-9_-]{1,80}", output_type):
            raise ValueError("Invalid typed-output name.")
        if lease_token and not re.fullmatch(r"[a-f0-9]{32,64}", lease_token):
            raise ValueError("Invalid report worker lease token.")
        body = json.dumps(output, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
        s3_key = (
            f"reports/{rid}/attempts/{lease_token}/outputs/{output_type}.json"
            if lease_token
            else f"reports/{rid}/outputs/{output_type}.json"
        )
        self.s3.put_object(
            Bucket=self.artifact_bucket,
            Key=s3_key,
            Body=body,
            ContentType="application/json; charset=utf-8",
            ServerSideEncryption="AES256",
        )
        pointer = self._encode(
            {
                "PK": f"REPORT#{rid}",
                "SK": f"OUTPUT#{output_type}",
                "record_type": "output_pointer",
                "output_type": output_type,
                "s3_key": s3_key,
                "updated_at": int(time.time()),
            }
        )
        if lease_token:
            try:
                self.ddb.transact_write_items(
                    TransactItems=[
                        {
                            "ConditionCheck": {
                                "TableName": self.table_name,
                                "Key": self._encode(self._report_key(rid)),
                                "ConditionExpression": (
                                    "#state = :processing AND lease_token = :lease_token"
                                ),
                                "ExpressionAttributeNames": {"#state": "state"},
                                "ExpressionAttributeValues": self._encode(
                                    {
                                        ":processing": ReportJobState.PROCESSING.value,
                                        ":lease_token": lease_token,
                                    }
                                ),
                            }
                        },
                        {"Put": {"TableName": self.table_name, "Item": pointer}},
                    ]
                )
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in {
                    "TransactionCanceledException",
                    "ConditionalCheckFailedException",
                }:
                    raise ReportJobLeaseLost(
                        f"Worker no longer owns report job {rid}."
                    ) from exc
                raise
        else:
            self.ddb.put_item(TableName=self.table_name, Item=pointer)

    def get_report_output(self, rid: str, output_type: str) -> Optional[dict]:
        response = self.ddb.get_item(
            TableName=self.table_name,
            Key=self._encode({"PK": f"REPORT#{rid}", "SK": f"OUTPUT#{output_type}"}),
            ConsistentRead=True,
        )
        pointer = self._decode(response.get("Item") or {})
        if not pointer.get("s3_key"):
            return None
        try:
            result = self.s3.get_object(Bucket=self.artifact_bucket, Key=pointer["s3_key"])
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise
        return json.loads(result["Body"].read().decode("utf-8"))

    def get_report_artifact(self, rid: str) -> Optional[dict[str, Any]]:
        """Open a private report object for an already-authorized API download."""
        job = self.get(rid)
        if not job or job.get("status") != "done":
            return None
        key = job.get("storage_key")
        artifact = job.get("artifact")
        if not key and isinstance(artifact, dict):
            key = artifact.get("pdf_key")
        if not isinstance(key, str) or not key:
            return None
        # Report artifacts must remain in the dedicated reports namespace.
        if not key.startswith("reports/") or ".." in key.split("/"):
            raise ValueError("Report artifact key is outside the reports namespace.")
        try:
            response = self.s3.get_object(Bucket=self.artifact_bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise
        return {
            "body": response["Body"],
            "content_length": response.get("ContentLength"),
            "content_type": response.get("ContentType") or "application/pdf",
            "etag": response.get("ETag"),
        }

    def restore_completed_file(self, rid: str, file_path: str) -> Optional[dict]:
        """Local-PDF recovery is not applicable to the durable S3 backend."""
        del rid, file_path
        return None
