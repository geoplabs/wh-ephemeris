"""Helpers for trusted report ownership scopes and guest access capabilities."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any


class InvalidReportIdentity(ValueError):
    """A supplied account assertion is incomplete, stale, or invalid."""


@dataclass(frozen=True)
class ReportSubmissionIdentity:
    owner_scope_hash: str
    is_guest: bool


def report_identity_from_request(request: Any) -> str | None:
    """Return a verified registered account scope, or None for a guest request.

    The trusted app backend signs these headers after verifying its session:
    ``X-Report-Account-ID``, ``X-Report-Account-Timestamp``, and
    ``X-Report-Account-Signature``. A shared API key alone never supplies a
    customer identity.
    """
    header_names = (
        "X-Report-Account-ID",
        "X-Report-Account-Timestamp",
        "X-Report-Account-Signature",
    )
    values = [request.headers.get(name) for name in header_names]
    if not any(values):
        return None
    if not all(values):
        raise InvalidReportIdentity("Incomplete registered-account assertion.")
    if not getattr(request.state, "api_key", None):
        raise InvalidReportIdentity("A trusted application API key is required.")
    secret = os.getenv("REPORT_IDENTITY_HMAC_SECRET", "")
    owner_secret = os.getenv("REPORT_OWNER_SCOPE_SECRET", "")
    return verify_account_assertion(
        values[0],
        values[1],
        values[2],
        hmac_secret=secret,
        owner_scope_secret=owner_secret,
        method=request.method,
        path=request.url.path,
    )


def report_submission_identity(request: Any) -> ReportSubmissionIdentity:
    """Resolve report ownership without trusting request-body identity fields."""
    registered_scope = report_identity_from_request(request)
    if registered_scope:
        mode = request.headers.get("X-Report-Access-Mode", "").strip().casefold()
        if report_access_is_enforced() and mode != "account":
            raise InvalidReportIdentity("Specify account mode with a signed account assertion.")
        if mode and mode != "account":
            raise InvalidReportIdentity("Account identity cannot be used in guest mode.")
        return ReportSubmissionIdentity(registered_scope, is_guest=False)
    mode = request.headers.get("X-Report-Access-Mode", "").strip().casefold()
    if mode not in {"", "guest"}:
        raise InvalidReportIdentity("A registered account requires a signed account assertion.")
    if report_access_is_enforced() and mode != "guest":
        raise InvalidReportIdentity(
            "Specify guest access explicitly or provide a verified account assertion."
        )
    return ReportSubmissionIdentity(new_guest_owner_scope_hash(), is_guest=True)


def report_access_is_enforced() -> bool:
    # Durable cross-task jobs always require owner or capability authorization.
    # Do not let an accidental false-valued env var turn report IDs into bearer
    # access when the DynamoDB backend is active.
    return (os.getenv("REPORT_JOB_STORE_BACKEND") or "sqlite").strip().casefold() == "dynamodb"


def authorize_report_job(request: Any, report_id: str, job: dict, store: Any) -> bool:
    """Allow a verified account owner or a valid guest capability token."""
    if not report_access_is_enforced():
        return True
    owner_scope_hash = report_identity_from_request(request)
    stored_scope = job.get("owner_scope_hash")
    if owner_scope_hash and stored_scope and hmac.compare_digest(owner_scope_hash, stored_scope):
        return True
    token = request.headers.get("X-Report-Access-Token")
    validate = getattr(store, "validate_guest_access", None)
    return bool(token and callable(validate) and validate(report_id, token))


def registered_owner_scope_hash(account_subject: str, hmac_secret: str | bytes) -> str:
    """HMAC a server-verified account subject into a non-PII DynamoDB scope.

    ``account_subject`` must come from the application's verified session/JWT,
    never from the report request body. The HMAC key must be shared only by
    trusted server components and should be at least 32 bytes.
    """
    subject = str(account_subject or "").strip()
    secret = hmac_secret.encode("utf-8") if isinstance(hmac_secret, str) else hmac_secret
    if not subject or len(subject) > 512:
        raise ValueError("A verified account subject is required.")
    if not isinstance(secret, bytes) or len(secret) < 32:
        raise ValueError("The report owner-scope HMAC secret must be at least 32 bytes.")
    return hmac.new(secret, f"account:{subject}".encode("utf-8"), hashlib.sha256).hexdigest()


def verify_account_assertion(
    account_subject: str,
    timestamp: str,
    signature: str,
    *,
    hmac_secret: str | bytes,
    owner_scope_secret: str | bytes | None = None,
    method: str,
    path: str,
    now: int | None = None,
    max_age_seconds: int = 300,
) -> str:
    """Verify a signed identity claim from the trusted application backend.

    The account subject must already have been verified by the app's session
    or identity provider. Signing binds it to one HTTP method/path and a short
    issuance window; it does not make a request-body user ID trustworthy.
    """
    subject = str(account_subject or "").strip()
    try:
        issued_at = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise InvalidReportIdentity("Malformed report identity timestamp.") from exc
    secret = hmac_secret.encode("utf-8") if isinstance(hmac_secret, str) else hmac_secret
    if not subject or len(subject) > 512 or not isinstance(secret, bytes) or len(secret) < 32:
        raise InvalidReportIdentity("Report identity verification is not configured.")
    current = int(time.time()) if now is None else int(now)
    if abs(current - issued_at) > max(1, max_age_seconds):
        raise InvalidReportIdentity("Report identity assertion has expired.")
    message = f"v1\n{issued_at}\n{method.upper()}\n{path}\n{subject}".encode("utf-8")
    expected = hmac.new(secret, message, hashlib.sha256).hexdigest()
    if (
        not isinstance(signature, str)
        or len(signature) != 64
        or not hmac.compare_digest(expected, signature.lower())
    ):
        raise InvalidReportIdentity("Invalid report identity signature.")
    stable_scope_secret = owner_scope_secret if owner_scope_secret is not None else secret
    try:
        return registered_owner_scope_hash(subject, stable_scope_secret)
    except ValueError as exc:
        raise InvalidReportIdentity("Report owner-scope verification is not configured.") from exc


def new_guest_owner_scope_hash() -> str:
    """Return an unrepeatable scope so guest requests cannot cross-deduplicate."""
    return secrets.token_hex(32)


def new_guest_capability_token() -> str:
    """Return a URL-safe 256-bit bearer secret for a guest report link."""
    return secrets.token_urlsafe(32)


def guest_capability_token_hash(token: str) -> str:
    """Hash a guest bearer secret for lookup/storage; never persist the raw token."""
    if not isinstance(token, str) or not 40 <= len(token) <= 128:
        raise ValueError("Guest capability token is missing or malformed.")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def guest_access_path(report_id: str, token: str) -> str:
    """Create a same-origin report-open link with its secret in the fragment."""
    if not isinstance(report_id, str) or not re.fullmatch(r"rpt_[a-f0-9]{18}", report_id):
        raise ValueError("Invalid report ID for guest access link.")
    if not isinstance(token, str) or not 40 <= len(token) <= 128:
        raise ValueError("Guest capability token is missing or malformed.")
    # secrets.token_urlsafe uses URL-safe base64 characters; no escaping or
    # query string is needed. The fragment is read by the report-open shell.
    return f"/v1/reports/{report_id}/open#{token}"
