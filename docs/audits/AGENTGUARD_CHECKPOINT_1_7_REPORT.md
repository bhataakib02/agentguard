# AGENTGUARD — Checkpoint 1.7: Staging Provisioning Readiness & Execution Gate Report

**Report ID**: `AG-CHK1_7-GATE-20261201`  
**Phase**: `Checkpoint 1.7 — Staging Provisioning Readiness & Execution Gate`  
**Audit Date**: `2026-12-01`  
**Repository Baseline**: Branch `main`, HEAD `1de9c47 [origin/main]` (+ 9 local Checkpoint 1.7 documentation changes: 5 modified tracked, 4 new untracked)

> [!CAUTION]
> ## Phase 8 Final Verdict: **`BLOCKED`**
>
> *(Among verdict options `READY FOR STAGING PROVISIONING`, `READY WITH CONDITIONS`, `BLOCKED`, `NOT READY`)*
>
> **Staging provisioning execution is currently `BLOCKED` by hard external & governance gates** (`RSK-01` Supabase Free-tier 2/2 active project quota; `RSK-02` owner authorization to commit/push local changes and provision paid Render `starter` / Vercel resources; external sandbox credentials for Mailtrap/Stripe Test).
>
> **Codebase & Staging Spec Readiness (Pre-Gate)**: Application isolation guards (`backend/config.py`, `backend/core/deps.py`, `backend/core/supabase_admin.py`, `backend/ws_manager.py`, `backend/routers/billing.py`, `frontend/src/lib/staging-guard.mjs`) and corrected staging documentation are in place, alongside **4 newly surfaced non-staging-blocking code/frontend gaps** (`RSK-16` unmounted `TrustedHostMiddleware`, `RSK-17` absent app-level HTTP security headers, `RSK-18` env-ungated `/billing/simulate-payment`, `RSK-19` missing `/verify-email` Next.js page) tracked explicitly before production promotion.

---

## 1. Safety & Governance Attestation

| Governance Rule | Attestation (`2026-12-01`) |
| :--- | :--- |
| **External Cloud Resources Created?** | **NO** (`0` Supabase, Render, Vercel, Mailtrap, or Stripe resources created). |
| **Database Migrations Executed?** | **NO** (`0` Alembic migrations and `0` RLS SQL scripts executed). |
| **Production Accessed, Queried, or Modified?** | **NO** (Production Supabase `xjragvyzlailmtfwjfnm`, prod Render, and prod Vercel untouched). |
| **Existing Supabase Projects Paused/Deleted/Modified?** | **NO** (`AgentGuard` and `Dubiqo Website` left untouched). |
| **Git Commits or Pushes Performed?** | **NO** (`git status -s` shows only 5 modified docs + 4 untracked Checkpoint 1.7 docs uncommitted locally; prior commits `afb329f` and `1de9c47` remain intact). |
| **Application or Production Config Modified in Checkpoint 1.7?** | **NO** (Only deployment/security/audit documentation was updated or created). |
| **Secrets Exposed or Stored in Reports?** | **NO** (Zero plaintext API keys, passwords, JWTs, or signing secrets read from `.env` or recorded). |

---

## 2. Deliverable Inventory (Phase 7)

All Checkpoint 1.7 outputs were produced by updating canonical docs in place (fixing stale contradictions without duplication) and creating the four missing execution-gate artifacts:

| Deliverable | Action | Path |
| :--- | :--- | :--- |
| **Checkpoint 1.7 Execution Gate Report** | Created | [AGENTGUARD_CHECKPOINT_1_7_REPORT.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_CHECKPOINT_1_7_REPORT.md) |
| **Staging Provisioning Checklist (Steps 1–12)** | Updated in-place | [AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md) |
| **Environment Isolation Matrix** | Created | [AGENTGUARD_STAGING_ENVIRONMENT_ISOLATION_MATRIX.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_ISOLATION_MATRIX.md) |
| **Staging DB Validation Checklist & Execution Test Matrix** | Created | [AGENTGUARD_STAGING_EXECUTION_MATRIX.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_EXECUTION_MATRIX.md) |
| **Staging Blocker & Risk Register (`RSK-01`..`RSK-21`)** | Created | [AGENTGUARD_STAGING_BLOCKER_AND_RISK_REGISTER.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_STAGING_BLOCKER_AND_RISK_REGISTER.md) |
| **Consistency Repairs Across Existing Staging Docs** | Updated in-place | [AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md), [AGENTGUARD_STAGING_INFRASTRUCTURE_PLAN.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_INFRASTRUCTURE_PLAN.md), [AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md), [AGENTGUARD_STAGING_SECURITY_VALIDATION_PLAN.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_SECURITY_VALIDATION_PLAN.md) |

---

## 3. Phase 1 — Repository Readiness Audit Findings

