from ..services.job_store import STORE
from ..services.dynamodb_job_store import DynamoDBReportJobStore
from ..services.inproc_queue import Q
from ..services.report_access import new_guest_capability_token


def enqueue_report_job_with_access(
    payload: dict,
    *,
    request_fingerprint: str | None = None,
    owner_scope_hash: str | None = None,
    issue_guest_access: bool = False,
) -> tuple[str, str | None]:
    stored_payload = dict(payload)
    idk = stored_payload.pop("idempotency_key", None)
    if isinstance(STORE, DynamoDBReportJobStore):
        if owner_scope_hash is None:
            raise ValueError("A verified or random owner scope is required for durable report jobs.")
        access_token = new_guest_capability_token() if issue_guest_access else None
        rid = STORE.create(
            payload=stored_payload,
            idempotency_key=idk,
            request_fingerprint=request_fingerprint,
            owner_scope_hash=owner_scope_hash,
            guest_access_token=access_token,
        )
        return rid, access_token
    if request_fingerprint is None:
        rid = STORE.create(payload=stored_payload, idempotency_key=idk)
    else:
        rid = STORE.create(
            payload=stored_payload,
            idempotency_key=idk,
            request_fingerprint=request_fingerprint,
        )
    job = STORE.get(rid)
    if job and job.get("status") == "queued":
        Q.put(rid)
    return rid, None


def enqueue_report_job(payload: dict, *, request_fingerprint: str | None = None) -> str:
    """Compatibility wrapper for existing local queued-report callers."""
    rid, _guest_access_token = enqueue_report_job_with_access(
        payload, request_fingerprint=request_fingerprint
    )
    return rid
