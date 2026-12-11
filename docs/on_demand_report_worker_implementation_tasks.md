# On-Demand Report Worker — Implementation Tasks

Status reviewed 2026-12-11. This is an implementation backlog; no architecture changes are applied by this document.

## Current deployment and code

### Already in place

- [x] Production API runs on ECS Fargate at 256 CPU units / 512 MiB, behind the existing ALB and health check.
- [x] Production S3 bucket and private report-upload/download path are configured; queued product PDFs can use the existing bucket and stable `/v1/reports/{report_id}/download` route.
- [x] Product APIs return a report ID and queue work asynchronously from the request path.
- [x] The default local Docker stack retains the SQLite/in-process workflow; a separate Phase 6 report-validation Compose stack provisions LocalStack S3, SQS, and DynamoDB.

### Still local or process-bound

- [ ] `api/jobs/queue.py` sends jobs to `api/services/inproc_queue.py`; it does not send SQS messages.
- [ ] `api/services/job_store.py` stores job metadata in SQLite. It is not a shared durable production store across independently scaled API and worker tasks.
- [ ] `api/jobs/render_report.py` starts an in-process worker thread in the API process; there is no separate production ECS worker service yet.
- [x] The isolated report-validation Compose stack connects the durable API, dispatcher, and SQS worker to LocalStack; the default developer stack remains unchanged.
- [ ] No production SQS queue, dead-letter queue, DynamoDB jobs table, worker ECS service, or worker autoscaling policy was found in the current AWS deployment.

The API, ALB, S3 bucket, CloudFront, and other existing AWS resources remain deployed. An earlier decommission request was blocked before any AWS resource was changed.

## Phase 1 — Define durable job and queue contracts (P0)

- [x] Define the SQS message schema. Prefer `report_id`, schema version, and trace/correlation ID; keep the full birth/report request in the protected job store rather than duplicating it in queue messages.
- [x] Define DynamoDB job states and legal transitions: `dispatch_pending`, `queued`, `processing`, `done`, and `error` (or a smaller equivalent state machine).
- [x] Define an idempotency model that prevents duplicate work for retries while preventing one customer's report/job key from exposing or reusing another customer's chart.
- [x] Define job/output retention and TTL separately from S3 PDF retention and presigned-URL TTL.
- [x] Choose a durable outbox/reconciliation pattern for the DynamoDB-write/SQS-send boundary. A job must not remain indefinitely queued if the process stops between those operations.
- [x] Define configurable visibility/heartbeat defaults and DLQ policy; validate timing against measured report p95/p99 before production cutover.

See [report_job_contract.md](report_job_contract.md) and the additive schema in `api/schemas/report_jobs.py`. No AWS resources or production queue wiring are changed in Phase 1.

**Acceptance:** every accepted report has a durable job record and a recoverable dispatch path; duplicate requests and deliveries cannot create cross-customer data reuse.

## Phase 2 — Add AWS resources and least-privilege access (P0)

- [x] Define opt-in Terraform resources for a production SQS standard queue and DLQ, with redrive policy, encryption, long polling, and retention. Queue alarms remain in Phase 5.
- [x] Define an on-demand DynamoDB jobs/outbox table with encryption, point-in-time recovery, TTL, and a projected work index for outbox dispatch and lease recovery.
- [x] Implement the selected outbox dispatcher/reconciler and its retry/failed-dispatch handling. DynamoDB Streams dispatch pending records promptly; a one-minute reconciler retries due records with bounded exponential backoff. SQS sends use a lease and conditional state changes, so duplicate sends are safe for the idempotent worker to claim.
- [x] Define separate least-privilege IAM permissions for API job access, dispatcher outbox/SQS access, and worker queue/job/S3/task-protection access.
- [x] Keep existing API task sizing, ALB, DNS, and S3 bucket policy intact; the only API-side Terraform addition is a separately gated, table-scoped IAM policy.

