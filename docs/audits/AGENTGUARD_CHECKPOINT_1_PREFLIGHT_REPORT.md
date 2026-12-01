# AGENTGUARD — Checkpoint 1: Staging Provisioning Preflight Report

**Report ID**: `AG-CHK1-PREFLIGHT-20261201`  
**Audit Phase**: `Checkpoint 1 — Read-Only Staging Provisioning Preflight`  
**Audit Date**: `2026-12-01`  
**Git Baseline Verified**: Branch `main`, HEAD `2d74e28` (+ 10 modified tracked files, 7 untracked files)

## Verdict

> ### **VERDICT: `READY FOR STAGING PROVISIONING WITH CONDITIONS`**

AGENTGUARD's codebase contains strong pre-staging fail-closed isolation guards (`backend/config.py`, `backend/core/deps.py`, `backend/core/supabase_admin.py`, `backend/core/rate_limiter.py`, `frontend/next.config.mjs`, `frontend/src/lib/supabase.ts`), 50-of-50 table parity across `models.py`, Alembic migrations, and defense-in-depth RLS SQL, plus safe `EMAIL_PROVIDER=MOCK` containment. However, **actual cloud provisioning cannot begin cleanly until concrete infrastructure blockers, configuration gaps, and live runtime unverified risks documented in this report are resolved.**

> [!CAUTION]
> **What Has NOT Happened Yet**: No cloud staging infrastructure exists yet. Production Supabase project `AgentGuard` (`xjragvyzlailmtfwjfnm`) was never modified. PostgreSQL RLS has **not** been validated on a live cloud staging database, real Redis behavior has **not** been tested against a live managed Redis instance, and live email / Render / Vercel staging deployments have **not** executed.

---

## 1. Executive Summary

This read-only preflight inspected repository state, CI/CD workflows, container/runtime packaging, Supabase organization quotas, Alembic migrations, defense-in-depth PostgreSQL RLS SQL, `render.staging.yaml`, Vercel frontend build guards, `EMAIL_PROVIDER=MOCK` OTP behavior, all environment variable reads across `backend/` (`106` keys) and `frontend/` (`12` references), and staging security verification readiness.

**Key Preflight Conditions Required Before Proceeding to Checkpoint 2 (Live Cloud Provisioning)**:
1. **Resolve Supabase Free-Tier Quota Blocker (`INFRA-BLOCK-01`)**: Organization `mnyhhcqzrdvvwoahenrs` is on `tier_free` with **2/2 active slots used** (`AgentGuard` [prod] + `Dubiqo Website`). Owner must upgrade, pause `Dubiqo Website`, or authorize a separate organization before `AgentGuard-Staging` (`ap-southeast-1`) can be created.
2. **Owner-Authorized Git Sync Gate (`INFRA-BLOCK-02`)**: Pre-staging security fixes and `render.staging.yaml` exist **only in the local working tree** (uncommitted/untracked). Render Blueprint and Vercel Git builds will deploy stale remote `2d74e28` code unless committed/pushed to a staging branch (or manually mirrored).
3. **Mandatory Staging Env Overrides Beyond `render.staging.yaml` (`CONF-01`, `CONF-02`, `CONF-03`)**:
   - Explicitly add `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true` in staging (otherwise `backend/routers/billing.py` skips signature enforcement when webhook secrets are unset in non-`production`).
   - Override `CORS_ORIGIN_REGEX` in staging (default `^https://([a-zA-Z0-9_-]+\.)?vercel\.app$` in `backend/config.py:93` accepts arbitrary third-party `*.vercel.app` origins).
   - Explicitly set `NEXT_PUBLIC_APP_ENV=staging` and `NEXT_PUBLIC_SITE_URL=https://agentguard-staging.vercel.app` (overriding `frontend/src/app/layout.tsx:5` production URL fallback).
4. **Alembic Operational Execution Note (`CONF-04`, `CONF-05`)**:
   - Run `alembic upgrade head` from an environment with `alembic>=1.13.2` installed (because `alembic` is absent from `backend/requirements.txt`) **before** booting Render web services.
   - Verify database revision against **`0002_add_otp_challenges`** (`backend/alembic/versions/0002_add_otp_challenges_table.py:16`), correcting older docs that expected `0002_add_otp_challenges_table`.

---

## 2. Deliverable Cross-References

All Checkpoint 1 preflight findings and execution runbooks are organized across 4 deliverables:
1. **Provisioning Preflight & Ordered Sequence (1A–1M)**: `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md`
2. **Safe RLS, Real Redis & 25-Point Security Test Plan**: `docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md`
3. **Exhaustive Staging Environment Variables Inventory**: `docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_VARIABLES.md`
4. **This Executive Report & Risk Register**: `docs/audits/AGENTGUARD_CHECKPOINT_1_PREFLIGHT_REPORT.md`