### 3.1 Git Working Tree Inspection
- Local branch: `main` at `1de9c47 [origin/main]` (`afb329f` committed Checkpoint 1/1.5 runtime fixes, `render.staging.yaml`, and `staging-guard.mjs`; `1de9c47` committed Checkpoint 1.6 `test_iam_direct.py`, `NOBYPASSRLS` spec, and Checkpoint 1.6 doc updates).
- Current working tree (`git status -s`) contains **only** the `9` Checkpoint 1.7 documentation files (`5` modified existing staging docs + `4` new Checkpoint 1.7 deliverables) — zero application files modified and zero Git commits/pushes executed.
- **No CI/CD Workflows**: `.github/` does not exist; test verification and migrations remain manually orchestrated.

### 3.2 Concrete Configuration, Blueprint & Documentation Issues Found
1. **Runbook / Checklist Connection String Crash (`RSK-20` — Fixed in Docs)**:
   - Prior deployment docs instructed setting `DATABASE_URL=...?pgbouncer=true` on Supavisor port `6543`.
   - Empirically verified offline: `psycopg2.extensions.parse_dsn('...?pgbouncer=true')` raises **`psycopg2.ProgrammingError: invalid dsn: invalid URI query parameter: "pgbouncer"`**. Moreover, `backend/database.py:9` passes `connect_args={"options": "-c search_path=public,extensions"}`, requiring Supabase **Session Pooler (`port 5432`)** or Direct `5432` with `?sslmode=require` (no `?pgbouncer=true`). Fixed in both [AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md) and [AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md).
