# On-demand report worker operations

**Status reviewed 2026-12-13:** this runbook describes the previous queue-worker rollout design. The WhatHoroscope AWS production resources have been decommissioned, and the target design is under simplification review. Do not use the deployment or rollback procedures below for a live AWS rollout until the new design is approved and this runbook is revised. No Lightsail resources are planned.

## Phase 6 local validation

Use the isolated report-validation Compose file; it does not alter or reuse the
default SQLite-backed local API stack. Its API is bound to `127.0.0.1:8082`,
LocalStack is bound to `127.0.0.1:4567`, and every AWS SDK client is configured
with LocalStack endpoints and test credentials.

Start LocalStack, the durable API, dispatcher, and idle SQS worker:

```powershell
docker compose -f docker-compose.report-validation.yml up --build -d
```

Run the fast LocalStack integration suite and deterministic worker regressions:

```powershell
docker compose -f docker-compose.report-validation.yml --profile integration run --rm report-validation-tests
python -m pytest -q tests/test_report_worker_leases.py tests/test_report_outbox_dispatcher.py tests/test_dynamodb_job_store.py tests/test_report_jobs_contract.py
```

To render the eight-report career/yearly/monthly/natal matrix for Western and
Vedic charts, pass the full-render opt-in:

```powershell
docker compose -f docker-compose.report-validation.yml --profile integration run --rm -e REPORT_LOCALSTACK_FULL_RENDER=1 report-validation-tests
```

That matrix uses `llm=false`; it exercises actual PDF generation and S3-backed
downloads without model charges. The separate health-under-load test makes an
LLM request and may incur API charges. Enable it only when desired and after
`OPENAI_API_KEY` is available through Compose interpolation:

```powershell
docker compose -f docker-compose.report-validation.yml --profile integration run --rm -e REPORT_LOCALSTACK_LLM_LOAD_TEST=1 report-validation-tests
```

The local suite verifies task-protection calls and renewal while work is active.
It cannot emulate ECS service autoscaling or prove that AWS will keep an actual
task alive during scale-in; verify that in the Phase 7 AWS canary. The local
LocalStack suite also must be run after Docker Desktop is available; successful
Python unit tests alone do not complete Phase 6.

Stop only the isolated validation stack when finished:

```powershell
docker compose -f docker-compose.report-validation.yml down
```

The LocalStack volume is retained by default so local report state survives a
normal stop. Use `down -v` only when intentionally deleting that local test
data.

## Previous deployment status (historical)

The Phase 6 Docker/LocalStack integration and eight-report PDF matrix passed on
2026-12-11. The opt-in Terraform implementation has not been applied to AWS.
The app owns account sessions, report ownership, email delivery, and its seven-day
wrapper token. It calls this API with the server-side API key; the API returns
report status and never creates user-facing guest URLs or tokens.
Also subscribe the production on-call address to the alarm topic and complete
the Phase 7 inventory, backup, and canary steps.

## Previous Phase 7 migration and rollback gates (superseded)

The former production release had not been verified to contain a
report-submission pause. This worktree adds `REPORT_SUBMISSIONS_PAUSED=true` to
the API; it blocks queued report-creation routes with HTTP 503 and a
`Retry-After` header while leaving health and status/download routes available.
It defaults to `false`. Changing it in ECS requires a new task-definition
revision and service deployment; wait until every API task runs that revision
and verify the behavior through the load balancer. A task replacement can
interrupt SQLite/in-process jobs, so inventory and drain any such work first.
An unrecognized setting fails closed and pauses report creation.
The old production release does not have this gate. During its first rollout,
if report requests could reach old tasks, block them at the app or ingress until
all tasks run the pause-aware revision; a rolling deployment alone does not
pause requests served by old tasks.

A rollback from DynamoDB-backed jobs to the SQLite-only release was not
validated in AWS. This gate applies only if the previous design is reused.
Email delivery and guest wrapper links are handled by the separate app. Before
serving a report, the app verifies its own wrapper token and then proxies API
status/download requests with the server-side API key.
AWS resources were decommissioned on 2026-12-13. The AWS CLI certificate issue
was resolved for the cleanup. The old Terraform configuration and rollout plan
must be reconciled with the simplified architecture before any resources are
created again.

Use this rollout order after the gates are complete:

1. Verify the AWS account and `us-east-1` resource inventory. Check whether
   production report submissions have created job metadata or active in-process
   work, and inspect the actual storage attached to the running API task. Do not
   count local Docker or LocalStack data as production data. If production state
   exists, back it up and record queued, processing, completed, and failed jobs;
   if none exists, record the verified empty baseline. Confirm any completed
   reports' S3 objects and current status/download paths remain available. If
   old in-process work exists, stop new submissions through the app or ingress
   and let those jobs finish before replacing their API tasks; the old release
   cannot pause itself.