---

## 3. Infrastructure & Repository Assessment Summary

| Domain | Assessed Readiness | Verified Evidence & Key Gaps |
| :--- | :--- | :--- |
| **Git & CI Workflows** | **Conditional** | Branch `main` (`2d74e28`), 10 modified + 7 untracked files; **zero `.github/` CI workflows**; uncommitted fixes must reach remote Git or manual deploys before cloud build. |
| **Packaging & Tooling** | **Conditional** | `Dockerfile`, `backend/Dockerfile`, and `render.staging.yaml` align on Python `3.10`; **gap**: `alembic` is missing from `backend/requirements.txt`; local machine has Python `3.10.11`, `alembic 1.13.2`, `psycopg2 2.9.9`, `redis 5.1.0`, `docker`, `vercel 50.1.4` (unauthenticated), and lacks `psql`/`openssl`/`redis-cli`/`render`. |
| **Supabase Staging** | **Blocked on Quota** | Connected org `mnyhhcqzrdvvwoahenrs` has `2/2` Free-tier slots active (`AgentGuard` [`xjragvyzlailmtfwjfnm`, prod] + `Dubiqo Website` [`xgpyzoanflwntbihembt`]) plus 5 `INACTIVE` projects. Target region `ap-southeast-1` matches Render `singapore`. `supabase_admin.py` does not set `app_metadata.org_id` (safe for backend FastAPI DB-authoritative auth; direct PostgREST `authenticated` tokens lack org claim unless added). |
| **PostgreSQL, Alembic & RLS** | **Code Ready / Unrun on Live Staging** | 100% 50-table parity between `backend/models.py`, `0001_initial_canonical_schema` + `0002_add_otp_challenges`, and `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`. Uses `ENABLE ROW LEVEL SECURITY` (`postgres` owner & `service_role` bypass; `anon` stripped; `sessions` & `otp_challenges` revoked; `audit_logs` `UPDATE`/`DELETE` revoked). 15 pytest RLS tests exist (`test_postgresql_rls_validation.py`) but skip without `POSTGRES_TEST_URL`. |
| **Render Blueprint (`render.staging.yaml`)** | **Conditional** | Defines `agentguard-staging-redis` (`noeviction`, `ipAllowList: []`), `agentguard-staging-backend` (`/health/ready` DB-only probe), `agentguard-staging-worker`, and `agentguard-staging-beat` (`numInstances: 1`). Untracked in Git; missing `BILLING_WEBHOOK_VERIFICATION_MANDATORY`, narrowed `CORS_ORIGIN_REGEX`, and `alembic` in requirements. External `rediss://` URLs with Celery would also require `?ssl_cert_reqs=...`. |
| **Vercel Frontend** | **Conditional** | Local CLI unauthenticated; root `vercel.json` builds `frontend/` cleanly when Root Directory = `.`. Fail-closed staging guards exist in `frontend/next.config.mjs` & `frontend/src/lib/supabase.ts`, requiring `NEXT_PUBLIC_APP_ENV=staging` & `NEXT_PUBLIC_SITE_URL=https://agentguard-staging.vercel.app`. Dedicated staging project recommended over sharing prod project previews. |
| **Redis & Real-World Runtime** | **Unverified Live** | Rate limiter (`Lua` + `{rl:...}` cluster tags, fail-closed auth `503`), Celery broker, WS tickets, and `/api/system/readiness` are implemented, **but never tested against live cloud Redis**. Note: `ws_manager.py:197` `_is_production()` skips strict fail-closed WS ticket rejection when `ENVIRONMENT=staging`. |
| **Email & Notifications** | **Ready (Safe)** | `render.staging.yaml` enforces `EMAIL_PROVIDER=MOCK`. `EmailService` appends mock emails in-memory and never logs OTP codes in plaintext (`email_service.py`, `auth.py`). |

---

## 4. Environment Variable & Security Test Plan Summary

- **Complete Inventory Audited**: Scanned every `os.getenv` / `os.environ` call across `backend/` (excluding `tests/`): **`106` unique backend environment variables**, plus Render platform keys (`PYTHON_VERSION`, `PORT`), plus **`12` frontend `process.env` references** documented in `docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_VARIABLES.md` (no invented variable names).
- **Real Redis & 25-Point Security Suite**: `docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md` specifies exact test procedures, acceptance thresholds, and required artifacts across PostgreSQL RLS execution, Real Redis SLA/outage validation (R1–R9), and all 25 ordered security regression categories (Auth through Staging/Production Isolation).