The Phase 2 resources are guarded by `enable_on_demand_report_worker=false` by default and have not been applied to AWS. To package the dispatcher before planning with the flag enabled, run `python infra/terraform/package_report_dispatcher.py`; Terraform reads the generated archive at `infra/terraform/.terraform/report_dispatcher.zip`.

**Acceptance:** infrastructure plan contains only the required queue, table, dispatcher, worker, autoscaling, IAM, and observability changes; no public access is added to S3 or DynamoDB.

## Phase 3 — Refactor API job submission and polling (P0)

- [x] Introduce a shared job-store interface while retaining SQLite/in-process behavior as the default.
- [x] Implement an opt-in DynamoDB job-store adapter with conditional create/state changes, owner-scoped idempotency, processing lease/heartbeat, stale-lease recovery, S3 output pointers, and guest capability-token grants. It is selected only by `REPORT_JOB_STORE_BACKEND=dynamodb`.
- [x] Add separate access checks for signed registered-account ownership and guest capability links. Request-body `customer_id` and report IDs alone do not authorize access. The API requires explicit account/guest mode in DynamoDB deployments.
- [ ] In the separate app, connect verified account sessions to the documented HMAC assertion and deliver the API's returned guest `guest_access_url` through the app's email provider. The API validates account assertions and returns guest links; it does not send email. Verify each app access flow before enabling it for customers.
- [x] Change product and legacy report submission to durably create the job/outbox entry and return the existing report ID/status fields plus a guest link for guest submissions.
- [x] Preserve report status, PDF, and typed JSON routes with DynamoDB reads and per-report authorization; private S3 PDFs stream through the API after authorization.
- [x] Add a verified-account report-list endpoint for My Account; it exposes only report summaries through an owner-scoped DynamoDB index.
- [x] Move report generation out of API startup when `REPORT_JOB_STORE_BACKEND=dynamodb`; SQLite/in-process rendering remains the default.
- [x] Keep `/__health` independent of SQS depth, DDB scans, LLM work, and report rendering.
- [x] Finish stale-processing recovery in Phase 4: the scheduled reconciler atomically returns an expired job and its sent outbox to dispatch, or marks it terminal after the configured attempt limit.
- [x] Give each guest submission a unique owner scope, so matching chart data or email cannot return another guest's report or capability link.

**Acceptance:** durable mode accepts and records a report promptly, and dispatch failure remains visible and retryable rather than silently stuck. Do not enable customer submissions until Phase 4's SQS worker is deployed; enable registered-account and guest-email flows only after their corresponding app integrations are verified.

## Phase 4 — Implement the separate SQS-backed ECS worker (P0)

- [x] Run the existing report renderer from a separate ECS task/service definition with no ALB registration.
- [x] Define the initial 1 vCPU / 2 GiB Fargate size, desired count zero, and autoscaling bounds of zero to one. Phase 5 supplies the queue scaling policies.
- [x] Add long polling for versioned messages that contain only report IDs and correlation IDs; atomically claim each job in DynamoDB before rendering.
- [x] Keep the consumer alive after each report: acknowledge a durably completed message, then long-poll for the next job in the same running task.
- [x] Extend SQS visibility and the DynamoDB lease while a report is active.
- [x] Enable ECS task scale-in protection during rendering; release it after completion or a retryable attempt has been safely released.
- [x] Upload each PDF and typed output under an attempt-scoped key derived from its report ID and lease token. Persist the current attempt's storage pointer and terminal status before deleting the SQS message; stale workers cannot overwrite the active pointer.
- [x] Release retryable failures for SQS redelivery; persist terminal errors after the configured attempt limit and leave the message for the SQS redrive policy.
- [x] Add scheduled expired-lease reconciliation. It re-dispatches recoverable expired jobs and marks repeatedly crashed jobs as terminal instead of leaving them in `processing`.
- [x] Handle SIGTERM by stopping new receives and allowing the active report to finish within the ECS stop timeout; an interrupted task leaves work recoverable through lease expiry and the outbox reconciler.

**Phase 4 code status:** worker, fencing, redelivery, and recovery paths are implemented and focused tests pass. Phase 5 adds automatic queue-driven start/scale-to-zero. Terraform remains opt-in and has not been applied.