2. Deploy the opt-in queue, DynamoDB table, dispatcher, worker service,
   autoscaling, and monitoring. Review the plan before applying. Keep worker
   desired count at zero and do not route submissions to durable mode yet.
3. After any old in-process work has finished, deploy the pause-aware API with
   `REPORT_SUBMISSIONS_PAUSED=true` and the SQLite backend still selected. If
   requests can reach old tasks during rollout, block report submissions at the
   app or ingress until every API task runs the new revision. Verify report POSTs
   return 503 with `Retry-After` and `/__health` returns 200 through the ALB.
4. With submissions still paused, deploy the API with the DynamoDB backend and
   verify health, worker configuration, alarms, permissions, and report
   status/download compatibility. Keep the worker at zero until a job is
   submitted.
5. Disable the pause and submit one authorized test canary for each product
   family. Verify DDB state transitions, SQS acknowledgement, S3 artifact,
   app wrapper authorization, API-key access, PDF download, and logs before enabling the production
   app flow. This task-definition change also requires a rollout; wait for all
   API tasks to be stable before sending canaries.
6. Keep the DynamoDB-compatible API and worker available during the soak period.
   Watch the dashboard and alarms; retain the old database export and S3
   artifacts until the rollback window closes.

Rollback depends on whether the first durable submission was accepted. Save the
task-definition revision for the pause-enabled, DynamoDB-compatible API before
opening submissions:

- **Before any durable submission:** keep submissions paused while restoring
  the SQLite backend/release. If the rollback target lacks the pause middleware,
  block report requests at the app or ingress during the task rollout. Verify
  API health and old report access; confirm no durable job was accepted before
  resuming submissions.
- **After durable submissions:** do not switch the API to SQLite-only mode. Keep
  `REPORT_JOB_STORE_BACKEND=dynamodb` and restore the saved DynamoDB-compatible
  API task-definition revision. Keep the worker, dispatcher, SQS, DynamoDB, and
  S3 resources available so accepted jobs can finish and status/download access
  remains usable. If submissions should stay paused, retain
  `REPORT_SUBMISSIONS_PAUSED=true` during rollback. Drain or safely retry durable
  jobs before considering a release that no longer supports DynamoDB. Replaying
  SQS messages alone does not reopen a terminal DynamoDB job; use the authorized
  retry/submission path documented below.

The exact AWS commands and resource names must be recorded from the reviewed
production Terraform outputs during rollout. This runbook intentionally does
not provide unverified commands for a deployment that has not yet been applied.

## Scaling behavior

- The ECS worker service has a desired count of zero and an autoscaling range of
  zero to one task. The task processes reports sequentially.
- Scale-out is triggered when the sum of visible and in-flight source-queue
  messages is at least one. A single report is enough to start the worker.
- Scale-in is triggered only after that sum remains zero for five consecutive
  one-minute periods. The initial policy cooldowns are 60 seconds for scale-out
  and 300 seconds for scale-in.
- The worker protects its ECS task while it owns a report lease. Queue backlog
  metrics and task protection are separate safeguards: the queue keeps desired
  capacity up while a message exists, and protection prevents termination if
  approximate metrics temporarily lag.
- SQS metrics are approximate and may take a minute to reflect queue changes.
  Cold-start time includes metric detection, Application Auto Scaling, Fargate
  placement, image startup, and application initialization. The deployment has
  no measured cold-start or report-duration baseline yet. Use canary data to
  tune cooldowns and alert thresholds before promising a latency target.

## Health checks

- **API:** remains on its existing ECS service, ALB target group, and `/__health`
  check. The report worker does not change that task definition or endpoint.
- **Worker:** has no ALB registration or inbound security-group rule. ECS checks
  that the worker's PID 1 process is alive; long-polling with an empty queue is
  healthy. Report rendering and queue depth are monitored separately, so a
  slow report does not make the API health check fail.
- An active report also renews its DynamoDB lease and SQS visibility timeout.
  The task is unprotected after the durable job state is no longer `processing`.

## Dashboard and notifications

Open the dashboard name from Terraform output `report_worker_dashboard_name`.
It includes source-queue visible/in-flight depth and age, DLQ depth, worker
running/desired count and utilization, report duration/failures, DynamoDB
throttles/errors, S3 upload failures, and API target health.

CloudWatch alarms publish to the SNS topic from output
`report_worker_alarm_topic_arn`. Subscribe the production on-call address or
incident system to that topic and confirm the subscription. The topic has no
recipient until an operator subscribes one.

Initial alarm thresholds are operating defaults, not measured SLAs:

