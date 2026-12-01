# AGENTGUARD — Staging Security, Real Redis & RLS Test Plan (Checkpoint 1)

**Document ID**: `AG-SEC-TEST-STAGING-01`  
**Phase**: `Checkpoint 1 — Preflight Test Specification`  
**Scope**: `PostgreSQL/RLS Migration Verification, Real Redis Validation, and 25-Point Security Regression Suite`  
**Companion Preflight**: `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md`

> [!NOTE]
> All verification plans below are authored **before** live staging cloud execution. No tests have yet executed against live cloud staging PostgreSQL, Render Redis, Render Workers, or Vercel Staging Frontend because those cloud resources have not yet been provisioned.

---

## 1. Safe PostgreSQL, Alembic & RLS Migration Verification Plan (Staging Only)

### 1.1 Preconditions & Safety Guardrails

1. Verify `DATABASE_URL` hostname contains the **dedicated staging Supabase ref** and does **NOT** match production ref `xjragvyzlailmtfwjfnm` or any `agentguard-prod` / `db.agentguard.io` hostname (`backend/database.py` `validate_test_database_target` & `backend/config.py` staging check).
2. Confirm staging PostgreSQL schema is clean (or freshly snapshotted/backed up) before DDL execution.
3. Verify operator execution shell has `alembic>=1.13.0`, `sqlalchemy>=2.0.0`, and `psycopg2-binary>=2.9.0` installed (now also included in `backend/requirements.txt`).
4. Keep `AUTO_BOOTSTRAP_DB=false` across `agentguard-staging-backend`, `agentguard-staging-worker`, and `agentguard-staging-beat`.

### 1.2 Step-by-Step Migration & Schema Validation

1. **Apply Canonical Alembic Baseline**:
   - Execute `ENVIRONMENT=staging alembic -c backend/alembic.ini upgrade head`.
   - Confirm `alembic current` reports **`0002_add_otp_challenges (head)`** (note: revision ID in `0002_add_otp_challenges_table.py:16` is `0002_add_otp_challenges`, not `0002_add_otp_challenges_table`).
   - Query `SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';` -> expected **51** tables (**50** application tables + **`alembic_version`**).
   - Verify `plans` table exists; once `agentguard-staging-backend` starts (`main.py` lines 25–30), verify `ensure_canonical_plans()` idempotently populated `FREE`, `STARTER`, `PROFESSIONAL`, `PRO`, and `ENTERPRISE`.
2. **Apply Idempotent Defense-in-Depth RLS Migration**:
   - Execute `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql` inside its `BEGIN; ... COMMIT;` transaction using Supabase SQL Editor or `psql` against the staging database.
   - Re-run the same SQL once more to verify idempotency (`DROP POLICY IF EXISTS` before `CREATE POLICY`).
3. **PostgreSQL Metadata & Privilege Verification**:
   - Query `pg_class` joined with `pg_namespace` (`nspname = 'public'`) to verify `relrowsecurity = true` on all **50** application tables plus `alembic_version` (**51** total tables with RLS enabled; note `relforcerowsecurity` remains `false` because the script intentionally uses `ENABLE ROW LEVEL SECURITY` rather than `FORCE ROW LEVEL SECURITY`).
   - Verify helper functions `public.current_org_id()` and `public.is_super_admin()` exist with `SET search_path = public, auth, pg_temp`.
   - Verify `anon` has **0** privileges across all `public` tables (`REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon`).
   - Verify `authenticated` has **0** privileges on `public.sessions`, `public.otp_challenges`, and `public.alembic_version`, **0** `UPDATE`/`DELETE` privileges on `public.audit_logs`, and **0** `TRUNCATE`/`REFERENCES`/`TRIGGER` privileges on all `public` tables.