---

## 5. Risk Register

Risk taxonomy distinguishes **Confirmed Issue**, **Unverified Risk**, **Infrastructure Dependency**, and **Production Blocker** (note: **never promote staging verification as production authorization** until all staging and production parity gates pass).

| Risk ID | Category | Severity | Risk Description | Observed Evidence | Mitigation | Verification Required | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **RSK-01** | **Infrastructure Dependency** | **Blocker** | Supabase Free-tier quota (2/2 active slots used) prevents creating `AgentGuard-Staging`. | Connected Supabase org `mnyhhcqzrdvvwoahenrs` (`tier_free`) shows active `AgentGuard` (`xjragvyzlailmtfwjfnm`) + `Dubiqo Website` (`xgpyzoanflwntbihembt`) + 5 `INACTIVE`. | Owner upgrades org to Pro, pauses `Dubiqo Website`, or selects a separate Supabase org before Checkpoint 1B. | Confirm active `AgentGuard-Staging` in `ap-southeast-1` distinct from prod ref. | **OPEN BLOCKER** |
| **RSK-02** | **Infrastructure Dependency** | **Blocker** | Uncommitted pre-staging security fixes and `render.staging.yaml` are invisible to remote Git-triggered Render/Vercel deploys. | `git status --short` (`HEAD 2d74e28`): 10 modified tracked files (`config.py`, `rate_limiter.py`, `deps.py`, `supabase_admin.py`, `system.py`, `next.config.mjs`, `supabase.ts`) + 7 untracked files (`render.staging.yaml`, docs). | Owner authorizes commit/push to an isolated `staging` branch (or manual dashboard setup mirroring all fixes). | Verify deployed `/system/health` commit SHA & staging fail-closed boot behavior. | **OPEN BLOCKER** |
| **RSK-03** | **Confirmed Issue** | **High** | Billing webhook signature checks are disabled by default in `staging` unless explicitly forced. | `backend/routers/billing.py:190-191, 286-287` sets `is_mandatory = is_production or bool(webhook_secret) or BILLING_WEBHOOK_VERIFICATION_MANDATORY`; `render.staging.yaml` omits `BILLING_WEBHOOK_VERIFICATION_MANDATORY`. | Set `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true` explicitly in Render staging API env group. | Security Test #21: unsigned/missing-secret webhook returns `500`/`400` in staging. | **OPEN** |
| **RSK-04** | **Confirmed Issue** | **High** | Staging default `CORS_ORIGIN_REGEX` accepts any `https://<anything>.vercel.app` site. | `backend/config.py:93` sets `None if is_prod else r"^https://([a-zA-Z0-9_-]+\.)?vercel\.app$"`; `render.staging.yaml` leaves `CORS_ORIGIN_REGEX` unset. | Explicitly set `CORS_ORIGIN_REGEX` in Render staging API to narrow staging pattern or blank `""`. | Security Test #16: verify unrelated `*.vercel.app` origins receive no CORS allow header. | **OPEN** |
| **RSK-05** | **Confirmed Issue** | **Medium** | `alembic` is absent from `backend/requirements.txt`, preventing `alembic` execution from stock Render container builds. | `backend/requirements.txt` lines 1–21 contain `sqlalchemy` & `psycopg2-binary` without `alembic`. | Execute Checkpoint 1D (`alembic upgrade head`) from controlled operator venv (`alembic 1.13.2` confirmed installed) before service boot, or add `alembic` in a future change. | Confirm `alembic_version` & 50 tables in staging DB prior to Checkpoint 1H. | **OPEN** |
| **RSK-06** | **Confirmed Issue** | **Low** | Runbooks expect wrong Alembic revision string (`0002_add_otp_challenges_table`). | `backend/alembic/versions/0002_add_otp_challenges_table.py:16` sets `revision: str = '0002_add_otp_challenges'`, conflicting with `AGENTGUARD_STAGING_RLS_MIGRATION_RUNBOOK.md:78`. | Operators verify against `0002_add_otp_challenges` per Checkpoints 1D/Preflight doc; clean up stale runbook strings later if desired. | `alembic current` matches `0002_add_otp_challenges (head)`. | **MITIGATED IN PREFLIGHT DOC** |
| **RSK-07** | **Confirmed Issue** | **Medium** | In `ENVIRONMENT=staging`, `auth.py` registration & local-login checks only hard-fail on `"production"`, and `ws_manager.py` `_is_production()` only enforces fail-closed Redis WS tickets in `"production"`. | `backend/routers/auth.py:346,810,917,1102`; `backend/ws_manager.py:197-228` check `== "production"`. If Redis or `SUPABASE_SERVICE_ROLE_KEY` fails in staging, WS tickets degrade silently to memory and registration falls back to local user without Supabase Auth. | Require `SUPABASE_SERVICE_ROLE_KEY` and `REDIS_URL` at Checkpoint 1G; monitor `/api/system/readiness` (`HTTP 503` if Redis/Worker drops). | Security Test #12, #24 & Real Redis R7/R9; evaluate tightening staging checks before prod promotion. | **OPEN** |
| **RSK-08** | **Confirmed Issue** | **Medium** | `20261125010000_idempotent_defense_in_depth_rls.sql` uses `ENABLE ROW LEVEL SECURITY` (not `FORCE`), so `postgres` owner / `service_role` queries bypass RLS. | Verified across lines 77–533 of `20261125010000_idempotent_defense_in_depth_rls.sql`. Backend SQLAlchemy relies on RBAC/tenant filters while PostgREST `authenticated` enforces RLS. | Keep API RBAC + cross-tenant tests mandatory; test RLS explicitly using `SET LOCAL ROLE authenticated`. Never run PostgREST queries as `service_role` on untrusted client input. | Security Test #6 & #7 (`test_postgresql_rls_validation.py` 15/15 passing). | **KNOWN DESIGN / MUST TEST** |
| **RSK-09** | **Confirmed Issue** | **Low** | `supabase_admin.py` does not set `app_metadata.org_id` when creating Supabase Auth users, while RLS `current_org_id()` reads `request.jwt.claims -> 'app_metadata' ->> 'org_id'`. | `backend/core/supabase_admin.py` writes `user_metadata` only; `20261125010000_idempotent_defense_in_depth_rls.sql:33-34`. | FastAPI backend works via DB `public.users` lookup (`deps.py`, `rate_limiter.py`). If direct client PostgREST is ever enabled, populate `app_metadata.org_id` server-side first. | Confirm PostgREST returns zero unauthorized rows by default and test RLS with explicit claim fixture. | **KNOWN DESIGN** |
| **RSK-10** | **Unverified Risk** | **High** | Real Render KeyValue Redis behavior (Lua sliding window concurrency, key expiry, fail-closed `503` on `/auth/*`, Celery Beat/Worker dispatch, TLS `rediss://` vs internal `redis://`) has never been tested live. | Prior AG-SEC-02 tests used `MemorySlidingWindowEngine` and `SharedMockRedisAdapter` only; `celery_app.py` omits `broker_use_ssl` if external `rediss://` were used without `?ssl_cert_reqs=...`. | Execute Real Redis Verification Plan (R1–R9) cleanly after Checkpoints 1F–1I. | Pass R1–R9 in `AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md`. | **UNVERIFIED LIVE** |
| **RSK-11** | **Unverified Risk** | **High** | Alembic + `20261125010000_idempotent_defense_in_depth_rls.sql` (including `auth.uid()` in `notifications` policy & 50-table policies) has not yet executed against live cloud Supabase PostgreSQL staging. | Previous `POSTGRESQL_VALIDATION_REPORT.md` ran against a local Docker PostgreSQL container prior to this session. | Execute Checkpoints 1D–1E cleanly against empty staging Supabase DB (`AgentGuard-Staging`) with `POSTGRES_TEST_URL`. | Pass `alembic upgrade head`, idempotent RLS re-run, and all 15 tests in `test_postgresql_rls_validation.py`. | **UNVERIFIED LIVE** |
| **RSK-12** | **Confirmed Issue** | **Medium** | Render `healthCheckPath: /health/ready` inspects DB `SELECT 1;` only, hiding dead Redis or dead Celery workers from Render LB probes. | `backend/main.py` `/health/ready` vs `backend/routers/system.py:160` (`/api/system/readiness`). | Keep `/health/ready` as LB stability probe (matching `fail-open` policy) and poll authenticated `/api/system/readiness` in staging validation & alerts. | Real Redis R9 & Security Test #24. | **MITIGATED BY MONITORING** |
| **RSK-13** | **Confirmed Issue** | **Medium** | `frontend/src/app/layout.tsx:5` falls back to production `https://agentguard-beta-ten.vercel.app` when `NEXT_PUBLIC_SITE_URL` is omitted; `client` bundle staging guard needs `NEXT_PUBLIC_APP_ENV=staging`. | `frontend/src/app/layout.tsx:5`, `frontend/next.config.mjs:6-10`, `frontend/src/lib/supabase.ts:7-12`. | Set `NEXT_PUBLIC_APP_ENV=staging` and `NEXT_PUBLIC_SITE_URL=https://agentguard-staging.vercel.app` in Vercel before build. | Security Test #25 build output & chunk inspection. | **OPEN** |
| **RSK-14** | **Confirmed Issue** | **Low** | Under `EMAIL_PROVIDER=MOCK`, emails are buffered per-process in memory and OTP codes are never logged, so live browser OTP end-to-end entry cannot inspect codes in logs. | `backend/services/email_service.py:690-711`, `backend/routers/auth.py:37-98`. | Verify OTP issuance, cooldown, `otp_challenges` hashing, and audit logs under `MOCK`, or run a single controlled session with Mailtrap sandbox (`SMTP`) for full code round-trip. | Security Test #3. | **DESIGN TRADE-OFF** |
| **RSK-15** | **Production Blocker** | **Critical** | Staging configuration intentionally enables `ALLOW_LOCAL_LOGIN=true` and `EMAIL_PROVIDER=MOCK`, and lacks automated CI workflows (`.github/` absent). `backend/config.py:158-159` also retains silent production fallback defaults when `ENVIRONMENT=production` omits `SUPABASE_URL`/`SUPABASE_PUBLISHABLE_KEY`. | `render.staging.yaml:20,24`; `No .github directory`; `backend/config.py:158-159`. | Do not treat staging sign-off as production readiness until prod keeps `ALLOW_LOCAL_LOGIN=false`, live transactional email provider, CI checks, and explicit production Supabase env verification. | Pre-production release gate after staging passes. | **OUT OF SCOPE FOR STAGING / PROD BLOCKER** |

