"""SQS consumer for the separately scaled durable report-worker service."""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
import urllib.request
import uuid
from typing import Any

from pydantic import ValidationError

from ..schemas.report_jobs import ReportQueueMessage
from ..services.dynamodb_job_store import DynamoDBReportJobStore
from ..services.job_store import STORE
from .render_report import enqueue_claimed_report_job, ensure_worker_started


logger = logging.getLogger("whathoroscope.report_worker")
_shutdown = threading.Event()


class TaskScaleInProtection:
    """Protect an ECS service task only while it owns an active report lease."""

    def __init__(self, ecs_client: Any | None = None) -> None:
        self.ecs = ecs_client
        self.required = os.getenv("REPORT_TASK_PROTECTION_REQUIRED", "false").strip().casefold() == "true"
        self._task: dict[str, str] | None = None

    def _task_identity(self) -> dict[str, str] | None:
        if self._task:
            return self._task
        metadata_uri = os.getenv("ECS_CONTAINER_METADATA_URI_V4", "").rstrip("/")
        if not metadata_uri:
            if self.required:
                raise RuntimeError("ECS task metadata is required for report task protection.")
            return None
        with urllib.request.urlopen(f"{metadata_uri}/task", timeout=3) as response:
            metadata = json.loads(response.read().decode("utf-8"))
        task_arn = str(metadata.get("TaskARN") or "")
        if not task_arn:
            raise RuntimeError("ECS task metadata did not include TaskARN.")
        cluster = os.getenv("REPORT_ECS_CLUSTER") or metadata.get("Cluster")
        if not cluster:
            arn_parts = task_arn.split(":", 5)
            resource_parts = arn_parts[-1].split("/") if len(arn_parts) == 6 else []
            cluster = resource_parts[1] if len(resource_parts) >= 3 else None
        if not cluster:
            raise RuntimeError("Could not determine the ECS cluster for task protection.")
        self._task = {"cluster": str(cluster), "task_arn": task_arn}
        return self._task

    def set_protected(self, enabled: bool) -> bool:
        identity = self._task_identity()
        if identity is None:
            return False
        if self.ecs is None:
            import boto3

            self.ecs = boto3.client("ecs", region_name=os.getenv("AWS_REGION"))
        request: dict[str, Any] = {
            "cluster": identity["cluster"],
            "tasks": [identity["task_arn"]],
            "protectionEnabled": bool(enabled),
        }
        if enabled:
            ttl = int(os.getenv("REPORT_TASK_PROTECTION_TTL_MINUTES", "120"))
            if ttl < 1 or ttl > 2880:
                raise ValueError("REPORT_TASK_PROTECTION_TTL_MINUTES must be from 1 to 2,880.")
            request["expiresInMinutes"] = ttl
        response = self.ecs.update_task_protection(**request)
        failures = response.get("failures") or []
        if failures:
            reason = ",".join(str(item.get("reason") or "unknown") for item in failures)
            raise RuntimeError(f"ECS task protection update failed: {reason}")
        return True


def _signal_shutdown(signum: int, _frame: Any) -> None:
    logger.info("REPORT_WORKER_SHUTDOWN_SIGNAL signal=%s", signum)
    _shutdown.set()


def _make_sqs_client() -> Any:
    import boto3

    kwargs: dict[str, Any] = {"region_name": os.getenv("AWS_REGION") or "us-east-1"}
    endpoint = os.getenv("AWS_ENDPOINT_URL") or os.getenv("SQS_ENDPOINT_URL")
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return boto3.client("sqs", **kwargs)


def _change_visibility(sqs: Any, queue_url: str, receipt: str, seconds: int) -> None:
    sqs.change_message_visibility(
        QueueUrl=queue_url,
        ReceiptHandle=receipt,
        VisibilityTimeout=max(0, min(43200, int(seconds))),
    )


def _delete_message(sqs: Any, queue_url: str, receipt: str) -> None:
    sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt)


def _state_after_failed_claim(
    sqs: Any,
    queue_url: str,
    receipt: str,
    report_id: str,
    visibility_timeout: int,
) -> None:
    state = STORE.get_worker_state(report_id)
    if not state:
        return
    status = state.get("status")
    if status == "done":
        _delete_message(sqs, queue_url, receipt)
        return
    if status == "processing":
        expiry = int(state.get("lease_expires_at") or time.time() + visibility_timeout)
        delay = max(1, min(visibility_timeout, expiry - int(time.time())))
        _change_visibility(sqs, queue_url, receipt, delay)