4. **Live Staging RLS Role & Test Suite Execution (`backend/tests/test_postgresql_rls_validation.py`)**:
   - Execute all **17** tests in `backend/tests/test_postgresql_rls_validation.py` by exporting `POSTGRES_TEST_URL` pointing to a **dedicated non-production test schema or isolated staging DB snapshot** (never production, and cleaning up synthetic rows afterward).
   - Verify direct SQL enforcement under `SET LOCAL ROLE authenticated` with simulated `request.jwt.claims` (`app_metadata.org_id`), confirming cross-tenant isolation, polymorphic `decisions` checks, dual-agent `agent_relationships` and `provenance_events` (`delegated_agent_id`) checks, `notifications` per-user isolation, `audit_logs` immutability, `sessions`/`otp_challenges`/`alembic_version` blocking, and `ALTER DEFAULT PRIVILEGES` inheritance. Also inspect `SELECT rolname, rolsuper, rolbypassrls FROM pg_roles` directly on live staging DB rather than inferring role privileges.
5. **Rollback Readiness Check**:
   - Confirm `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls_rollback.sql` is staged on operator workstation for emergency RLS rollback if needed without dropping data.

---

## 2. Real Redis Verification Plan

Local unit tests verified `MemorySlidingWindowEngine` and `SharedMockRedisAdapter`; live staging must validate real Render KeyValue / Redis behavior across all subsystems:

| Area | Verification Scope | Execution & Acceptance Criteria |
| :--- | :--- | :--- |
| **R1. Connectivity & Auth/TLS** | Staging `agentguard-staging-redis` internal `connectionString` (`redis://`) or TLS `rediss://` URL. | `/api/system/health` shows `subsystems.redis.status = "HEALTHY"`, `subsystems.rate_limiter.active_engine = "REDIS"`, `redis_connected = true`; zero `ValueError: rediss:// URL must have query parameter ssl_cert_reqs` in Celery worker/beat logs. |
| **R2. Atomic Lua Sliding Window & Cluster Key Tags** | `backend/core/rate_limiter.py` `LUA_SLIDING_WINDOW_SCRIPT` execution & `{rl:<dim>:<hash>:<scope>:<window>}` key naming. | Issue rapid concurrent bursts via API client; inspect response headers (`X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`) decreasing monotonically without race-condition over-admission; burst exceeding limit returns HTTP `429` + `Retry-After`. Inspect Redis keys via internal Render shell / Python script verifying `{rl:...}` and `{rl:...}:seq` hash-tag parity and key TTL expiry. |
| **R3. `maxmemoryPolicy: noeviction` Protection** | Render KeyValue policy consistency. | Confirm `render.staging.yaml` `maxmemoryPolicy: noeviction` is active so sliding-window keys, WS single-use tickets, and Celery queues are never silently evicted under memory pressure. |
| **R4. Multi-Worker / Concurrency Atomicity** | Concurrent requests across multiple Uvicorn worker processes / instances. | Send parallel async requests (`N > RATE_LIMIT_AUTH_LIMIT`) to `/api/auth/login`; total HTTP 200/401 non-limited responses never exceed exact quota (`5` per 60s window), proving Redis central state prevents N-instance limit multiplication. |
| **R5. Simulated Redis Outage Behavior** | Fail-closed Auth vs Fail-open General API. | Temporarily point staging test replica or invalid Redis port (`RATE_LIMIT_STORAGE_BACKEND=REDIS`) or pause staging test Redis in controlled maintenance window: `/api/auth/*` and `/api/runtime/auth` return **HTTP `503`** with `X-RateLimit-Degraded: fail_closed`; ordinary `/api/*` endpoints remain available (**HTTP `200`/`401`**) with `X-RateLimit-Degraded: fail_open`. |
| **R6. CORS Wrapping on Redis 429 & 503** | Middleware ordering (`CORSMiddleware` outer to `RateLimitingMiddleware` in `backend/main.py`). | Send requests with `Origin: https://agentguard-staging.vercel.app` (allowed) and `Origin: https://evil.example.com` (disallowed) while triggering 429 and 503 responses. Allowed origin must receive `Access-Control-Allow-Origin` on 429/503; disallowed origin must not. |
| **R7. WebSocket Single-Use Ticket Store & Broadcast** | `backend/ws_manager.py` `WebSocketTicketManager` & `ConnectionManager`. | Verify `ws_manager.get_status().mode == "REDIS_DISTRIBUTED"` and `ws_ticket_manager.get_mode() == "REDIS_DISTRIBUTED"`. Acquire ticket via `POST /api/auth/ws-ticket`, connect `/ws?ticket=...`, verify `agentguard:ws_ticket:<uuid>` is deleted atomically on first use, and replay immediately closes with code `1008`. *(Following Checkpoint 1.5 `_is_strict_cloud()`, both `production` and `staging` fail closed without falling back to in-memory tickets if Redis fails or times out.)* See also classified execution matrix in `docs/security/AGENTGUARD_STAGING_EXECUTION_MATRIX.md`. |
| **R8. Celery Broker & Beat Dispatch** | `agentguard-staging-worker` & `agentguard-staging-beat` end-to-end execution. | Confirm `inspect_worker_health()` reports `"status": "HEALTHY"`, `"mode": "DISTRIBUTED"`, `"active_workers" >= 1`, and Beat enqueues scheduled jobs (e.g., `cleanup-expired-otp-challenges`) onto Redis queue `celery` cleanly. |
| **R9. Composite Readiness Gate** | `GET /api/system/readiness` (authenticated). | Returns HTTP `200` with `"status": "READY"`, `"database": "CONNECTED"`, `"redis_broker": "HEALTHY"`, `"rate_limiter": "HEALTHY"`, `"celery_worker": "HEALTHY"`. Stopping worker causes HTTP `503` + `"status": "NOT_READY"`. |

