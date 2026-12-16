# Durable report job contract (Phases 1–4)

This contract defines the queued report path for an independently scaled API
and ECS worker. The SQLite/in-process backend remains the default. Setting
``REPORT_JOB_STORE_BACKEND=dynamodb`` opts the API into durable submissions and
server-to-server API-key authentication; the app owns end-user access.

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

## Application ownership and API access

- When ``AUTH_ENABLED=true``, report submission, status, download, and typed-JSON
  routes require the normal ``Authorization: Bearer <API key>`` header. This is
  the server-to-server credential for the calling application.
- The API does not accept end-user identity headers, access-mode headers, or
  report-specific bearer tokens. It does not issue guest URLs or maintain
  registered-account ownership. The application owns accounts, email delivery,
  report-to-account associations, and its seven-day wrapper-link token.
- A submission returns only ``report_id``, ``status``, ``download_url``, and
  ``error``. The app stores the report ID with the relevant account or guest
  order, then uses its server API key to poll or download the report. The app
  verifies its own wrapper token before proxying a guest request.
- The report ID is not end-user authorization. Keep API access behind the
  application and protect the API key as a server secret. Do not send that key
  to a browser or mobile client.
- My Account report lists come from the application's report-to-account map;
  this API has no account-list endpoint.
- Build request fingerprints from the product, normalized complete request,
  report-generator version, date-sensitive reference date where applicable,
  and optional idempotency key. A key alone is never a lookup key. Durable
  idempotency uses one stable application scope; request-body customer IDs,
  user IDs, and email addresses do not create API authorization scopes.
- Different chart inputs, products, or report versions do not reuse a job.
  Worker duplicate-delivery protection remains keyed by the server-generated
  report ID.

## Durable dispatch and duplicate delivery

Create the job item, idempotency item, and pending outbox item in one DynamoDB transaction.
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
items use a stable application-scoped partition and a fingerprint sort key. The work GSI
uses `GSI1PK=OUTBOX#DUE` with `GSI1SK={zero-padded-epoch-seconds}#{report_id}`
for pending or expired dispatcher leases, and `GSI1PK=JOB#LEASE` with the same
sort-key encoding for worker lease recovery. The current table layout also writes an application-scoped GSI2 key for durable
job metadata. The API does not expose that index as a user account report list;
My Account ownership stays in the application.

The dispatcher expects the job item to keep `state` and `updated_at` as top-level
attributes and a small `metadata` map containing the public-facing `status`.
The outbox item keeps `record_type=outbox`, `report_id`, `correlation_id`,
`state`, `attempt_count`, `next_attempt_at`, `lease_expires_at`, and the due-index
keys at the top level. The dispatcher changes a `dispatch_pending` job to
`queued` only after SQS accepts the message; if a worker wins the race, it
leaves the newer job state intact.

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

Phases 1?4 add schemas, opt-in infrastructure definitions, the DynamoDB/S3
store, durable report submission, app-managed user access, and a separate
SQS/ECS worker with lease fencing and crash recovery. They do not change the
default SQLite/local queue, apply Terraform, or enable production traffic
migration. Phase 5 adds queue-driven 0-to-1 scaling, operational alarms, and a
dashboard. Do not select the DynamoDB backend for live API traffic until the
worker and scaling/monitoring resources are deployed, the app's server-side
API-key integration is configured, and the app wrapper flow is verified.