**Acceptance after Phase 5:** one running task can process successive reports, remains protected for active work, and scales from 1 to 0 only after the queue drains and the configured cooldown expires. Duplicate delivery produces one final report and no cross-job data mix-up.

DLQ operations: inspect the report ID and correlation ID in the SQS DLQ alongside the job's terminal status and worker logs. Fix the root cause before retrying. A terminal job is not claimable by SQS redrive alone; use the authorized product submission with the same complete request and idempotency key to reopen an account-scoped error job, or submit a new guest job. That path resets the job and outbox together. Do not manually delete a DLQ message before preserving its report ID and failure context.

**Billing note:** Fargate compute and any task public IPv4 address are billed for the task's total running time, including startup and scale-in delay. Reports handled during the same task run share that runtime; the task is not billed as a separate launch for every report.

## Phase 5 — Autoscaling, health, and operations (P1)

- [x] Configure ECS service step scaling from visible plus in-flight SQS backlog. Any message requests one worker; five consecutive empty one-minute periods permit scale-in. Task protection remains enabled during active work.
- [x] Set initial scale-out/scale-in cooldowns to 60/300 seconds and document the cold-start path.
- [ ] Tune cooldowns after collecting canary startup and report p95/p99; those measurements do not exist before deployment.
- [x] Add CloudWatch metrics/alarms for queue age/depth, not-visible messages, DLQ depth, worker running count/backlog without capacity, DynamoDB throttling/system errors, outbox dispatch failures, S3 upload errors, job duration, and terminal failures.
- [x] Create an operations dashboard and runbook for queue backlog, stuck jobs, visibility expiry, DLQ replay, and graceful worker drain.
- [x] Keep API and worker health checks independent: the API remains behind its existing ALB health check; the worker has no ALB registration and its process health check succeeds while long-polling idle.
- [x] Create a dedicated SNS topic for CloudWatch alarm actions.
- [ ] Subscribe the production on-call address or incident system before rollout; no recipient was provided/configured.

**Phase 5 code status:** Terraform adds queue-driven 0–1 step scaling, operational alarms/dashboard, and SNS action routing. Enabling the worker also enables Container Insights for ECS task-count metrics. Configuration is opt-in and has not been applied to AWS. Initial cooldown and alert thresholds are guardrails; tune them after canary measurements. See [the operations runbook](on_demand_report_worker_operations.md).

## Phase 6 — Local and regression validation (P0 before production cutover)

- [x] Add an isolated Compose topology that connects the local API, SQS worker, outbox dispatcher, and idempotent LocalStack S3/SQS/DynamoDB resources. It uses test credentials and a separate host port; the default SQLite stack is unchanged.
- [x] Add regression coverage for duplicate delivery, owner-scoped idempotency, dispatch failure, stale lease recovery, visibility extension, scale-in protection renew/release, DLQ redrive, and S3-failure retry/redelivery.
- [x] Add a LocalStack integration test for DynamoDB transaction/outbox, SQS delivery and duplicate acknowledgement, worker lease handling, and S3 artifact persistence.
- [ ] Verify actual ECS scale-to-zero and task scale-in protection in the Phase 7 AWS canary. Local tests cover the worker's task-protection calls, not ECS service autoscaling itself.
- [x] Run the opt-in PDF matrix for career, yearly, monthly, and natal reports across Western and Vedic charts where supported; verify the stable report ID/status/download contract.
- [x] Run concurrent report submissions and verify each report's chart, guest capability, and PDF remain isolated.
- [ ] Run the cost-gated LLM load test to check API health and submission latency while a long report is rendering.