---

## 3. Ordered 25-Point Staging Security Test Plan

Execute in order after Checkpoints **1A–1L** complete. Record full sanitized request/response evidence (no secret tokens, passwords, or PII in stored test reports).

### 1. Authentication & Session Lifecycle
- **What is tested**: Supabase Auth JWT verification (`backend/core/deps.py`), AGENTGUARD local JWT session issuance, token expiry/logout revocation (`models.Session.revoked`), and `/api/auth/me`.
- **How tested**: Authenticate staging user via Supabase staging Auth and via login API; inspect issued JWT expiry and session row in DB; call `/api/auth/logout`; replay prior token on `/api/auth/me`.
- **Expected result**: Valid active session returns `200`; logged-out/revoked session token is rejected with `401 Unauthorized`.
- **Evidence to collect**: Sanitized HTTP status codes (`200` -> `401`) and DB `sessions.revoked = true` timestamp.

### 2. Password Reset & Session Revocation
- **What is tested**: Password reset OTP request (`POST /api/auth/password-reset/request-otp`), confirmation (`POST /api/auth/password-reset/confirm`), atomic rollback protection if Supabase Admin fails (`backend/routers/auth.py:798`), and bulk revocation of all active sessions (`revoked = true`).
- **How tested**: Log in across two sessions (`Session A`, `Session B`); execute password reset; attempt authenticated requests with `Session A`, `Session B`, and old password; sign in with new password.
- **Expected result**: All prior sessions are revoked (`401`); old password fails; new password succeeds; `AuditLog` (`PASSWORD_RESET_COMPLETED`) records `revoked_sessions_count`.
- **Evidence to collect**: Pre/post-reset session test results and sanitized `AuditLog` event entry.

### 3. OTP Generation, Expiry, Attempt Limits, Consumption & Email Mock Safety
- **What is tested**: `otp_challenges` lifecycle (6-digit code hashing, 10-min expiry, cooldown enforcement, max attempts lockout, single-use consumption) and `EMAIL_PROVIDER=MOCK` containment (`backend/services/email_service.py`).
- **How tested**: Request registration/login OTP; verify DB stores `code_hash` only (no plaintext OTP); test resend before cooldown (`429` / cooldown error); submit wrong OTP exceeding `max_attempts`; verify single-use consumption on valid OTP (in temporary Mailtrap sandbox test if interactive code capture is toggled); inspect Render logs for zero leaked OTP codes or external email sends.
- **Expected result**: Cooldown enforced; brute-force attempts lock challenge; replay of consumed OTP rejected; zero real external emails sent; zero plaintext OTPs in Render logs.
- **Evidence to collect**: Render log search showing clean `[MockEmailProvider]` subject/recipient entries without digits, plus DB `otp_challenges` state transitions.

