from ..services.dynamodb_job_store import DynamoDBReportJobStore
from ..services.inproc_queue import Q
from ..services.job_store import STORE


def enqueue_report_job(
    payload: dict, *, request_fingerprint: str | None = None
) -> str:
    """Persist a report job and notify the local worker when one is enabled."""
    stored_payload = dict(payload)
    idempotency_key = stored_payload.pop("idempotency_key", None)
    kwargs = {}
    if request_fingerprint is not None:
        kwargs["request_fingerprint"] = request_fingerprint

    report_id = STORE.create(
        payload=stored_payload,
        idempotency_key=idempotency_key,
        **kwargs,
    )
    if not isinstance(STORE, DynamoDBReportJobStore):
        job = STORE.get(report_id)
        if job and job.get("status") == "queued":
            Q.put(report_id)

    return report_id