def _process_message(
    *,
    sqs: Any,
    queue_url: str,
    message: dict[str, Any],
    protection: TaskScaleInProtection,
    visibility_timeout: int,
    max_receive_count: int,
    protection_renew_seconds: int,
) -> None:
    receipt = str(message.get("ReceiptHandle") or "")
    message_id = str(message.get("MessageId") or "unknown")
    try:
        queue_message = ReportQueueMessage.model_validate_json(message.get("Body") or "")
    except (ValidationError, ValueError, TypeError):
        logger.exception("REPORT_QUEUE_MESSAGE_INVALID message_id=%s", message_id)
        return  # Let SQS retry and move malformed messages to the DLQ.
    if not receipt:
        logger.error("REPORT_QUEUE_RECEIPT_MISSING message_id=%s", message_id)
        return

    report_id = queue_message.report_id
    try:
        receive_count = max(
            1,
            int((message.get("Attributes") or {}).get("ApproximateReceiveCount") or 1),
        )
    except (TypeError, ValueError):
        receive_count = 1
    state = STORE.get_worker_state(report_id)
    if not state:
        logger.error("REPORT_JOB_RECORD_MISSING report_id=%s", report_id)
        return
    if state.get("status") == "done":
        # A duplicate delivery after a successful completion is safe to remove.
        _delete_message(sqs, queue_url, receipt)
        return
    if state.get("status") == "error":
        # Preserve the failed message so SQS's configured redrive policy sends
        # it to the DLQ for inspection instead of silently acknowledging it.
        return
    if state.get("status") == "processing":
        expiry = int(state.get("lease_expires_at") or 0)
        if expiry > int(time.time()):
            _change_visibility(
                sqs,
                queue_url,
                receipt,
                max(1, min(visibility_timeout, expiry - int(time.time()))),
            )
            return

    if _shutdown.is_set():
        _change_visibility(sqs, queue_url, receipt, 0)
        return

    lease_token = uuid.uuid4().hex
    protected = False
    try:
        # Protect before claiming so an autoscaler cannot stop the task in the
        # small interval between the DynamoDB claim and starting the renderer.
        protected = protection.set_protected(True)
        if not STORE.claim(report_id, lease_token=lease_token):
            logger.warning(
                "REPORT_JOB_CLAIM_SKIPPED report_id=%s status=%s",
                report_id,
                STORE.get_worker_state(report_id) or {},
            )
            try:
                _state_after_failed_claim(
                    sqs, queue_url, receipt, report_id, visibility_timeout
                )
            finally:
                if protected:
                    protection.set_protected(False)
            return
        logger.info("REPORT_JOB_CLAIMED report_id=%s receive_count=%s", report_id, receive_count)
    except Exception:
        if protected:
            try:
                protection.set_protected(False)
            except Exception:
                logger.exception("REPORT_TASK_UNPROTECT_FAILED report_id=%s", report_id)
        raise

    try:
        completion = enqueue_claimed_report_job(
            report_id,
            lease_token=lease_token,
            receive_count=receive_count,
            max_receive_count=max_receive_count,
        )
    except Exception:
        try:
            STORE.fail_attempt(
                report_id,
                lease_token=lease_token,
                error="REPORT_WORKER_ENQUEUE_FAILED",
                terminal=receive_count >= max_receive_count,
                max_attempts=max_receive_count,
            )
        except Exception:
            logger.exception("REPORT_WORKER_ENQUEUE_FAILURE_PERSIST_FAILED report_id=%s", report_id)
        if protected:
            try:
                protection.set_protected(False)
            except Exception:
                logger.exception("REPORT_TASK_UNPROTECT_FAILED report_id=%s", report_id)
        raise
    renewal_interval = max(
        5, min(protection_renew_seconds, visibility_timeout // 2 or 5)
    )
    lost_lease = False
    try:
        while not completion.wait(renewal_interval):
            try:
                state = STORE.get_worker_state(report_id)
            except Exception:
                logger.exception("REPORT_WORKER_STATE_READ_FAILED report_id=%s", report_id)
                state = None
            if (
                state is not None
                and (
                    state.get("status") != "processing"
                    or state.get("lease_token") != lease_token
                )
            ):
                lost_lease = True
                logger.warning("REPORT_WORKER_LEASE_NO_LONGER_ACTIVE report_id=%s", report_id)
                break
            try:
                _change_visibility(sqs, queue_url, receipt, visibility_timeout)
            except Exception:
                # DynamoDB lease heartbeats remain authoritative; if SQS
                # visibility cannot be extended, duplicate delivery is fenced
                # by the lease token and the task keeps processing.
                logger.exception("REPORT_SQS_VISIBILITY_RENEW_FAILED report_id=%s", report_id)
            if protected:
                try:
                    protection.set_protected(True)
                except Exception:
                    # Task protection expires automatically. A renewal failure
                    # is observable and does not discard the durable lease.
                    logger.exception("REPORT_TASK_PROTECTION_RENEW_FAILED report_id=%s", report_id)

        # Do not release the receipt while the local renderer is still using
        # the single report thread. A lost lease still waits for that attempt
        # to exit; its writes and status updates are fenced in DynamoDB.
        if lost_lease:
            completion.wait()
        try:
            final_state = STORE.get_worker_state(report_id)
        except Exception:
            logger.exception("REPORT_WORKER_FINAL_STATE_READ_FAILED report_id=%s", report_id)
            final_state = None
        if final_state and final_state.get("status") == "done":
            # The renderer writes the artifact and terminal DynamoDB state
            # before signaling completion; SQS acknowledgement is last.
            _delete_message(sqs, queue_url, receipt)
        elif final_state and final_state.get("status") == "queued":
            # A retryable failure released its lease. Make the message visible
            # for the same running worker or another task after scale-out.
            _change_visibility(sqs, queue_url, receipt, 0)
        else:
            # Error states are left unacknowledged for the configured redrive
            # policy. Processing states are also left for lease-based recovery.
            logger.warning(
                "REPORT_MESSAGE_RETAINED report_id=%s status=%s",
                report_id,
                (final_state or {}).get("status", "missing"),
            )
    finally:
        try:
            final_state = STORE.get_worker_state(report_id)
        except Exception:
            logger.exception("REPORT_WORKER_RELEASE_STATE_READ_FAILED report_id=%s", report_id)
            final_state = None
        # Keep the task protected through active processing. A queued retry or
        # terminal state no longer owns an in-flight render attempt.
        if protected and final_state and final_state.get("status") != "processing":
            try:
                protection.set_protected(False)
            except Exception:
                logger.exception("REPORT_TASK_UNPROTECT_FAILED report_id=%s", report_id)


def run_worker(
    *,
    sqs: Any | None = None,
    protection: TaskScaleInProtection | None = None,
    queue_url: str | None = None,
) -> None:
    """Long-poll and process reports sequentially in this worker task."""
    if not isinstance(STORE, DynamoDBReportJobStore):
        raise RuntimeError("The SQS report worker requires REPORT_JOB_STORE_BACKEND=dynamodb.")
    queue_url = queue_url or os.getenv("REPORT_JOBS_QUEUE_URL")
    if not queue_url:
        raise RuntimeError("REPORT_JOBS_QUEUE_URL must be configured for the SQS worker.")
    visibility_timeout = int(os.getenv("REPORT_QUEUE_VISIBILITY_TIMEOUT_SECONDS", "300"))
    if visibility_timeout < 30 or visibility_timeout > 43200:
        raise ValueError("REPORT_QUEUE_VISIBILITY_TIMEOUT_SECONDS must be from 30 to 43,200.")
    max_receive_count = max(1, int(os.getenv("REPORT_QUEUE_MAX_RECEIVE_COUNT", "5")))
    protection_renew_seconds = int(os.getenv("REPORT_TASK_PROTECTION_RENEW_SECONDS", "60"))
    if protection_renew_seconds < 1 or protection_renew_seconds >= 120:
        raise ValueError("REPORT_TASK_PROTECTION_RENEW_SECONDS must be between 1 and 119.")
    sqs = sqs or _make_sqs_client()
    protection = protection or TaskScaleInProtection()
    ensure_worker_started(allow_durable_backend=True)
    logger.info("REPORT_SQS_WORKER_STARTED queue=%s", queue_url.rsplit("/", 1)[-1])

    while not _shutdown.is_set():
        try:
            result = sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=20,
                VisibilityTimeout=visibility_timeout,
                AttributeNames=["ApproximateReceiveCount"],
            )
            messages = result.get("Messages") or []
            if not messages:
                continue
            logger.info("REPORT_QUEUE_MESSAGE_RECEIVED count=%s", len(messages))
            if _shutdown.is_set():
                for message in messages:
                    receipt = message.get("ReceiptHandle")
                    if receipt:
                        _change_visibility(sqs, queue_url, receipt, 0)
                break
            _process_message(
                sqs=sqs,
                queue_url=queue_url,
                message=messages[0],
                protection=protection,
                visibility_timeout=visibility_timeout,
                max_receive_count=max_receive_count,
                protection_renew_seconds=protection_renew_seconds,
            )
        except Exception:
            logger.exception("REPORT_SQS_WORKER_LOOP_FAILED")
            _shutdown.wait(5)

    logger.info("REPORT_SQS_WORKER_STOPPED")


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    signal.signal(signal.SIGTERM, _signal_shutdown)
    signal.signal(signal.SIGINT, _signal_shutdown)
    run_worker()


if __name__ == "__main__":
    main()