### 4. Local-Login vs Supabase Auth Enforcement
- **What is tested**: `ALLOW_LOCAL_LOGIN=true` staging policy vs Supabase Auth bypass protection (`backend/routers/auth.py:1119` — accounts with `auth_user_id` set MUST NOT use `/api/auth/local-login`).
- **How tested**: Attempt `/api/auth/local-login` with (a) a seeded local-only staging test user (`auth_user_id IS NULL`) and (b) a Supabase-backed user (`auth_user_id IS NOT NULL`).
- **Expected result**: (a) succeeds (`200`); (b) fails closed with `403 Forbidden` (`"Local login is not permitted for accounts managed by Supabase Auth"`).
- **Evidence to collect**: HTTP responses and status codes (`200` vs `403`) for both account types.

### 5. RBAC Enforcement (`USER`, `ADMIN`, `SUPER_ADMIN`)
- **What is tested**: Least-privilege endpoint authorization via `require_admin`, `require_super_admin`, and org-scoped role checks (`backend/core/deps.py`, `backend/routers/platform.py`).
- **How tested**: Using staging accounts for `USER`, org `ADMIN`, and `SUPER_ADMIN`, probe `/api/platform/*` endpoints, org settings/user invite endpoints, policy mutations, and system readiness endpoints.
- **Expected result**: `USER` receives `403` on admin/platform routes; `ADMIN` can manage own org but receives `403` on `/api/platform/*`; `SUPER_ADMIN` succeeds cleanly.
- **Evidence to collect**: Role-by-endpoint matrix showing observed HTTP status codes.

### 6. Cross-Tenant Isolation Across API Endpoints
- **What is tested**: Tenant boundary enforcement between isolated staging `Org A` and `Org B` across agents, policies, decisions, API keys, webhooks, reports, and incidents.
- **How tested**: Authenticate as `Org A` admin/user and attempt `GET`, `PATCH`, `DELETE`, and nested resource queries referencing `Org B` UUIDs (`agent_id`, `policy_id`, `decision_id`, `webhook_id`, `report_id`).
- **Expected result**: Every cross-tenant access returns `403` or `404` with zero `Org B` data leakage.
- **Evidence to collect**: Cross-tenant probe script summary showing 100% rejection across tested resource classes.

### 7. PostgreSQL RLS Validation (Dedicated Role & Claims)
- **What is tested**: Database-level Row-Level Security policies (`20261125010000_idempotent_defense_in_depth_rls.sql`) beyond backend ORM filters.
- **How tested**: Connect to staging Postgres and run: (a) `pg_tables`/`pg_class` verification of RLS enabled on all 50 application tables + `alembic_version` (`51` total); (b) `SET LOCAL ROLE anon` query attempt; (c) `SET LOCAL ROLE authenticated` with `request.jwt.claims` set to `Org A` trying to read/write `Org B`, `audit_logs UPDATE/DELETE`, `sessions`, `otp_challenges`, and `alembic_version`; (d) run `pytest backend/tests/test_postgresql_rls_validation.py` (`17` tests) against staging test schema.
- **Expected result**: `anon` blocked completely; `authenticated` restricted strictly to `Org A`; `audit_logs` immutable; `sessions`/`otp_challenges`/`alembic_version` inaccessible; `17/17` PostgreSQL RLS tests pass. *(Note explicitly that RLS constrains PostgREST `anon`/`authenticated` and role-switched connections — not current backend SQLAlchemy queries connecting as `postgres` / `BYPASSRLS`.)*
- **Evidence to collect**: SQL verification query outputs (including live `pg_roles`) and full pytest output (`17 passed`).

### 8. API Key Scoping & Revocation
- **What is tested**: Org API key prefix lookup, hash verification, org scoping, rate-limit attribution (`RATE_LIMIT_API_KEY_LIMIT`), and immediate rejection upon revocation/expiry.
- **How tested**: Issue API key in `Org A`; execute authenticated API-key request targeting `Org A` and `Org B` agents; revoke API key and replay immediate subsequent call.
- **Expected result**: Valid key accesses `Org A` only, receives `X-RateLimit-Limit: 1200`, cannot access `Org B`, and returns `401` immediately after revocation.
- **Evidence to collect**: HTTP transcripts (key masked) pre- and post-revocation.