2. **`TrustedHostMiddleware` Defined in Config Only, Not Mounted (`RSK-16`)**:
   - `backend/config.py:116-175` configures and validates `TRUSTED_HOSTS` in staging (and `frontend/src/app/security/page.tsx:177` references `TrustedHostMiddleware`), **but [main.py](file:///d:/AGENTGUARD/backend/main.py#L76-L91) mounts only `RateLimitingMiddleware` and `CORSMiddleware`**. Runtime HTTP `Host` header enforcement is absent at the FastAPI middleware layer.
3. **Absent Explicit HTTP Security Response Headers (`RSK-17`)**:
   - Static search across `backend/`, `frontend/`, `vercel.json`, `render.yaml`, and `render.staging.yaml` found **zero** explicit `Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, or `Strict-Transport-Security` header configurations (relies on platform edge defaults).
4. **Environment-Ungated Billing Simulation Endpoint (`RSK-18`)**:
   - `POST /api/billing/simulate-payment` (`backend/routers/billing.py:385-412`) lets any org `ADMIN` (`require_admin`) self-upgrade their plan and renew `License` by 30 days regardless of `ENVIRONMENT`, and fallback checkout URL (`billing.py:152`) hardcodes `https://app.agentguard.dev/...`. Acceptable for isolated staging QA; **mandatory fix before production commercial billing**.
5. **Missing Frontend `/verify-email` Route (`RSK-19`)**:
   - [profile/page.tsx](file:///d:/AGENTGUARD/frontend/src/app/(app)/profile/page.tsx#L165) and `settings/page.tsx:177` direct Supabase verification links to `${getSiteUrl()}/verify-email` (also listed in [middleware.ts](file:///d:/AGENTGUARD/frontend/src/middleware.ts#L11)), **but no `verify-email/page.tsx` route exists in `frontend/src/app/`** (redirects to `/verify-email` will 404).
6. **`render.staging.yaml` Advisory Items (`RSK-21`)**:
   - Blueprint intentionally sets `ALLOW_LOCAL_LOGIN="true"` (safe against Supabase users per `auth.py:1120`) and `EMAIL_PROVIDER=MOCK` (process-local memory, never logs OTPs — contradictory doc claim fixed in `AGENTGUARD_STAGING_INFRASTRUCTURE_PLAN.md`), sets `BILLING_WEBHOOK_VERIFICATION_MANDATORY="true"` (webhooks fail closed `500` cleanly), omits optional explicit env keys (`AGENTGUARD_ALLOW_LOCAL_TOOLS`, `AGENTGUARD_ALLOW_LOCAL_SANDBOX`, `CORS_ORIGIN_REGEX`, `AGENTGUARD_PASSPORT_PRIVATE_KEY`, `STRIPE_*`, `RAZORPAY_*`), and declares unused static env keys `PROJECT_NAME` / `API_V1_STR`.
   - `passport_service.py:39-43` parses 64-hex/base64 32-byte seeds rather than OpenSSL PEM (corrected in Checklist).
   - Updated stale `/health/ready` (`"redis": "CONNECTED"` claim -> `/health/ready` is DB-only; Redis/Worker checks live on `/api/system/readiness`), singular `/api/billing/webhook/{stripe,razorpay}` routes, `10-minute` OTP expiry, `17/17` RLS tests, and `51` RLS tables across existing docs.

---

## 4. Phase 2, 3, 4, 5 & 6 Cross-Reference Summary

- **Phase 2 — Environment Isolation Matrix**: See [AGENTGUARD_STAGING_ENVIRONMENT_ISOLATION_MATRIX.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_ISOLATION_MATRIX.md) covering all 12 production-vs-staging boundaries, code fail-closed guards, and `BLOCKED` live dashboard checks.
- **Phase 3 — Supabase 2/2 Quota Blocker**: Detailed options (`Pro/PAYG upgrade` vs `pause Dubiqo Website` vs `dedicated separate Supabase org`) and consequences in [AGENTGUARD_STAGING_BLOCKER_AND_RISK_REGISTER.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_STAGING_BLOCKER_AND_RISK_REGISTER.md).
- **Phase 4 — Database Security Preparation**: Detailed 15-point live Postgres validation checklist (`rolsuper`, `rolbypassrls`, table ownership, `51` RLS-enabled vs `0` `FORCE RLS`, PostgREST `authenticated`/`anon`, SQLAlchemy `postgres` bypass boundary vs FastAPI ORM isolation, Celery workers, auth/OTP, `audit_logs`, and rollback caveats) in [AGENTGUARD_STAGING_EXECUTION_MATRIX.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_EXECUTION_MATRIX.md). Note explicitly: **PostgreSQL RLS does NOT enforce tenant isolation on current FastAPI backend SQLAlchemy queries under `postgres` / `BYPASSRLS`**; future role hardening requires implementing [AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md).
- **Phase 5 — Exact 12-Step Provisioning Guide**: Updated across all 12 components with resources, config, non-secret secret names, health checks, rollback steps, and isolation checks in [AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md).
- **Phase 6 — Staging Security Test Execution Matrix**: All 23 security & infra domains classified into `Locally Verified`, `Requires Staging Infrastructure`, `Requires Manual Owner Approval`, and `Blocked` in [AGENTGUARD_STAGING_EXECUTION_MATRIX.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_EXECUTION_MATRIX.md).

---

## 5. Exact Post-Edit Verification Results

Executed cleanly after all documentation edits on `2026-12-01` (exact outputs observed directly; **0** live Postgres and **0** live Redis checks executed):

| Suite / Check | Environment / Mode | Result | Notes |
| :--- | :--- | :--- | :--- |
| **Backend 22-File Security & Staging Regression (`pytest`)** | SQLite (`test_agentguard_global.db` + temp), mocked HTTP/Billing/Email, in-memory/mock Redis, Alembic + static RLS SQL | **321 passed, 17 skipped** (`exit 0`, `338` items collected) | Includes `test_iam_direct.py` (`4/4`), `test_checkpoint_1_5_staging_remediation.py` (`9/9` doc/CORS/billing/RLS SQL parity), `test_global_rate_limiting.py` (`40/40`), `test_websocket_auth.py` (`14/14`), `test_alembic_baseline_reconciliation.py` (`18/18`), `test_p0_phase1_remediation.py` (`29/29`), auth/OTP/tenant isolation suites. **`test_postgresql_rls_validation.py` skipped `17/17`** (`POSTGRES_TEST_URL` unset). |
| **Frontend `npx tsc --noEmit`** | TypeScript strict typecheck | **Passed (`exit 0`)** | Verified clean compilation across frontend TS/TSX & `staging-guard.d.ts`. |
| **Frontend `npm run lint`** | ESLint (`next lint`) | **Passed (`exit 0`)** | Zero warnings or errors. |
| **Frontend `node --test tests/staging-guard.test.mjs`** | Node.js test runner + `next.config.mjs` subprocesses | **7 passed, 0 failed** | Verifies build & client isolation failures cleanly. |

---

## 6. Exact Remaining Blockers & Owner Decisions Needed Next

Before any cloud command or deployment step may start, the owner must explicitly decide and authorize:

1. **Resolve Supabase 2/2 Quota (`RSK-01`)**: Choose between (A) upgrading org `mnyhhcqzrdvvwoahenrs` to Supabase Pro/PAYG, (B) manually pausing `Dubiqo Website` (`xgpyzoanflwntbihembt`), or (C) designating a separate Supabase staging organization.
2. **Authorize Staging Branch, Paid Cloud Tiers & Optional Doc Commit (`RSK-02`)**: Review the `9` local Checkpoint 1.7 doc changes, authorize creating/pushing a `staging` branch (or deploying from `main`), approve paid Render `starter` tiers (`agentguard-staging-{redis,backend,worker,beat}`), and specify Vercel topology (dedicated `agentguard-staging` project vs Preview deployment) + owner CLI/dashboard auth.
3. **Decide Sandbox Credentials & Timing for Code Gaps**:
   - Supply staging-only Mailtrap SMTP and/or Stripe/Razorpay test keys (`sk_test_`/`whsec_test_`), or begin Checkpoint 2 with `EMAIL_PROVIDER=MOCK` + fail-closed webhooks (`500` until test keys added).
   - Confirm whether `RSK-16` (`TrustedHostMiddleware` in `main.py`), `RSK-17` (security headers), `RSK-18` (gating `/billing/simulate-payment`), and `RSK-19` (`/verify-email` route) wait until post-staging hardening PRs or should be fixed on `staging` before QA sign-off.
