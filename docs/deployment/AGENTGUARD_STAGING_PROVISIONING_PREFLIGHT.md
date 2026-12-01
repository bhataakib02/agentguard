# AGENTGUARD — Staging Provisioning Preflight (Checkpoint 1)

**Document ID**: `AG-DEPLOY-PREFLIGHT-01`  
**Phase**: `Checkpoint 1 — Read-Only Staging Provisioning Preflight`  
**Classification**: `Internal Engineering & Security Operations`  
**Audit Date**: `2026-12-01`  
**Git Baseline**: Branch `main`, HEAD `2d74e28` (10 modified tracked files, 7 untracked files)

> [!IMPORTANT]
> This preflight document was produced under strict read-only change control. **Zero cloud resources, Supabase projects, Render services, Vercel deployments, database schemas, or emails have been created or modified.**

---

## 1. Repository & Deployment Configuration Audit

### 1.1 Local Git Working Tree State

At Checkpoint 1 inspection (`git status --short`), the repository on branch `main` (`HEAD 2d74e28`) contains pre-staging remediations and deployment artifacts that are **uncommitted locally**:

| State | File Path | Significance for Staging Provisioning |
| :--- | :--- | :--- |
| Modified | `backend/config.py` | Enforces fail-closed `ENVIRONMENT=staging` checks for `SECRET_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and `SUPABASE_JWT_SECRET`. |
| Modified | `backend/core/deps.py` | Blocks silent production Supabase fallback during token verification when `ENVIRONMENT=staging`. |
| Modified | `backend/core/rate_limiter.py` | Removes `user_metadata.org_id` trust fallback; resolves authoritative tenant/user identity from DB with TTL cache. |
| Modified | `backend/core/supabase_admin.py` | Blocks `SupabaseAdminClient` calls targeting production ref `xjragvyzlailmtfwjfnm` when `ENVIRONMENT=staging`. |
| Modified | `backend/routers/system.py` | Exposes authenticated `/api/system/readiness` composite gate evaluating DB, Redis broker, rate limiter, and Celery workers. |
| Modified | `backend/tests/test_global_rate_limiting.py` | Unit/integration test coverage for distributed rate-limiting, fail-closed auth, and tenant identity remediation. |
| Modified | `docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_VARIABLES.md` | Staging environment variable specification (updated alongside this preflight). |
| Modified | `docs/security/AGENTGUARD_GLOBAL_RATE_LIMITING_IMPLEMENTATION_SPEC.md` | AG-SEC-02 rate-limiting specification. |
| Modified | `frontend/next.config.mjs` | Build-time staging guard aborting builds if staging/preview points to production Supabase or backend URLs. |
| Modified | `frontend/src/lib/supabase.ts` | Client-side fail-closed guard blocking staging/preview execution against production Supabase ref/key. |
| Untracked | `render.staging.yaml` | Staging Render Blueprint defining KeyValue Redis, Web API, Celery Worker, and Celery Beat. |
| Untracked | `docs/audits/AGENTGUARD_PRE_STAGING_REMEDIATION_REPORT.md` | Pre-staging security remediation evidence report. |
| Untracked | `docs/audits/AGENTGUARD_PRE_STAGING_TENANT_IDENTITY_REMEDIATION.md` | Supabase JWT tenant attribution remediation report. |
| Untracked | `docs/deployment/AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md` | Legacy staging deployment runbook. |
| Untracked | `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md` | Staging provisioning checklist. |
| Untracked | `docs/security/AGENTGUARD_STAGING_RLS_EXECUTION_PLAN.md` | Staging RLS rollout reference plan. |
| Untracked | `docs/security/AGENTGUARD_STAGING_SECURITY_VALIDATION_PLAN.md` | High-level security validation plan. |

**Preflight Finding**:
- **No CI/CD Workflows**: There is **no `.github/` directory** in the repository (`No .github directory`). Automated build, lint, test, migration, or deployment pipelines do not exist in Git.
- **Uncommitted Cloud Deployment Blocker**: Because Render and Vercel deploy from Git branches/commits (`render.staging.yaml`, updated `backend/config.py`, `backend/core/rate_limiter.py`, `frontend/next.config.mjs`, and `frontend/src/lib/supabase.ts` are all local uncommitted/untracked changes), **cloud deployments pulling from remote Git will not receive the pre-staging security fixes or `render.staging.yaml` until an owner-authorized staging commit/branch push occurs.**

### 1.2 Container, Runtime & Dependency Parity

| Artifact | Purpose | Preflight Observations |
| :--- | :--- | :--- |
| `Dockerfile` & `backend/Dockerfile` | Container build (`python:3.10-slim`) | Both build `backend/requirements.txt` and start `uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --ws-ping-interval 20 --ws-ping-timeout 20`. |
| `backend/requirements.txt` | Python package manifest | Lists 22 runtime packages including `alembic>=1.13.0` (`fastapi`, `uvicorn[standard]`, `sqlalchemy>=2.0.0`, `psycopg2-binary>=2.9.0`, `celery>=5.3.0`, `redis>=4.5.0`, `supabase>=2.0.0`, etc.). Migrations remain operator/CI-gated (`AUTO_BOOTSTRAP_DB=false`). |
| `docker-compose.yml` | Local prod-like Docker stack | Runs `redis:7-alpine`, `api`, `worker`, `beat`. |
| `docker-compose.staging.yml` | Local isolated test containers | Spins up local Postgres 16 (`127.0.0.1:5433`) and Redis 7 (`127.0.0.1:6380`). Not connected to cloud staging. |
| `vercel.json` | Root Vercel configuration | Sets `"buildCommand": "cd frontend && npm run build"`, `"outputDirectory": "frontend/.next"`, `"installCommand": "cd frontend && npm install"`, `"framework": "nextjs"`. |
| `frontend/package.json` | Next.js manifest | `next@^14.2.15`, `react@^18.3.1`, `@supabase/supabase-js@^2.112.4`. Note: `optionalDependencies` has `@next/swc-win32-x64-msvc@^16.3.3` (Windows-only optional binary; skipped on Linux Vercel builders). |
| Local Operator Tooling | Workstation CLI availability | Verified installed locally: Python `3.10.11`, `alembic 1.13.2`, `sqlalchemy 2.0.35`, `psycopg2 2.9.9`, `redis 5.1.0`, `gh`, `docker`, `vercel 50.1.4` (not logged in). **Missing locally**: `psql`, `pg_dump`, `openssl`, `redis-cli`, `render` CLI, and `RENDER_API_KEY`. |

---

## 2. Supabase Staging Readiness Assessment

### 2.1 Observed Organization State & Hard Quota Blocker

Inspection of the connected Supabase organization establishes:
- **Organization**: `thefreelancer2076@gmail.com's Org` (`id: mnyhhcqzrdvvwoahenrs`)
- **Billing Plan**: `tier_free` (`plan: "free"`)
- **Active Project Slots**: **2 of 2 active slots consumed**:
  1. `AgentGuard` (`ref: xjragvyzlailmtfwjfnm`, region `ap-south-1`) — **PRODUCTION (strictly off-limits)**
  2. `Dubiqo Website` (`ref: xgpyzoanflwntbihembt`) — second active Free-tier project