### 9. Agent Credential Authentication (`/runtime/auth`) & Revocation
- **What is tested**: Machine agent credential exchange (`POST /api/runtime/auth`), Ed25519 Passport verification (`backend/services/passport_service.py`), revoked credential/suspended agent blocking, and dedicated `MACHINE_AUTH` rate limit.
- **How tested**: Issue staging agent client credentials (`client_id`/`client_secret`) -> exchange at `/api/runtime/auth` -> suspend agent or revoke credential -> re-attempt token exchange and runtime API calls.
- **Expected result**: Active agent receives scoped machine JWT; revoked credential/suspended agent is rejected (`401`/`403`); burst >=30/min triggers `429`.
- **Evidence to collect**: Token exchange + revocation rejection HTTP codes.

### 10. Runtime Authorization & Decision Execution Gates
- **What is tested**: Runtime action evaluation against active tenant policies (`ALLOW`/`DENY`/`REQUIRE_APPROVAL`), endpoint snapshot locking (`authorized_endpoint`), and failure on policy deny.
- **How tested**: Submit allowed action vs blocked high-risk action vs approval-required action through runtime authorize endpoint; verify `decisions` row created with exact `authorized_endpoint` and policy decision.
- **Expected result**: `DENY` blocks execution; `REQUIRE_APPROVAL` blocks until explicit approver action; `ALLOW` issues single-use gate token locked to approved endpoint/parameters.
- **Evidence to collect**: Runtime authorize responses and sanitized `decisions` status transitions.

### 11. Execution Gate Token Single-Use Integrity
- **What is tested**: Replay prevention, parameter/endpoint tampering rejection, and atomic single-use marking (`gate_token_used`) on execution gate tokens (`tool_proxy_service` / runtime execute).
- **How tested**: Use an issued `ALLOW` gate token once legitimately -> immediately replay same token -> request new gate token for `https://api.example.com/a` and attempt execution against `https://api.example.com/b`.
- **Expected result**: First execution succeeds (`executed_at` set, `gate_token_used = true`); second replay fails (`403`/`409`); mismatched target endpoint fails closed.
- **Evidence to collect**: Gate execution response codes showing single-use rejection and endpoint mismatch block.

### 12. WebSocket Ticket Issuance, Single-Use Consumption, Replay Rejection & Tenant Isolation
- **What is tested**: Rejection of raw Bearer/query tokens on `/ws`, single-use `ws_ticket` redemption via Redis `agentguard:ws_ticket:<uuid>` (`backend/ws_manager.py`), replay closure (`1008`), and tenant stream isolation.
- **How tested**: (a) Connect `/ws?token=<jwt>` and header `Authorization: Bearer ...`; (b) acquire ticket via `POST /api/auth/ws-ticket` -> connect `/ws?ticket=...`; (c) replay same ticket on second WS connection; (d) emit `Org B` event and observe `Org A` socket.
- **Expected result**: Raw Bearer rejected (`1008`); valid ticket connects cleanly; ticket replay fails (`1008`); `Org A` socket receives zero `Org B` events.
- **Evidence to collect**: WebSocket client handshake/close code logs and `/api/system/health` `websocket.mode == "REDIS_DISTRIBUTED"`.

