# AGENTGUARD — Pre-Staging Security & Isolation Remediation Report

**Document Reference**: `AGENTGUARD-AUDIT-PRE-STAGING-REMEDIATION-2026-12-01`  
**Audit Scope**: Checkpoint 0 Pre-Staging Remediations (Tasks 1–4)  
**Target State**: Pre-Provisioning Hardening prior to Staging Cloud Creation  
**Verdict**: **READY FOR STAGING PREPARATION**  
*(Staging infrastructure has NOT been provisioned yet; production readiness remains HELD.)*

---

## 1. Executive Summary

Prior to provisioning any staging cloud resources, Checkpoint 0 identified three pre-staging security and operational gaps in the AGENTGUARD codebase:
1. Client-editable `user_metadata.org_id` fallback inside Supabase JWT classification in `backend/core/rate_limiter.py`.
2. Hardcoded production Supabase URL (`https://xjragvyzlailmtfwjfnm.supabase.co`) and publishable key fallbacks across `backend/config.py`, `backend/core/deps.py`, `backend/core/supabase_admin.py`, and `frontend/src/lib/supabase.ts`, creating risk of silent production coupling if a staging environment variable is omitted.
3. Unmonitored rate-limiter Redis state in subsystem health reporting and lack of a unified authenticated staging infrastructure readiness endpoint alongside `/health/ready`.

All three items have been remediated with fail-closed staging safeguards, zero production regressions, and full automated test verification.

---

## 2. Findings Addressed & Changes Implemented

### 2.1 Task 1 — Supabase Tenant Identity Trust ([rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py), [deps.py](file:///d:/AGENTGUARD/backend/core/deps.py))
*(Detailed security analysis recorded in [AGENTGUARD_PRE_STAGING_TENANT_IDENTITY_REMEDIATION.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_PRE_STAGING_TENANT_IDENTITY_REMEDIATION.md).)*