- **Inactive Projects**: 5 `INACTIVE` projects already present on the account.

> [!CAUTION]
> **Hard Blocker (INFRA-BLOCK-01)**: Creating a dedicated `AgentGuard-Staging` project on organization `mnyhhcqzrdvvwoahenrs` is currently **blocked by Supabase Free-tier quota (maximum 2 active projects per account)**.

### 2.2 Approved Resolution Options (Owner Decision Required)

No staging database exists yet. Before Checkpoint 2A can create `AgentGuard-Staging` in region **`ap-southeast-1`** (Singapore, colocated with Render's `singapore` region), the project owner must select one of:
1. **Upgrade / Pay-As-You-Go**: Upgrade org `mnyhhcqzrdvvwoahenrs` to Supabase Pro / paid plan so >2 active projects are permitted.
2. **Pause Secondary Non-AgentGuard Project**: Have the owner pause `Dubiqo Website` (`xgpyzoanflwntbihembt`) via Supabase Dashboard to free 1 active slot.
3. **Dedicated Separate Supabase Organization**: Provision `AgentGuard-Staging` under a separate Supabase organization dedicated to non-production/staging.

### 2.3 Target Supabase Staging Settings Required at Creation

- **Project Name**: `AgentGuard-Staging` (never reuse `AgentGuard` naming)
- **Region**: `ap-southeast-1` (matches Render `singapore` region to minimize connection/pooler latency)
- **PostgreSQL Engine**: PostgreSQL 15+ / 17+ (`uuid-ossp` and `pgcrypto` extensions supported; verified requested by `0001_initial_canonical_schema.py`)
- **Connection Strings Needed**:
  - Direct connection (`db.<staging-ref>.supabase.co:5432`, `sslmode=require`) for **Alembic migrations & RLS SQL application**
  - Direct or Session Pooler connection (`5432`/`6543`) for FastAPI, Worker, and Beat `DATABASE_URL`
- **Auth URL & Redirect Configuration**:
  - **Site URL**: `https://agentguard-staging.vercel.app` (exact staging frontend origin)
  - **Additional Redirect URLs**: `https://agentguard-staging.vercel.app/**` (and optional controlled staging preview pattern if authorized)
  - **Production Isolation Check**: Production project ref `xjragvyzlailmtfwjfnm` is explicitly blocked in `backend/config.py`, `backend/core/deps.py`, `backend/core/supabase_admin.py`, `frontend/next.config.mjs`, and `frontend/src/lib/supabase.ts` whenever `ENVIRONMENT=staging` or `NEXT_PUBLIC_APP_ENV=staging`.
- **Supabase `app_metadata.org_id` Caveat**: `backend/core/supabase_admin.py` (`create_user`, `update_user`) writes `user_metadata={"full_name": ...}` and does **not** populate `app_metadata.org_id`. Therefore:
  - Backend FastAPI API calls resolve `org_id` authoritatively from PostgreSQL `public.users` (`backend/core/deps.py`, `backend/core/rate_limiter.py`).
  - Direct PostgREST queries using `authenticated` Supabase JWTs will resolve `public.current_org_id() = NULL` unless `app_metadata.org_id` is populated on the Supabase user or transaction GUCs are used via trusted `postgres`/`service_role`.

---

## 3. PostgreSQL, Alembic & RLS Migration Preflight

### 3.1 Canonical Schema Source of Truth

Static inspection confirms 100% table parity between SQLAlchemy ORM models and Alembic migrations:
- `backend/models.py`: **50** `__tablename__` definitions.
- `backend/alembic/versions/0001_initial_canonical_schema.py` (`revision = '0001_initial_canonical_schema'`): creates **49** tables + `CREATE EXTENSION IF NOT EXISTS "uuid-ossp"` and `pgcrypto`, using `models.GUID()` (`UUID(as_uuid=False)` on PostgreSQL).
- `backend/alembic/versions/0002_add_otp_challenges_table.py`: idempotently creates/verifies **1** table (`otp_challenges`).

> [!WARNING]
> **Confirmed Documentation Discrepancy (`0002_add_otp_challenges` vs `0002_add_otp_challenges_table`)**:
> `backend/alembic/versions/0002_add_otp_challenges_table.py` line 16 defines:
> `revision: str = '0002_add_otp_challenges'`
> Existing runbooks (`docs/security/AGENTGUARD_STAGING_RLS_MIGRATION_RUNBOOK.md:78` and `docs/security/AGENTGUARD_STAGING_RLS_EXECUTION_PLAN.md`) erroneously state the expected `alembic current` / `alembic_version.version_num` output is `0002_add_otp_challenges_table`. Operators **must verify against `'0002_add_otp_challenges'`** instead.

### 3.2 Alembic Operational Prerequisites & Startup Interaction

1. **Alembic Dependency & Controlled Execution**: `backend/requirements.txt` now includes `alembic>=1.13.0` for container/CLI parity alongside `AUTO_BOOTSTRAP_DB=false`, while migrations remain strictly manual/CI-gated (`alembic upgrade head`) **prior** to booting Render web services.
2. **Database Target Safety Guard**: `backend/database.py` (`validate_test_database_target`) blocks `supabase.co`, `pooler.supabase.com`, `aws-0-`, `agentguard-prod`, and `db.agentguard.io` when `ENVIRONMENT` is `testing`/`test` or pytest is loaded, while **permitting** dedicated staging URLs when `ENVIRONMENT=staging` (paired with `backend/config.py` blocking `_PROD_SUPABASE_REF = "xjragvyzlailmtfwjfnm"`).
3. **`AUTO_BOOTSTRAP_DB=False` & Canonical Plans**: On startup, `backend/main.py` lines 22–30 skips automatic `Base.metadata.create_all` when `AUTO_BOOTSTRAP_DB=False`, and calls `ensure_canonical_plans()` idempotently to seed `FREE`, `STARTER`, `PROFESSIONAL`, `PRO`, and `ENTERPRISE` in `public.plans`. **Run `alembic upgrade head` before starting `agentguard-staging-backend`** so `ensure_canonical_plans()` succeeds cleanly on initial boot.

### 3.3 RLS Migration SQL Preflight (`20261125010000_idempotent_defense_in_depth_rls.sql`)

Inspection of `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql` (576 lines, wrapped in `BEGIN; ... COMMIT;`) verified:
- **Table Coverage**: Explicitly references and protects **all 50 of 50 Alembic tables** when present (`organizations`, `18` `direct_tables` + `6` optional `IF EXISTS` legacy names, `audit_logs`, `tools`, `siem_configs`, `agent_relationships`, `sessions`, `decisions`, `17` `agent_child_tables`, `notifications`, `webhook_deliveries`, `policy_rules`, `4` `global_tables`, and `otp_challenges`).
- **Role Privileges & Revocations**:
  - Strips `ALL` privileges on all `public` tables from `anon` and revokes `TRUNCATE, REFERENCES, TRIGGER` from `authenticated` (including via `ALTER DEFAULT PRIVILEGES FOR ROLE postgres`).
  - Completely revokes `anon, authenticated` access on `public.sessions` and `public.otp_challenges`, and revokes `UPDATE, DELETE` on `public.audit_logs` from `authenticated`.
- **Architectural Caveat (Bypass Roles vs PostgREST)**:
  - The script executes `ALTER TABLE ... ENABLE ROW LEVEL SECURITY;` (it does **NOT** execute `FORCE ROW LEVEL SECURITY`) and creates `service_role_all` policies (`FOR ALL TO service_role USING (true)`).
  - Because `DATABASE_URL` on Supabase typically connects as table owner `postgres`, FastAPI/Celery application queries bypass RLS automatically (isolation relies on application RBAC + SQLAlchemy tenant filters) unless explicitly switched to non-owner role + `SET LOCAL ROLE authenticated` + `app.current_org_id` / `request.jwt.claims`.
  - Direct PostgREST client calls (`authenticated` / `anon`) **are** strictly governed by RLS.
- **`notifications` Policy Dependency on Supabase `auth.uid()`**: Line 425 compares `public.users.auth_user_id = auth.uid()::text OR public.users.id = auth.uid()`. This works cleanly on Supabase PostgreSQL where `auth.uid()` exists, whereas plain Docker Postgres without Supabase's `auth` schema cannot evaluate `auth.uid()` in non-super-admin `authenticated` queries.
- **No Production DB Impact**: `docs/proposed_migrations/` files are NOT executed automatically by Alembic or `main.py`; they must be applied explicitly against staging only using `psql` or Supabase SQL Editor (after backing up staging DB and inspecting the rollback script `20261125010000_idempotent_defense_in_depth_rls_rollback.sql`).

---

## 4. Render Staging Blueprint Readiness (`render.staging.yaml`)

`render.staging.yaml` defines 4 isolated services in region **`singapore`** and shared env group `agentguard-staging-shared`:

| Service Name | Type | Plan | Build / Start Command | Preflight Findings |
| :--- | :--- | :--- | :--- | :--- |
| `agentguard-staging-redis` | `keyvalue` | `starter` | Managed Redis (`maxmemoryPolicy: noeviction`, `ipAllowList: []`) | Good eviction setting (`noeviction`) prevents silent loss of rate-limit sliding windows, WS tickets, and Celery queues. Internal private `connectionString` uses `redis://...` without external exposure (`ipAllowList: []`). |
| `agentguard-staging-backend` | `web` | `starter` | `rootDir: backend`<br>`pip install -r requirements.txt`<br>`uvicorn main:app --host 0.0.0.0 --port $PORT --ws-ping-interval 20 --ws-ping-timeout 20` | `healthCheckPath: /health/ready` checks **DB only** (`SELECT 1;`). Operators must separately verify `/api/system/readiness` (authenticated) for Redis, Rate Limiter, and Worker readiness. `CORS_ORIGINS`, `TRUSTED_HOSTS`, and 7 secrets are `sync: false` (manual entry). |
| `agentguard-staging-worker` | `worker` | `starter` | `rootDir: backend`<br>`pip install -r requirements.txt`<br>`celery -A celery_app.celery_app worker --loglevel=info --concurrency=4 -Q celery` | Connects cleanly to `agentguard-staging-redis` and staging Postgres. |
| `agentguard-staging-beat` | `worker` | `starter` | `rootDir: backend`<br>`pip install -r requirements.txt`<br>`celery -A celery_app.celery_app beat --loglevel=info` | Single instance (`numInstances: 1`), runs all 7 periodic schedules in `backend/celery_app.py`. |

### Critical Render Preflight Gaps Identified

1. **Untracked Blueprint & Uncommitted Changes**: `render.staging.yaml` and backend fixes exist only locally. Render Blueprint sync requires an owner-authorized Git commit/push to a staging branch (or `main`), OR manual creation of all 4 Render services via Dashboard.
2. **Internal `redis://` vs External `rediss://` + Celery SSL Parameter**:
   - Render `fromService property: connectionString` injects internal private-network `redis://...` (within the same `singapore` region).
   - If an external `rediss://` URL (e.g., Upstash or Render External Redis URL) is ever supplied to `CELERY_BROKER_URL` or `CELERY_RESULT_BACKEND`, **`backend/celery_app.py` does not set `broker_use_ssl` or `redis_backend_use_ssl`**, so Celery 5+ will raise a `ValueError` unless `?ssl_cert_reqs=CERT_REQUIRED` (or `CERT_NONE`) is appended to the `rediss://` URL. (`rate_limiter.py` and `ws_manager.py` use `redis.from_url`, which handles `rediss://` natively.)
3. **Remediated Staging `CORS_ORIGIN_REGEX` Default**:
   - Following Checkpoint 1.5, `backend/config.py` defaults `CORS_ORIGIN_REGEX` to `None` in staging (`is_strict_cloud`) and fails closed if any configured regex admits third-party or production origins.
4. **Enforced `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true`**:
   - Following Checkpoint 1.5, `backend/routers/billing.py` enforces mandatory webhook signature verification in `staging` (`ENVIRONMENT == "staging"`), and `render.staging.yaml` explicitly declares `BILLING_WEBHOOK_VERIFICATION_MANDATORY="true"`.
5. **Non-Configurable Attributes in `agentguard-staging-shared`**:
   - `PROJECT_NAME` (`AGENTGUARD Staging`) and `API_V1_STR` (`/api`) appear in `render.staging.yaml`, but `backend/config.py` lines 15 & 17 define them as static class constants (`os.getenv` is not read for them). Harmless, but `PROJECT_NAME` in OpenAPI docs will remain `"AGENTGUARD"`.
6. **External Redis Inspection Constraint**: Because `ipAllowList: []` restricts `agentguard-staging-redis` to internal Render private networking, external CLI `redis-cli` tests from an operator workstation cannot reach Render Redis directly; verification must execute through staging API/worker endpoints, Render Shell, or an internal Render one-off job.

---

## 5. Vercel Staging Frontend Readiness

### 5.1 Dedicated Vercel Staging Project vs Preview Deployments

| Approach | Operational Isolation | Fail-Closed Guard Compatibility | Recommendation |
| :--- | :--- | :--- | :--- |
| **Dedicated Vercel Project (`agentguard-staging`)** attached to `staging` branch | Full separation of domains (`agentguard-staging.vercel.app`), build caches, env vars, logs, and access control from production `agentguard-beta-ten.vercel.app`. | Cleanly applies Production/Preview env vars solely for staging without risking production env collisions. | **Recommended** once branching/provisioning is approved. |
| **Vercel Preview Deployment** on existing production project (`VERCEL_ENV=preview`) | Shares Vercel project dashboard/logs with production; staging vars live under `Preview` scope. | Triggers `isStagingBuild` automatically via `process.env.VERCEL_ENV === "preview"`. | Viable intermediate step if a single Vercel project is desired, **only** if all 5 staging `NEXT_PUBLIC_*` Preview vars are configured cleanly before build. |

### 5.2 Frontend Config & Fail-Closed Preflight Checks

1. **`vercel.json` Root Directory Trap**: Root `vercel.json` specifies `cd frontend && npm run build` and `outputDirectory: "frontend/.next"`. If Vercel Project Root Directory is left at `.` (repo root), `vercel.json` works directly; if Project Root Directory is set to `frontend`, those `cd frontend` commands must be overridden or removed in Vercel settings.
2. **Client Bundle Staging Guard (`NEXT_PUBLIC_APP_ENV=staging`)**:
   - `frontend/next.config.mjs` checks `NEXT_PUBLIC_APP_ENV`, `NEXT_PUBLIC_ENVIRONMENT`, `VERCEL_ENV`, `VERCEL_GIT_COMMIT_REF`, and `NEXT_PUBLIC_API_URL` at build time.
   - `frontend/src/lib/supabase.ts` checks `NEXT_PUBLIC_APP_ENV`, `NEXT_PUBLIC_ENVIRONMENT`, `NEXT_PUBLIC_VERCEL_ENV`, `VERCEL_ENV`, and `NEXT_PUBLIC_API_URL` at bundle/runtime. Setting `NEXT_PUBLIC_APP_ENV=staging` explicitly guarantees fail-closed protection in **both** server/build and browser bundles.
3. **Fail-Closed `NEXT_PUBLIC_SITE_URL` (`frontend/src/app/layout.tsx`)**:
   - Following Checkpoint 1.5, `frontend/src/lib/staging-guard.mjs` + `frontend/src/app/layout.tsx` forbid missing or production `NEXT_PUBLIC_SITE_URL` in staging/preview builds rather than falling back to `"https://agentguard-beta-ten.vercel.app"`.
4. **Build-Time Inlining**: Every `NEXT_PUBLIC_*` variable is inlined into JS bundles during `next build`. Any change to `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, or `NEXT_PUBLIC_SITE_URL` requires a **Vercel redeploy without build cache**.

---

## 6. Email & Notification Safety Preflight

Inspection of `backend/services/email_service.py` and `backend/routers/auth.py` confirms:
- **Safe Non-Delivery Default**: `render.staging.yaml` sets `EMAIL_PROVIDER=MOCK`. In `EmailService.is_configured()`, `MOCK` returns `True` without connecting to Brevo, Resend, or external SMTP.
- **Process-Local Mock Sink (`sent_emails_mock`)**: `EmailService.send_email()` appends email records (`to_email`, `subject`, `body_text`, `has_html`, `attachment_count`, `correlation_id`) to `self.sent_emails_mock` (an in-memory Python list per worker/API process) and logs only recipient email + subject (`[MockEmailProvider] corr_id=... Mock delivered email to ...`), **never OTP codes**.
- **OTP Verification Implications in Staging**: Because OTP codes are intentionally excluded from logs and responses (`auth.py:37` `_dispatch_otp_and_build_response`), under `EMAIL_PROVIDER=MOCK` you **can** verify OTP generation, cooldowns, hashed storage (`otp_challenges`), and audit logs, **or** test full OTP code entry only by temporarily pointing `EMAIL_PROVIDER=SMTP` to an isolated Mailtrap/capture sandbox (`sandbox.smtp.mailtrap.io:587`) where test-only mailboxes inspect captured codes safely without emailing real humans.
- **Celery Email Tasks**: Background tasks (`backend/tasks/notification_tasks.py`, `report_tasks.py`) use the same `email_service` singleton and respect `EMAIL_PROVIDER=MOCK`.
- **Other Notification Channels**: Keep `SLACK_WEBHOOK_URL`, `SLACK_BOT_TOKEN`, and `TEAMS_WEBHOOK_URL` unset (or pointed solely to an isolated `#agentguard-staging-alerts` channel).

---

## 7. Ordered Manual Provisioning Sequence (Checkpoints 1A–1M)

Execute **strictly in order** once owner approvals and Git sync decisions are complete. Do **not** proceed to any later checkpoint until all exit gates of the prior step pass.

| Checkpoint | Step Name | Owner / Operator Actions | Blocking Exit Gate |
| :--- | :--- | :--- | :--- |
| **1A** | **Quota & Git Sync Gate** | 1. Owner resolves Supabase Free-tier quota (upgrade org `mnyhhcqzrdvvwoahenrs`, pause `Dubiqo Website`, or approve separate org).<br>2. Owner reviews local uncommitted diff + `render.staging.yaml` and authorizes staging branch/commit push to remote Git (if Blueprint/Vercel Git deploys are used). | Active Supabase slot available; staging codebase & `render.staging.yaml` available to cloud builders. |
| **1B** | **Create Isolated Supabase Project** | Create project `AgentGuard-Staging` in `ap-southeast-1` with a freshly generated high-entropy DB password. Record staging Project Ref, URL, Publishable/Anon Key, JWT Secret, Service Role Key, and DB connection strings cleanly in secret store (never commit to Git). | New staging ref != `xjragvyzlailmtfwjfnm`; API health responds on new staging project URL. |
| **1C** | **Generate Fresh Staging Cryptographic Keys** | Generate 100% distinct staging `SECRET_KEY` (>=32 chars / 64 hex), `LOCAL_AES_MASTER_KEY` (64 hex), optional `AGENTGUARD_PASSPORT_PRIVATE_KEY` (base64/64-hex Ed25519 seed), and webhook secrets via CSPRNG. | Zero shared keys/secrets with production. |
| **1D** | **Run Alembic Baseline Migrations** | From operator shell (with `alembic 1.13.2`) using staging `DATABASE_URL` and `ENVIRONMENT=staging`: verify target host != prod ref -> run `alembic upgrade head` -> inspect `alembic current` (`0002_add_otp_challenges`). | All 50 tables + `alembic_version = 0002_add_otp_challenges` created cleanly in staging DB. |
| **1E** | **Apply & Validate PostgreSQL RLS SQL** | Apply `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql` transactional SQL against staging DB; verify `relrowsecurity = true` across all 50 application tables + `alembic_version` (51 total), inspect `pg_roles` (`rolsuper`, `rolbypassrls`), verify helper functions `current_org_id()` / `is_super_admin()`, and execute `pytest backend/tests/test_postgresql_rls_validation.py` against `POSTGRES_TEST_URL` (staging/isolated test schema). | All 17 RLS tests pass against live staging PostgreSQL; `anon` has zero table grants; `alembic_version`/`sessions`/`otp_challenges` inaccessible to client roles; cross-tenant `authenticated` isolation proven. |
| **1F** | **Provision Render Staging Redis** | Create `agentguard-staging-redis` (`keyvalue`, `singapore`, `starter`, `maxmemoryPolicy: noeviction`, `ipAllowList: []`). | Redis instance `Available` in Render `singapore`. |
| **1G** | **Configure Render Staging Env Group & Secrets** | Populate `agentguard-staging-shared` and per-service secrets (`DATABASE_URL`, `SECRET_KEY`, `LOCAL_AES_MASTER_KEY`, `SUPABASE_*`, `CORS_ORIGINS`, restricted `CORS_ORIGIN_REGEX`, `TRUSTED_HOSTS`, `EMAIL_PROVIDER=MOCK`, `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true`, `AGENTGUARD_ALLOW_LOCAL_TOOLS=false`, `AGENTGUARD_ALLOW_LOCAL_SANDBOX=false`, `RATE_LIMIT_STORAGE_BACKEND=REDIS`). | All required vars present; `xjragvyzlailmtfwjfnm` and prod domains absent. |
| **1H** | **Deploy Render Staging Backend API** | Deploy `agentguard-staging-backend` (`uvicorn main:app ...`). Confirm startup logs show staging environment, Supabase Admin `ACTIVE`, RateLimiter `Connected to Redis cluster`, and `ensure_canonical_plans()` seeded `plans`. | `GET /health/live` -> 200; `GET /health/ready` -> 200 (`CONNECTED`). |
| **1I** | **Deploy Render Staging Worker & Beat** | Deploy `agentguard-staging-worker` (`celery worker`) and `agentguard-staging-beat` (`celery beat`, `numInstances: 1`), wired to `agentguard-staging-redis` and staging Postgres. | Worker connects to Redis without TLS errors; `GET /api/system/readiness` returns HTTP 200 `READY` (`rate_limiter: HEALTHY`, `redis_broker: HEALTHY`, `celery_worker: HEALTHY`). |
| **1J** | **Provision Vercel Staging Frontend** | Create dedicated Vercel project `agentguard-staging` (recommended) or Preview branch config; verify Root Directory matches `vercel.json`; inject `NEXT_PUBLIC_APP_ENV=staging`, `NEXT_PUBLIC_SITE_URL`, `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`; trigger build. | `next build` passes staging isolation guard cleanly (no abort); deployed app renders UI targeting staging backend + staging Supabase. |
| **1K** | **Configure Staging Auth Redirects & CORS** | Update Supabase Staging Auth Site URL (`https://agentguard-staging.vercel.app`) & Redirect URLs; verify Render `CORS_ORIGINS` and restricted `CORS_ORIGIN_REGEX` match Vercel staging domain exactly. | Browser login, CORS preflight, and unauthorized origin rejection verified. |
| **1L** | **Seed Controlled Staging Test Data** | Optionally seed non-production QA/smoke tenants and test accounts (via platform Super Admin bootstrap or controlled staging seed script with distinct test passwords — never production customer/user data). | Isolated Org A / Org B test identities operational in staging DB & Supabase Staging Auth. |
| **1M** | **Execute Real Redis + 25-Point Security Suite** | Run the complete verification battery in `docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md`, collect artifacts, capture `/api/system/readiness` and 429/503 CORS headers, and publish Checkpoint 2/3 Verification Report. | 25/25 security regression checks & Real Redis verification passed with zero cross-environment leakage. |
