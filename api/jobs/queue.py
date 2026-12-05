from ..services.job_store import STORE
from ..services.inproc_queue import Q


def enqueue_report_job(payload: dict, *, request_fingerprint: str | None = None) -> str:
    stored_payload = dict(payload)
    idk = stored_payload.pop("idempotency_key", None)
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
    return rid