- **Removed Untrusted Claims**: Deleted `user_metadata` and unvalidated top-level `org_id` lookup for Supabase JWTs in [rate_limiter.py#L700-L745](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L700-L745).
- **Added Authoritative DB Resolution**: Implemented cached `_resolve_db_user_identity()` ([rate_limiter.py#L581-L636](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L581-L636)) resolving active `(user.id, user.org_id)` from `models.User`, downgrading suspended/inactive users to `ANONYMOUS`, and falling back only to server-controlled `app_metadata.org_id` when no DB user record exists.
- **Unassigned Caller Isolation**: Isolated users lacking `org_id` under `unassigned:{actor_id}` ([rate_limiter.py#L874-L878](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L874-L878)).
- **JWT Claim Hardening**: Enforced `require_exp=True`, `audience="authenticated"`, `role != "anon"`, and rejection of `ws_ticket` / `password_reset` tickets across [rate_limiter.py#L671-L745](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L671-L745) and [deps.py#L45-L55](file:///d:/AGENTGUARD/backend/core/deps.py#L45-L55).
- **Staging Fail-Closed Alignment**: Updated [rate_limiter.py#L550-L552](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L550-L552) so `ENVIRONMENT="staging"` without `MEMORY` storage fails closed with HTTP 503 on sensitive auth endpoints when Redis is unreachable.

### 2.2 Task 2 — Staging Production-Fallback Safeguards

| Module / File | Production Behavior Preserved | Staging Fail-Closed Safeguard Added |
|:---|:---|:---|
| **[backend/config.py](file:///d:/AGENTGUARD/backend/config.py#L9-L197)** | When `ENVIRONMENT == "production"`, all existing settings, PostgreSQL requirement, and CORS/TrustedHost defaults remain preserved. | When `ENVIRONMENT == "staging"`, `Settings.reload()` raises `RuntimeError` if `SECRET_KEY` is weak/default (<32 chars), `DATABASE_URL` is missing/SQLite or contains production ref `xjragvyzlailmtfwjfnm`, `SUPABASE_URL` is missing/non-HTTPS or references `xjragvyzlailmtfwjfnm`, `SUPABASE_PUBLISHABLE_KEY` is missing/placeholder or equals production key, or `SUPABASE_JWT_SECRET` is missing (<16 chars). Unset `CORS_ORIGINS`/`TRUSTED_HOSTS` default strictly to staging hosts. |
| **[backend/core/deps.py](file:///d:/AGENTGUARD/backend/core/deps.py#L59-L76)** | Existing production & dev Supabase HTTP verification fallback remains unchanged when `ENVIRONMENT != "staging"`. | When `ENVIRONMENT == "staging"`, `verify_supabase_token()` blocks any `/auth/v1/user` verification call if `SUPABASE_URL` is empty/production `xjragvyzlailmtfwjfnm` or uses the production publishable key, logging an isolation error and returning `None`. |
| **[backend/core/supabase_admin.py](file:///d:/AGENTGUARD/backend/core/supabase_admin.py#L46-L89)** | Production and test instantiation unchanged (`no-op` when key unset in test/dev). | `SupabaseAdminClient.__init__()` and `_request()` raise `RuntimeError` in `staging` if `SUPABASE_URL` is unset or targets production ref `xjragvyzlailmtfwjfnm`. |
| **[frontend/src/lib/supabase.ts](file:///d:/AGENTGUARD/frontend/src/lib/supabase.ts#L1-L40)** | Local dev and production builds preserve existing fallback when not flagged as staging/preview. | Detects `NEXT_PUBLIC_APP_ENV=staging`, `NEXT_PUBLIC_ENVIRONMENT=staging`, `VERCEL_ENV=preview`, `NEXT_PUBLIC_VERCEL_ENV=preview`, or `staging` in `NEXT_PUBLIC_API_URL`, and throws immediately if `NEXT_PUBLIC_SUPABASE_URL` or `NEXT_PUBLIC_SUPABASE_ANON_KEY` are missing or match production values. |
| **[frontend/next.config.mjs](file:///d:/AGENTGUARD/frontend/next.config.mjs#L1-L39)** | Production and local dev configs load without regression. | Enforces the identical staging/preview isolation check at Next.js build config evaluation time, additionally rejecting `agentguard-backend.onrender.com` in `NEXT_PUBLIC_API_URL` during staging builds. |

### 2.3 Task 3 — Readiness & Health Endpoint Review ([main.py](file:///d:/AGENTGUARD/backend/main.py), [system.py](file:///d:/AGENTGUARD/backend/routers/system.py), [rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py))

All health endpoints were audited without breaking existing Render health-check semantics:

| Endpoint | Auth Required | What It Actually Verifies | Intended Role / Staging Finding |
|:---|:---|:---|:---|
| `GET /`, `/health`, `/api/health`, `/api/v1/health` ([main.py#L122-L134](file:///d:/AGENTGUARD/backend/main.py#L122-L134)) | No | Static process boot metadata (`platform`, `status="RUNNING"`, `commit_sha`). No DB/Redis checks. | Root ping only. |
| `GET /health/live`, `/health/liveness`, `/api/*/health/live` ([main.py#L136-L149](file:///d:/AGENTGUARD/backend/main.py#L136-L149)) | No | FastAPI event loop responsiveness (`status="ALIVE"`, `process="RUNNING"`). | Container process liveness probe. |
| `GET /health/ready`, `/health/readiness`, `/api/*/health/ready` ([main.py#L151-L177](file:///d:/AGENTGUARD/backend/main.py#L151-L177)) | No | PostgreSQL query `SELECT 1;` ONLY (200 `READY` / 503 `NOT_READY`). **Preserved intentionally** because general APIs fail open during transient Redis outages; failing LB readiness on Redis outage would break fail-open availability. | Render load-balancer readiness probe (`healthCheckPath: /health/ready`). Does NOT verify Redis/Celery. |
| `GET /api/system/health` ([system.py#L27-L157](file:///d:/AGENTGUARD/backend/routers/system.py#L27-L157)) | `get_current_user` JWT/API Key | Live DB `SELECT 1` latency, Redis broker (`inspect_broker_health`), Celery workers (`inspect_worker_health`), WebSocket Redis pub/sub, Email/Storage config, and **newly added `"rate_limiter"` (`DistributedRateLimiter.get_health_status`)**. Note: `"scheduler"` infers from worker status rather than an independent Beat heartbeat check. | Deep operational subsystem telemetry (zero secrets leaked). |
| `GET /api/system/readiness` ([system.py#L160-L213](file:///d:/AGENTGUARD/backend/routers/system.py#L160-L213)) *(NEW)* | `get_current_user` JWT/API Key | Composite staging/ops infrastructure readiness gate evaluating PostgreSQL + Celery Redis Broker + RateLimiter Redis Engine + Celery Workers (`HTTP 200 READY` / `HTTP 503 NOT_READY`). | Allows staging smoke validation to deterministically gate on DB + Redis + Worker readiness without altering `/health/ready` LB semantics or leaking infrastructure state unauthenticated. |
| `GET /api/platform/system` & `/api/platform/health` ([platform.py#L852-L1201](file:///d:/AGENTGUARD/backend/routers/platform.py#L852-L1201)) | `SUPER_ADMIN` | DB latency, route count, `supabase_admin`/JWT presence, domain table queries, email status. Does not ping Redis. | Platform Admin UI dashboard checks. |

---

## 3. Automated Test & Verification Results

All tests ran locally after final edits using SQLite/in-memory and mocked cloud adapters (no cloud services provisioned, no migrations run):

| Verification Command / Scope | Count / Result | Key Verifications |
|:---|:---|:---|
| `pytest backend/tests/test_global_rate_limiting.py -v` | **40 passed** (`16.89s`) | Original 20 rate-limit tests + 8 ADV tests + 12 new pre-staging tests (`test_29`–`test_40`): `user_metadata` spoofing, DB authoritative lookup, cross-tenant quota isolation, unassigned bucket isolation, missing-`exp`/bad-ticket rejection, staging fallback blocks in `config`/`deps`/`supabase_admin`, fail-closed auth in staging without Redis, and `/api/system/readiness` + `/api/system/health` verification |
| `pytest backend/tests/test_authentication_and_otp_flows.py backend/tests/test_registration_consistency_scenarios.py backend/tests/test_phase1_auth_hardening.py backend/tests/test_websocket_auth.py backend/tests/test_iam_direct.py backend/tests/test_secret_rotation_and_session_invalidation.py -v` | **81 passed** (`30.16s`) | Zero authentication, OTP, Supabase registration consistency, WebSocket ticket, IAM, or key-rotation regressions |
| `pytest backend/tests/test_tenant_isolation_and_security_audit.py backend/tests/test_tenant_security_penetration.py backend/tests/test_runtime_security_invariants.py backend/tests/test_phase6f_production_hardening.py backend/tests/test_phase6d_infrastructure.py backend/tests/test_test_database_isolation.py -v` | **104 passed** (`58.39s`) | Zero multi-tenant isolation, runtime gate, production hardening, infrastructure, or test-DB-guard regressions |
| `npm --prefix frontend run lint` | **Passed** (0 warnings/errors) | Clean ESLint check after `supabase.ts` and `next.config.mjs` updates |
| `frontend/node_modules/.bin/tsc.cmd --noEmit -p frontend/tsconfig.json` | **Passed** (`TSC_EXIT:0`) | Zero TypeScript compilation errors |
| `node .../scratch/test_frontend_guard.mjs` | **5/5 checks passed** | Verified missing staging URL, production Supabase URL, and production API URL abort staging/preview `next.config.mjs`, while valid staging and explicit production configs pass cleanly |

---

## 4. Remaining Risks & Pre-Provisioning Notes

1. **Vercel Preview/Staging Env Flag**: Ensure Vercel staging deployments configure `NEXT_PUBLIC_APP_ENV=staging` (and Vercel preview deployments set `NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_ANON_KEY` cleanly) as documented in [AGENTGUARD_STAGING_ENVIRONMENT_VARIABLES.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_VARIABLES.md). Without those vars on a `preview` branch, the new fail-closed build guard will intentionally abort the Vercel build.
2. **`supabase_admin` `app_metadata` Sync**: As noted in [AGENTGUARD_PRE_STAGING_TENANT_IDENTITY_REMEDIATION.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_PRE_STAGING_TENANT_IDENTITY_REMEDIATION.md), FastAPI and `rate_limiter.py` resolve tenant identity authoritatively from `models.User`, whereas direct PostgREST queries rely on `app_metadata.org_id`.
3. **Live Cloud Validation Still Required**: Staging cloud resources (Supabase staging DB, Render Redis/API/Worker/Beat, Vercel staging) have **NOT yet been provisioned**; live Redis cluster TLS, Celery Beat ticks, and real PostgreSQL RLS policies remain to be verified during Phase 2 Checkpoints 1–8.

---

## 5. Final Verdict

### **VERDICT: READY FOR STAGING PREPARATION**

All pre-staging security remediations (Tasks 1–3) and regression checks (Task 4) are complete and verified (**225 backend tests passing**, frontend lint and build-guard checks passing). AGENTGUARD is cleared to resume Phase 2 Checkpoint 1 owner authorization and staging infrastructure preparation. **Staging has NOT been provisioned, and production readiness remains HELD.**