**Phase 6 validation status (2026-12-11):** the targeted regression suite passed (36 tests). The LocalStack suite passed (4 tests), including the concurrent eight-report PDF matrix across career, yearly, monthly, and natal products for Western and Vedic charts; each report completed and downloaded. The optional LLM health-under-load test was skipped because it makes a billable model request. ECS scale-to-zero and task scale-in protection still require the Phase 7 AWS canary. See [the local operations instructions](on_demand_report_worker_operations.md#phase-6-local-validation).

**Acceptance:** executed tests demonstrate durable recovery across API/worker restarts and no regression in existing report rendering or download behavior.

## Phase 7 — Migration, rollout, and rollback (P0 before production cutover)

**Preflight status (2026-12-11):** Phase 7 preparation has started, but no AWS changes have been applied. Terraform contains the worker resources behind `enable_on_demand_report_worker`, which defaults to `false`. This worktree now includes an environment-controlled submission pause, but it has not been deployed to the production API. Account-session signing and guest-link email delivery belong to the separate app: this API validates signed account assertions and returns `guest_access_url`, but does not send email. Verify those app flows before enabling them for customers. The production SNS alarm topic has no on-call subscription configured. AWS CLI read-only calls from this workstation currently fail certificate verification. The bundled Terraform v1.9.8 passes `fmt -check`, but `validate` cannot load the AWS provider schema because the provider plugin does not respond; the production inventory and plan are therefore unverified. Do not bypass TLS verification. A production pause deployment and a rollback rehearsal after durable jobs are accepted remain cutover blockers.

- [ ] Check whether production report submissions have ever created SQLite job records or active in-process work. Inspect the production task's actual storage; do not treat local Docker/LocalStack data as production state. If production has records, export a backup and inventory queued/processing/completed jobs before changing task definitions. If empty, record the verified empty baseline; no SQLite data migration is needed.
- [ ] If any production work is in flight, drain or explicitly migrate it and preserve status/download lookup for completed S3 reports still within retention. If none exists, record that no drain/migration is required.
- [x] Add an operator-controlled pause for all queued report submission routes. `REPORT_SUBMISSIONS_PAUSED=true` returns 503 with `Retry-After`; it defaults off, invalid values fail closed, and health, status/download, and calculation endpoints remain available. Focused route tests pass locally.
- [ ] Deploy and verify the pause in AWS: use a new API task-definition revision, wait until every API task is on it, verify report POSTs return 503 and `/__health` remains 200, then confirm submissions resume when the flag is disabled.
- [x] Document rollback behavior for both sides of the first accepted DynamoDB job: before durable submissions, the previous SQLite release can be restored; afterward, retain a DynamoDB-compatible API and worker until durable jobs and report access are safe. Do not switch the store to SQLite while DynamoDB jobs remain active or need polling/download.
- [ ] Rehearse both rollback branches in staging, including rollback to the saved DynamoDB-compatible task-definition revision after a durable job is accepted.
- [ ] Restore trusted AWS CLI certificate validation, resolve the AWS provider schema-loading failure, and run Terraform validation. Then verify the AWS identity, region, existing-resource inventory, and a reviewed Terraform plan before any apply.
- [ ] Verify the separate app's account HMAC assertion and guest-link email delivery; subscribe and confirm the production on-call destination for the SNS alarm topic. Email delivery is app-owned, not an API worker responsibility.
- [ ] Deploy AWS resources first, then an API version that can use the new store/queue, then the worker service at zero desired tasks.
- [ ] Send a canary report through the new path for each product family; verify DDB status, SQS lifecycle, S3 object, polling, redirect/download, and CloudWatch traces.
- [ ] Cut production submissions to SQS only after canaries pass; monitor queue age, API health, task protection, failures, and DLQ.
- [ ] Document the final rollback commands and SQS/outbox drain or retry procedure against the deployed resource names; prove retries do not create duplicate PDFs.
- [ ] Remove the in-process queue/SQLite production path only after the new path has completed a monitored soak period and rollback data is secured.

## Deferred cost/performance tuning

- [ ] Keep worker maximum at one initially; raise it only after measuring memory, CPU, p95/p99 duration, LLM limits, queue age, and cost.
- [ ] Review DynamoDB/SQS/CloudWatch costs after a representative production period; zero worker tasks removes idle Fargate worker compute, not the fixed API cost or all AWS service charges.