---

## 6. Ordered Provisioning Sequence Summary (Checkpoints 1A–1M)

Full execution steps and gates are detailed in `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md` Section 7:
- **1A**: Owner resolves Supabase Free-tier quota + authorizes staging Git commit/push (or manual dashboard setup).
- **1B**: Provision `AgentGuard-Staging` Supabase project (`ap-southeast-1`).
- **1C**: Generate fresh staging CSPRNG keys (`SECRET_KEY`, `LOCAL_AES_MASTER_KEY`, `AGENTGUARD_PASSPORT_PRIVATE_KEY`, webhook secrets).
- **1D**: Run `alembic upgrade head` -> verify revision `0002_add_otp_challenges` and 50 tables.
- **1E**: Apply `20261125010000_idempotent_defense_in_depth_rls.sql` + execute 15 PostgreSQL RLS tests against staging test schema.
- **1F**: Provision Render `agentguard-staging-redis` (`singapore`, `noeviction`, `ipAllowList: []`).
- **1G**: Configure Render staging env group + secrets (including `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true`, narrowed `CORS_ORIGIN_REGEX`, `AGENTGUARD_ALLOW_LOCAL_TOOLS=false`, `AGENTGUARD_ALLOW_LOCAL_SANDBOX=false`).
- **1H**: Deploy `agentguard-staging-backend` -> verify `/health/ready` & `ensure_canonical_plans()`.
- **1I**: Deploy `agentguard-staging-worker` & `agentguard-staging-beat` -> verify `/api/system/readiness` returns HTTP 200 `READY`.
- **1J**: Provision Vercel staging frontend (`NEXT_PUBLIC_APP_ENV=staging`, `NEXT_PUBLIC_SITE_URL`, staging API/WS/Supabase URLs).
- **1K**: Configure Supabase staging Auth Site URL + Redirect URLs and verify CORS end-to-end.
- **1L**: Seed isolated non-production staging test orgs/users.
- **1M**: Execute Real Redis verification (R1–R9) + 25-point Staging Security Test Plan and record Checkpoint 2/3 evidence.

---

## 7. Remaining Prerequisites Before Checkpoint 2 Execution

1. **Owner Decision on Supabase Slot**: Upgrade org `mnyhhcqzrdvvwoahenrs`, pause `Dubiqo Website`, or specify an alternate org.
2. **Owner Authorization for Git Sync**: Authorize staging branch commit & push of local pre-staging security fixes + `render.staging.yaml`, OR confirm manual Render service creation.
3. **Owner Confirmation of Vercel Topology**: Dedicated Vercel staging project (`agentguard-staging` — recommended) vs Preview branch under existing Vercel project (requires owner Vercel CLI/Dashboard auth).
4. **Optional Email Sandbox Credentials**: Confirm `EMAIL_PROVIDER=MOCK` initially vs supplying isolated Mailtrap sandbox credentials for interactive OTP delivery testing.
