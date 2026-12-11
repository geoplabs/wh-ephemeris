# Forecast Report Storage & Download URLs

The forecast PDF generator writes output either to local storage (for development)
or to S3 (for shared environments). Download links are resolved through
`api/services/forecast_reports.py` using the following priority:

1. **`REPORTS_BASE_URL`** – when this environment variable is set, it is used verbatim
   for every generated report. Point this to whichever host is configured to expose
the PDF objects (for example, `https://cdn.whathoroscope.com` when a CDN fronts the
   bucket, or `https://api.whathoroscope.com` when the API service proxies the
   downloads).
2. **Presigned URLs** – if S3 is enabled and no base URL is configured, the service
   attempts to mint a presigned link to the uploaded object.
3. **Environment fallback** – when neither of the above paths succeeds, the code
   falls back to `https://api.whathoroscope.com/dev-assets/…` for production-like
   environments and `/dev-assets/…` during local development so that links always
   target the existing static file handler.

Because the first step is entirely configuration-driven, choose the domain that is
reachable in your deployment. Production can continue using
`https://api.whathoroscope.com` by default, while staging or future CDN rollouts can
switch to `https://cdn.whathoroscope.com` simply by updating `REPORTS_BASE_URL`.

## Career forecast PDF jobs

`POST /v1/products/career-forecast/report` uses the same storage helpers after
the PDF finishes rendering. The worker writes a customer-scoped local copy,
uploads the PDF to the configured bucket, and stores the resolved URL on the
report job. Poll `GET /v1/reports/{report_id}`; once status is `done`, its
`download_url` is the report URL.

Pass a stable opaque `customer_id` in the request to group reports by customer.
The existing `user_id`, `profile_id`, `account_id`, or `profile_key` fields in
`chart_input.options` also provide the owner segment. S3 keys follow
`<REPORTS_S3_PREFIX>/<customer-segment>/<report_id>.pdf`, with `reports` as the
default prefix. Without a customer identifier, the unique report ID still makes
the object key unique, but it is not grouped beneath a customer prefix.

S3 reports remain private by default. When `REPORTS_BASE_URL` is unset, the
status endpoint returns a presigned S3 URL; it expires after
`REPORTS_PRESIGNED_TTL` seconds (86,400 seconds by default). Configure
`S3_BUCKET`, `REPORTS_USE_S3=true`, and the runtime's S3 write/read permission.
Local development continues to serve files from `/dev-assets/` when S3 is off.

## Report job status persistence

Report status and download lookup are stored in SQLite so requests handled by
different API worker processes see the same report ID. The default database is
`$HOME/data/report-state/report_jobs.sqlite3`; set `REPORT_JOB_STORE_PATH` to
override it. Keep this file on persistent local storage visible to every API
process on the same host that serves report status/download requests. The local
Docker Compose setup points API and worker containers at the shared `./data`
mount, and the Lightsail Compose setup uses a persistent Docker volume.
Deployments using multiple hosts need a networked job-store implementation;
SQLite must not be used as a shared database across hosts.

Queued jobs are reloaded after process startup, and only one worker can claim a
queued job. Once a job completes or fails, its stored input payload is cleared;
the report status and PDF location remain available. Existing local PDFs from
before this change can be re-indexed by ID when their files remain on disk.