| Alarm | Initial condition | First checks |
| --- | --- | --- |
| Queue visible depth | At least 5 messages for 3 minutes | Check worker count, report duration, and whether the single-worker cap is sufficient. |
| Queue in-flight depth | At least 2 messages for 2 minutes | Check duplicate dispatch, visibility renewal, lease state, and DLQ/redelivery behavior. |
| Oldest message age | At least 15 minutes for 2 minutes | Check queue depth, cold starts, active report duration, and stalled jobs. |
| Backlog without capacity | Visible/in-flight messages exist while no task runs for 3 minutes | Check ECS service events, task placement, image pull, subnet/public-IP egress, and worker logs. |
| DLQ depth | At least 1 visible message | Preserve report ID/correlation ID, inspect job status and logs, fix the cause before retry. |
| DynamoDB read/write throttles | At least 1 event in a minute | Check table request load and CloudWatch table metrics. |
| DynamoDB system errors | At least 1 event in a minute | Check AWS Health, table availability, and API/worker logs. |
| Outbox dispatch failures | At least 1 stream record failure | Check dispatcher logs and whether the one-minute outbox reconciler is retrying the record. |
| S3 upload failures | At least 1 explicit upload failure | Check bucket name, worker role permissions, bucket policy, and S3 service errors. |
| Terminal report failures | At least 1 terminal renderer failure or exhausted crash recovery | Inspect the report record, correlation ID, worker/dispatcher logs, and DLQ. |
| Long report attempt | Maximum attempt duration at least 30 minutes | Check the last timing/log stage, LLM/provider latency, memory, and worker health. |

## Triage procedures

### Queue is growing or the worker did not start

1. Check the source queue's visible and in-flight metrics and the backlog-without-
   capacity alarm.
2. Check the ECS worker service's desired, pending, and running task counts and
   recent service events. Confirm the autoscaling target is still 0–1.
3. Inspect worker logs for `REPORT_SQS_WORKER_STARTED`, task-protection errors,
   DynamoDB errors, or `REPORT_JOB_LEASE_LOST`.
4. If the outbox is pending but no SQS message arrives, inspect dispatcher logs
   for `REPORT_OUTBOX_STREAM_RECORD_FAILED` or `REPORT_OUTBOX_RECONCILED`; the
   one-minute reconciliation path should retry due outbox records.
5. If visible backlog persists while the worker count is zero, check the SQS
   scaling alarms/policies and the `backlog-without-capacity` alarm before
   manually changing desired count.

### A job appears stuck in `processing`

1. Read its lease expiry and current lease token through the authorized report
   status path or DynamoDB tooling. Do not edit the lease while a worker may
   still be rendering.
2. Check whether the source message is in flight and whether the task protection
   and heartbeat logs are refreshing.
3. The scheduled reconciler runs each minute. Once the lease expires, it
   atomically requeues the job and outbox, or marks it terminal after the
   configured attempt limit. It emits a terminal-failure metric when exhausted.
4. Confirm the replacement message is delivered and that stale attempt writes
   cannot replace the current S3 pointer; each attempt has a separate artifact
   key.

### A report reaches the DLQ

1. Preserve the SQS message, report ID, correlation ID, receive count, DDB state,
   and relevant logs before any redrive or deletion.
2. Fix the underlying calculation, rendering, credentials, or storage failure.
3. Do not redrive the DLQ message as the retry mechanism. A terminal DynamoDB
   job is intentionally not claimable by ordinary delivery. Retry through the
   authorized product submission path with the same complete request and
   same complete request and idempotency key, or submit a new report job. That resets the job and
   outbox together.

### Gracefully drain the worker

1. Set `REPORT_SUBMISSIONS_PAUSED=true` in a new API task-definition revision.
   Wait until the ECS service is stable and all API tasks use that revision.
   Verify a report POST returns 503 with `Retry-After` and `/__health` remains
   200. This is safe as an in-service drain control only after the pause-aware
   revision is already deployed; protect old in-process jobs before replacing
   any task that lacks the gate. Do not stop the dispatcher yet: let it flush
   already accepted outbox records so they can be processed.
2. Let current reports finish. Wait for source-queue visible and in-flight
   counts to reach zero, verify no due outbox records remain, and confirm no
   jobs remain `queued` or `processing`.
3. Stop or disable the dispatcher only after confirming it has no pending work
   and the submission pause is still active.
4. Confirm the task has released scale-in protection. The service should scale
   to zero; if it does not, inspect the scale-in alarm and autoscaling activity
   history before taking manual action.
5. Resume the dispatcher and submissions only after verifying queue and job
   state.

## Cost and measurement notes

When enabled, the feature also enables Container Insights to publish ECS task
counts, creates CloudWatch alarms/dashboard and an SNS topic, and emits custom
report metrics through Embedded Metric Format logs. Those services can incur
charges while the worker is at zero tasks. The worker's Fargate compute and
public IPv4 charges stop when it has scaled to zero; the API and AWS storage,
queue, table, logging, metrics, and notification resources remain.
