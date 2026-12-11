# Durable report job contract (Phases 1–4)

This contract defines the queued report path for an independently scaled API
and ECS worker. The SQLite/in-process backend remains the default. Setting
``REPORT_JOB_STORE_BACKEND=dynamodb`` opts the API into durable submissions and
per-report authorization; enable it only after the separate SQS worker is
available.

## SQS message v1

The standard-queue message body contains only:

```json
{
  "schema_version": 1,
  "report_id": "rpt_0123456789abcdef01",
  "correlation_id": "2eab8df1-0560-4b32-a74f-55ef409466cf"
}
```

The worker loads the complete request from the protected job store after it
claims the job. Birth details, names, chart options, and rendered report data
must not be copied into SQS. The report ID remains randomly generated and is
never derived from a caller-provided idempotency key.

## Job states and transitions

| Internal state | Meaning | Allowed next state |
| --- | --- | --- |
| `dispatch_pending` | Job and outbox record are committed; queue delivery is pending | `queued`, `processing`, `error` |
| `queued` | SQS delivery is recorded; awaiting a worker claim | `processing`, `error` |
| `processing` | A worker owns the current lease | `done`, `error`; `queued` only after stale-lease recovery |
| `done` | Artifact pointers and terminal status are durable | none; immutable |
| `error` | Terminal failure or DLQ handling | `dispatch_pending` only for an explicit retry |

The existing public status response remains `queued`, `processing`, `done`, or
`error`. Internal `dispatch_pending` is presented as `queued` so API clients do
not need a contract change.

## Idempotency and ownership

- Build the request fingerprint from the product, normalized complete request,
  report-generator version, date-sensitive reference date where applicable,
  and optional idempotency key. An idempotency key alone is never a lookup key.
- Support two independent access modes. Registered users are scoped to an
  account ID obtained from a server-verified application identity claim. Guest
  users receive a unique, random capability token by email; the token itself
  authorizes access and does not require a customer account.
- A request-supplied `customer_id`, `user_id`, or email address is not proof of
  identity or authorization. A shared server-to-server API key authenticates
  the calling application, not the end user.
- Registered-user idempotency is scoped by the verified account ID. Guest
  requests must not reuse an existing report or reveal an earlier capability
  link based only on matching chart data or email address. Either keep guest
  submissions independent, or require proof of the existing capability before
  reusing a guest report.
- Different chart inputs, owners, products, or report versions do not reuse one
  another's job. Worker duplicate-delivery protection remains keyed by the
  server-generated report ID, separately from customer access.
- Use a conditional DynamoDB idempotency item in the same transaction as job
  and outbox creation. On an idempotency collision, read and return the existing
  job only after confirming its fingerprint matches the complete request.
- For registered users, enforce the verified account scope on status, PDF, and
  typed-JSON access. For guests, use a separate 256-bit random capability token
  rather than treating the report ID as the secret. Persist only a cryptographic
  hash of the token, support revocation, and do not set an automatic expiry when
  the product requires a permanent link. Anyone holding or receiving that link
  can use it until revoked, so never include the raw token in logs or analytics.
- Apply the same access check to status, PDF, and typed-JSON routes. Keep the
  token out of URL paths and query strings where possible; the app can carry it
  in a URL fragment and exchange it with the API in an authorization header.
- In durable mode, submissions must explicitly set
  ``X-Report-Access-Mode: account`` or ``X-Report-Access-Mode: guest``. Account
  submissions also send ``X-Report-Account-ID``,
  ``X-Report-Account-Timestamp``, and ``X-Report-Account-Signature``. The signed
  subject must come from the app's verified session/JWT. The signature is
  ``HMAC-SHA256(REPORT_IDENTITY_HMAC_SECRET,
  "v1\\n{timestamp}\\n{METHOD}\\n{path}\\n{subject}")``; assertions are accepted
  for five minutes and require the existing server-to-server API key. This
  signing secret must be at least 32 bytes and shared only by trusted backends.
  The API separately derives persistent account scopes with
  ``REPORT_OWNER_SCOPE_SECRET`` (also at least 32 bytes); keep this value stable
  across deployments. Rotating it requires a controlled migration of stored
  owner scopes and idempotency partitions.
- The signed-in-account list route is ``GET /v1/reports``. It requires the same
  verified account assertion and returns only report IDs, product labels,
  status, timestamps, and stable download paths. DynamoDB's owner index
  projects these summary fields only; it does not index chart inputs or prose.
- A guest submission returns ``guest_access_url`` as a relative link like
  ``/v1/reports/{report_id}/open#{token}``. Prefix it with the configured API
  origin before emailing. The report-open page reads the secret from the URL
  fragment, removes it from browser history, then sends it only in the
  ``X-Report-Access-Token`` header. The email/link sender is the application;
  this API repository does not configure an email provider.
- Account routes use the signed assertion plus API key. Guest status, PDF, and
  typed-JSON routes accept only the capability header. PDF bytes are streamed
  from private S3 through the authorized API route, rather than exposing an
  expiring S3 URL as the permanent email link. A registered account can revoke
  all guest links for its report with ``DELETE /v1/reports/{id}/guest-access``;
  a guest can revoke the presented link with the same route and capability
  header.