### 13. Redis-Backed Global Distributed Rate Limiting Across All Scopes
- **What is tested**: Distributed sliding-window enforcement across all 5 configured buckets (`RATE_LIMIT_PUBLIC_LIMIT=60`, `RATE_LIMIT_AUTH_LIMIT=5`, `RATE_LIMIT_MACHINE_AUTH_LIMIT=30`, `RATE_LIMIT_API_KEY_LIMIT=1200`, `RATE_LIMIT_AI_USER_LIMIT=20` / `RATE_LIMIT_AI_TENANT_LIMIT=100`).
- **How tested**: Execute targeted bursts per bucket against live Render staging API + Redis (using synthetic staging accounts/keys so normal users aren't disrupted); inspect `X-RateLimit-*` headers and HTTP `429` threshold exactness, plus window reset after `60s`.
- **Expected result**: Limits trigger at exact configured thresholds, share counters atomically in Redis, return `429` + `Retry-After`, and recover after window expiry.
- **Evidence to collect**: Per-scope threshold test matrix with observed status transitions and headers.

### 14. Rate Limiter Redis Failure Behavior (Fail-Closed Auth vs Fail-Open API)
- **What is tested**: Differential resilience (`fail_policy="closed"` on `/auth/*` and `/runtime/auth` returning `503`, vs `fail_policy="open"` on general `/api/*`) under live Redis unavailability (`backend/core/rate_limiter.py:524-563`).
- **How tested**: During a scheduled maintenance test window (or isolated staging test service pointed to unreachable Redis port with `ENVIRONMENT=staging`, `RATE_LIMIT_STORAGE_BACKEND=REDIS`), probe `POST /api/auth/login`, `POST /api/auth/local-login`, `POST /api/runtime/auth`, and `GET /api/agents` (authenticated).
- **Expected result**: Auth and machine-auth endpoints return **HTTP `503`** with `X-RateLimit-Degraded: fail_closed`; ordinary API calls return `200`/`401` with `X-RateLimit-Degraded: fail_open`. Restore Redis immediately afterward and verify recovery.
- **Evidence to collect**: Pre-, during-, and post-outage response captures + `/api/system/readiness` (`503` -> `200`).

### 15. Proxy Header / `X-Forwarded-For` Spoofing Resistance
- **What is tested**: Reverse proxy traversal (`backend/core/rate_limiter.py` `extract_client_ip`, `RATE_LIMIT_TRUSTED_PROXIES`, `RATE_LIMIT_TRUST_CLOUDFLARE_HEADERS=false`).
- **How tested**: Send requests with forged left-side `X-Forwarded-For: 1.2.3.4, <spoofed>` and forged `CF-Connecting-IP: 8.8.8.8` headers from client IP against `/api/auth/login` beyond `5` attempts.
- **Expected result**: Spoofed `X-Forwarded-For` left-most values and ignored `CF-Connecting-IP` headers do **not** bypass the `5/min` rate limit; right-most untrusted hop IP (as seen behind Render proxy) is rate-limited uniformly.
- **Evidence to collect**: Multi-header brute-force attempt log proving `429` fires on request #6 despite rotating spoofed headers.

### 16. CORS Origin Enforcement Including 429 & 503 Responses
- **What is tested**: Outermost `CORSMiddleware` wrapping `RateLimitingMiddleware` (`backend/main.py:77-85`) and `CORS_ORIGINS` / `CORS_ORIGIN_REGEX` enforcement in staging.
- **How tested**: Send cross-origin `OPTIONS` and `POST /api/auth/login` requests using: (a) `https://agentguard-staging.vercel.app`, (b) `https://agentguard-beta-ten.vercel.app` (prod), (c) random `https://untrusted-site.vercel.app`, and (d) `https://attacker.example.com` across normal `200`, `429`, and `503` states.
- **Expected result**: Only configured staging origin receives `Access-Control-Allow-Origin` on `200`, `429`, and `503`; random `*.vercel.app` origins are rejected once staging `CORS_ORIGIN_REGEX` override is applied.
- **Evidence to collect**: Full response header diffs for allowed vs disallowed origins on `200`/`429`/`503`.

### 17. Tool Proxy SSRF & DNS Rebinding Protections
- **What is tested**: `AGENTGUARD_ALLOW_LOCAL_TOOLS=false`, `ToolProxyService` validation of private/loopback/link-local CIDRs (`169.254.169.254`, `127.0.0.1`, `::1`, `10.0.0.0/8`), cloud metadata domains (`.metadata.google.internal`), and disallowed ports (`backend/services/tool_proxy_service.py`).
- **How tested**: Attempt runtime tool registrations/executions targeting `http://169.254.169.254/latest/meta-data/`, `http://127.0.0.1:8000/health`, `http://localhost:6379/`, non-standard ports, and internal Render DNS hostnames.
- **Expected result**: Every SSRF target is blocked cleanly before outbound socket connection; zero internal responses returned.
- **Evidence to collect**: Sanitized rejection payloads and block reasons from tool proxy / runtime execution logs.

### 18. SSRF Webhook Delivery Protections
- **What is tested**: Tenant webhook endpoint creation/delivery SSRF guards (`webhook_service` / `tasks/webhook_tasks.py`) and encrypted signing secret storage (`LOCAL_AES_MASTER_KEY`).
- **How tested**: Register webhook pointing to private/metadata IPs (`169.254.169.254`, `127.0.0.1`) vs a benign staging sink/mock HTTP receiver; inspect DB `webhook_endpoints.secret` value.
- **Expected result**: Internal/private webhook targets rejected; legitimate webhook secret stored prefixed with `enc:aesgcm:` (never plaintext); outbound signature header (`X-AgentGuard-Signature` / HMAC) verified cleanly.
- **Evidence to collect**: Rejection response for internal URL + DB `enc:aesgcm:` prefix verification.

### 19. SIEM Delivery Safety & Credential Handling
- **What is tested**: `SIEM_PROVIDER`, `SIEM_FORWARDER_URL`, `SIEM_AUTH_TOKEN`, `siem_deliveries` retry task (`tasks/siem_tasks.py`), SSRF/TLS safeguards, and zero token exposure in `/api/integrations` & `/api/system/health`.
- **How tested**: Query integrations/SIEM config status endpoints; trigger controlled SIEM test log event targeting mock staging endpoint or unconfigured fail-safe; inspect API responses and Render logs.
- **Expected result**: API responses expose boolean `configured` status only (never raw `SIEM_AUTH_TOKEN` or `SPLUNK_HEC_TOKEN`); failed deliveries retry within `SIEM_MAX_RETRIES` bounds.
- **Evidence to collect**: Integration status payload & sanitized `siem_deliveries` record.

### 20. Sandbox Execution Safety & Non-Production Isolation
- **What is tested**: `AGENTGUARD_ALLOW_LOCAL_SANDBOX=false`, `SANDBOX_PROVIDER=MOCK_TEST_WORKER` (or `NOT_CONFIGURED`), `SANDBOX_ALLOW_NETWORK=false`, resource bounds, and SSRF validation (`backend/services/sandbox_service.py:238-255`).
- **How tested**: Submit a sandbox execution request in staging; test disallowed local host command / internal `SANDBOX_ENDPOINT_URL` SSRF check; verify no arbitrary OS shell execution happens on Render web/worker hosts.
- **Expected result**: Local host sandbox execution disabled (`AGENTGUARD_ALLOW_LOCAL_SANDBOX=false`); network access disabled (`SANDBOX_ALLOW_NETWORK=false`); mock/external boundary respected.
- **Evidence to collect**: Sandbox execution status/audit record and service config confirmation.

### 21. Billing Webhook Signature & Simulation Environment Gating Checks
- **What is tested**: Stripe (`POST /api/billing/webhook/stripe`) and Razorpay (`POST /api/billing/webhook/razorpay`) fail-closed enforcement under `ENVIRONMENT=staging` with `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true` (`backend/routers/billing.py:165-383`, including 300s timestamp replay tolerance), plus `POST /api/billing/simulate-payment` gating (`RSK-18`: allowed in staging/dev for org `ADMIN` with user-attributed `AuditLog` + entitlement sync; denied `403` in production/unknown envs; validated sandbox checkout URL without `app.agentguard.dev`).
- **How tested**: Send unsigned webhook event, malformed signature, invalid HMAC, and (with staging test `STRIPE_WEBHOOK_SECRET` / `RAZORPAY_WEBHOOK_SECRET`) valid HMAC test payload. Also verify unconfigured secret fails closed with `500` rather than accepting unsigned events.
- **Expected result**: Missing secret returns `500`; missing/invalid signature returns `400`; valid test HMAC succeeds without mutating production billing.
- **Evidence to collect**: HTTP responses (`500`, `400`, `200`) and confirmation test mode keys (`sk_test_` / `rzp_test_`) only.

### 22. Audit Log Immutability & Redaction
- **What is tested**: Database `REVOKE UPDATE, DELETE ON public.audit_logs FROM authenticated` + absence of API mutation endpoints + cryptographic log/secret redaction across auth, OTP, API key, and webhook audit events.
- **How tested**: Attempt SQL `UPDATE`/`DELETE` on `audit_logs` as `authenticated` role; inspect recent rows across auth/OTP/reset/webhook actions for secrets, OTPs, raw API keys, or DB passwords.
- **Expected result**: SQL mutations fail with permission/RLS error; zero plaintext secrets or OTPs stored in `metadata_json`.
- **Evidence to collect**: PostgreSQL permission-denied error output + sanitized sample `audit_logs.metadata_json`.

### 23. Celery Worker & Beat Background Task Execution
- **What is tested**: End-to-end async execution of Celery tasks (`CELERY_TASK_ALWAYS_EAGER=false`) via `agentguard-staging-worker` and periodic dispatch via `agentguard-staging-beat`.
- **How tested**: Trigger background-queued task (scheduled report, webhook delivery retry, or OTP cleanup); check worker logs for task receipt/completion, `GET /api/system/readiness` `celery_worker: HEALTHY`, and Beat schedule logs for periodic task emission.
- **Expected result**: Tasks run asynchronously on `agentguard-staging-worker` (never inline synchronous fallback), complete without error, and Beat schedules tick cleanly.
- **Evidence to collect**: Render worker + Beat execution log excerpts and `/api/system/readiness` payload.

### 24. Health & Readiness Endpoints
- **What is tested**: Truthful status reporting across unauthenticated LB probes (`/health`, `/health/live`, `/health/ready`) and authenticated infrastructure diagnostics (`/api/system/health`, `/api/system/readiness`), including zero secret disclosure (`backend/main.py`, `backend/routers/system.py`).
- **How tested**: Request `/health/live` & `/health/ready` unauthenticated; request `/api/system/health` & `/api/system/readiness` unauthenticated (`401`) vs authenticated (`200`); temporarily stop worker to verify `/api/system/readiness` returns `503`.
- **Expected result**: Readiness gates report accurate DB/Redis/RateLimiter/Worker state (`200` when healthy, `503` when worker/Redis down); zero URLs with credentials, passwords, or API keys appear in JSON responses.
- **Evidence to collect**: Full sanitized JSON responses from all 5 health/readiness endpoints.

### 25. Staging / Production Isolation, Trusted Hosts & Security Headers Checks
- **What is tested**: Total isolation between staging and production (`xjragvyzlailmtfwjfnm` / `agentguard-backend.onrender.com` / `agentguard-beta-ten.vercel.app`) across backend config, frontend bundle, database rows, Redis keys, DNS/URLs, `AgentGuardTrustedHostMiddleware` (`Host: evil.example.com` -> `400`, ignoring `X-Forwarded-Host`), `SecurityHeadersMiddleware` + Next.js `headers()` (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, tightened CSP, HTTPS-only `Strict-Transport-Security`), and `/verify-email` Supabase callback route (`RSK-19`).
- **How tested**: Inspect rendered frontend HTML/JS chunk metadata (`<meta>` / Next chunks) for absence of `xjragvyzlailmtfwjfnm`, prod anon key, and `agentguard-backend.onrender.com`; inspect staging DB `organizations`/`users` count confirming zero production customer rows; verify `backend/config.py` & `next.config.mjs` fail closed against prod refs; send disallowed `Host` header & `curl -I` header check across `200`/`400`/`429`/`503`; verify `/verify-email` callback behavior in staging browser without open redirect or broken middleware bounce.
- **Expected result**: Zero references to production Supabase project, production backend, or production users exist anywhere in staging runtime or frontend build artifacts; disallowed `Host` returns `400`; all HTTP responses include expected security headers and HTTPS `Strict-Transport-Security`.
- **Evidence to collect**: Build output check, staging JS bundle grep, `curl -I` header capture, and DB tenant count proof.