## Durable dispatch and duplicate delivery

Create the job item, idempotency item, pending outbox item, and—when the
submission is a guest—the hashed capability grant in one DynamoDB transaction.
A dispatcher sends the minimal SQS message and then marks the outbox item sent.
If it crashes after `SendMessage` but before marking the
outbox item, it may send a duplicate. This is expected: the worker conditionally
claims either `dispatch_pending` or `queued` directly in DynamoDB. SQS can
deliver immediately before the dispatcher records `queued`; if the worker wins
that race, the dispatcher's status update must be conditional and leave
`processing`/terminal state untouched. A duplicate that sees an active lease
must neither render nor delete the message; it should extend visibility to the
lease expiry and retry. A duplicate that sees `done` may be deleted. An `error`
message remains unacknowledged for DLQ redrive and inspection.

Use a DynamoDB Stream for prompt dispatch plus a periodic reconciler querying
pending/expired outbox entries. The reconciler is the recovery path if the
stream consumer is unavailable beyond stream retention. Never mark an outbox
entry sent before SQS confirms the message was accepted.

Use one DynamoDB table with composite keys: report items use `PK=REPORT#{id}`,
`SK=META`; outbox items use the same partition and `SK=OUTBOX`; idempotency
items use an owner-scoped partition and a fingerprint sort key. The work GSI
uses `GSI1PK=OUTBOX#DUE` with `GSI1SK={zero-padded-epoch-seconds}#{report_id}`
for pending or expired dispatcher leases, and `GSI1PK=JOB#LEASE` with the same
sort-key encoding for worker lease recovery. The owner GSI uses
`GSI2PK=OWNER#{owner_scope_hash}` and a creation-time `GSI2SK` for the My Account
report list. Project only report ID, product, state and timestamps into that
index; never project the request payload or birth-chart data into any index.

The dispatcher expects the job item to keep `state` and `updated_at` as top-level
attributes and a small `metadata` map containing the public-facing `status`.
The outbox item keeps `record_type=outbox`, `report_id`, `correlation_id`,
`state`, `attempt_count`, `next_attempt_at`, `lease_expires_at`, and the due-index
keys at the top level. The dispatcher changes a `dispatch_pending` job to
`queued` only after SQS accepts the message; if a worker wins the race, it
leaves the newer job state intact.

Guest capability grants use a separate item under the report partition and are
not projected into the work GSI. The item contains only the token hash and grant
creation/revocation timestamps; it does not contain the raw token or recipient
email. The email-delivery component receives the raw token once to construct the
guest link. Link revocation updates the grant item without deleting the report
or its job history.

## Visibility, lease, and retry defaults

- SQS standard queue; long polling up to 20 seconds.
- Initial visibility timeout: 300 seconds, configurable. Renew the DynamoDB
  processing lease every 15 seconds and SQS visibility/ECS task protection
  every 60 seconds while rendering. Each renewal grants another configured
  timeout; never request more than SQS's 12-hour maximum.
- A worker may delete the SQS message only after `done` and the artifact
  pointer are durably saved. Terminal `error` messages remain for SQS redrive
  and inspection. A failed conditional claim must not delete the message.
- Start with `maxReceiveCount=5`, a 4-day source-queue retention, and a 14-day
  DLQ retention so a message dead-lettered near source-queue expiry still has
  time for inspection. A DLQ reconciler must turn a terminally exhausted job into
  `error` rather than leave it falsely marked `processing`.
- Before production cutover, compare the 300/60-second defaults with measured
  task startup and report p95/p99 durations. Keep the values configurable; the
  heartbeat, not a guessed maximum render duration, keeps long jobs invisible.

## Retention and artifact storage

- `dispatch_pending`, `queued`, and `processing` records never receive DynamoDB
  TTL. Reconciliation and lease recovery must be able to find them.
- `expires_at` is optional and applies only to terminal records. Do not set a
  numeric terminal TTL until the product's report-retention policy is approved.
- Retain the job metadata and typed-JSON pointer at least as long as the
  corresponding S3 PDF/JSON objects. S3 artifact expiration must not precede
  job metadata expiration. The stable API download path is separate from any
  presigned-URL lifetime.
- Store request/status metadata in DynamoDB and PDF/large typed-JSON artifacts
  in the existing private S3 bucket. Do not place a PDF or unbounded generated
  report body in a DynamoDB item.
- Encrypt SQS and DynamoDB at rest. Treat the retained request payload as
  sensitive birth-chart data; do not log it or put it in queue messages.

## Phase boundary

Phases 1–4 add schemas, opt-in infrastructure definitions, the DynamoDB/S3
store, durable report submission, account/guest access handling, and a separate
SQS/ECS worker with lease fencing and crash recovery. They do not change the
default SQLite/local queue, apply Terraform, or enable production traffic
migration. Phase 5 adds queue-driven 0-to-1 scaling, operational alarms, and a
dashboard. Do not select the DynamoDB backend in a live API until the worker,
scaling/monitoring resources, and application identity/email integrations are
deployed and canaried together.
