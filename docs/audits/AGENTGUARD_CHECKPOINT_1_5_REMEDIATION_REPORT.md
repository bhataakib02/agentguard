# AGENTGUARD — Checkpoint 1.5: Staging Security and Configuration Remediation Report

**Report ID**: `AG-CHK1_5-REMEDIATION-20261201`  
**Phase**: `Checkpoint 1.5 — Pre-Provisioning Application & Configuration Remediation`  
**Audit Date**: `2026-12-01`  
**Source Baseline**: `docs/audits/AGENTGUARD_CHECKPOINT_1_PREFLIGHT_REPORT.md`  
**Repository State**: Branch `main`, HEAD `2d74e28` + uncommitted pre-staging & Checkpoint 1.5 fixes

## Final Verdict

> ### **VERDICT: `READY FOR STAGING PROVISIONING WITH CONDITIONS`**

All confirmed application-level staging security and configuration weaknesses identified in Checkpoint 1 (`RSK-03`, `RSK-04`, `RSK-05`, `RSK-06`, `RSK-07`, `RSK-13`) plus newly audited RLS/webhook edge cases have been remediated and verified in offline tests. **Staging provisioning still carries external infrastructure conditions** — resolving Supabase Free-tier 2-project quota (`RSK-01`), authorizing Git commit/push or manual dashboard mirroring (`RSK-02`), and executing real cloud PostgreSQL RLS and real Render Redis verification during Checkpoint 2.

---

## 1. Summary Answers to Required Governance Questions

1. **Did the proposed PostgreSQL RLS migration change?**
   - **Yes (proposed SQL updated, NOT executed)**. `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql` was strengthened to:
     - Lock down `public.alembic_version` (`ENABLE ROW LEVEL SECURITY`, `service_role_all`, and `REVOKE ALL ON public.alembic_version FROM anon, authenticated;` after the global `GRANT`).
     - Validate non-null `provenance_events.delegated_agent_id` tenant ownership symmetrically alongside `agent_id`.
     - Explicitly document why `ENABLE ROW LEVEL SECURITY` (without blind `FORCE ROW LEVEL SECURITY`) is intentional.
   - `2` new PostgreSQL RLS tests (`test_16_alembic_version_inaccessible_to_client_roles`, `test_17_provenance_events_cross_tenant_delegation_rejected`) were added to `backend/tests/test_postgresql_rls_validation.py`, and static SQL checks were added to `backend/tests/test_checkpoint_1_5_staging_remediation.py`.
2. **Did production behavior change?**
   - **Production environment defaults remain unchanged** (`CORS_ORIGINS`, `CORS_ORIGIN_REGEX = None`, `TRUSTED_HOSTS`, `ALLOW_LOCAL_LOGIN = False`, `AUTO_BOOTSTRAP_DB = False`, and existing production Supabase URL/key config paths were preserved without regression).
   - **Targeted shared security hardening** that also strengthens production webhook/WS paths safely:
     - `backend/routers/billing.py` now checks Stripe signature replay timestamp tolerance (`abs(now - t) <= 300s` default via `STRIPE_WEBHOOK_TOLERANCE_SECONDS`) after HMAC verification, supports multi-`v1` signature rotation headers, and removes the `.limit(50)` audit-history cutoff in `_is_event_already_processed`.
     - `backend/ws_manager.py` adds transient Redis client reconnection reset, sub-second `exact_exp` check in `consume_ticket`, and clean non-string ticket guards; `backend/routers/auth.py` `/ws-ticket` error detail preserves `"Distributed session storage unavailable in production environment"` for production while reporting `"staging"` in staging.
3. **Does real infrastructure testing remain outstanding?**
   - **Yes**. Zero cloud resources were provisioned and zero migrations executed. Real cloud Supabase PostgreSQL (17 RLS tests in `test_postgresql_rls_validation.py`), real Render KeyValue Redis (`R1`–`R9` SLA/failover/Celery/WS ticket checks), and live 25-point end-to-end verification remain **outstanding until Checkpoint 2**.

---

## 2. Finding-by-Finding Remediation Matrix

### Finding `CHK1.5-01` (Checkpoint 1 `RSK-07`) — WebSocket Staging Fail-Closed Behavior
- **Original Issue**: `WebSocketTicketManager._is_production()` in `backend/ws_manager.py` enforced Redis-backed fail-closed ticket issuance/redemption only when `ENVIRONMENT == "production"`, allowing `staging` to fall back silently to in-memory `_active_tickets` when Redis was missing or failing. `auth.py` also hardcoded `"in production"` in the `503` response detail.
- **Root Cause**: `ws_manager.py` checked `env == "production"` rather than strict cloud parity `env in ("production", "staging")`, and cached failed Redis connections indefinitely without resetting on transient errors or enforcing sub-second `exact_exp` for sub-1s ticket TTLs.
- **Files Modified**:
  - `backend/ws_manager.py`
  - `backend/routers/auth.py`
  - `backend/tests/test_websocket_auth.py`
- **Fix Implemented**:
  - Replaced strict cloud gating with `_is_strict_cloud()` (`env in ("production", "staging")`) across both `issue_ticket()` and `consume_ticket()`.
  - When Redis is unavailable (`None`) or throws/times out (`TimeoutError`, etc.) in `staging` or `production`, `issue_ticket()` raises `RuntimeError` (HTTP `503` at `/api/auth/ws-ticket`), and `consume_ticket()` fails closed (`None`, closing `/ws` with code `1008`) without consulting `_active_tickets`.
  - Added `_reset_transient_redis()` for non-injected Redis failures, multi-type guard on malformed tokens, and float `exact_exp` expiry check while keeping `_is_production()` intact and preserving controlled local memory fallback in `development`/`testing`.
- **Tests Added (`backend/tests/test_websocket_auth.py`)**:
  - `test_11_staging_fails_closed_when_redis_unavailable`
  - `test_12_staging_fails_closed_when_redis_times_out`
  - `test_13_staging_valid_malformed_expired_and_replayed_tickets`
  - `test_14_development_controlled_fallback_behavior`
- **Test Results**: `14/14` passed in `tests/test_websocket_auth.py` (using in-memory / mock Redis & timeout adapters; real Redis pending Checkpoint 2).
- **Remaining Limitations**: Live Render KeyValue Redis `rediss://` / internal `redis://` concurrency & failover behavior is not yet verified against a real Redis server.

---

### Finding `CHK1.5-02` (Checkpoint 1 `RSK-08`, `RSK-09`, `RSK-11`) — PostgreSQL RLS Migration Review & Hardening
- **Original Issue**: Proposed RLS SQL needed architectural verification of table ownership, `postgres`/`service_role` `BYPASSRLS`, `FORCE ROW LEVEL SECURITY` safety, non-`org_id` table coverage, machine identity handling, and potential PostgREST grant gaps.
- **Root Cause & Architectural Investigation Findings**:
  1. **Ownership & Role**: Alembic (`alembic upgrade head`) creates all 50 tables + `alembic_version` under Supabase role `postgres`, which is the same role FastAPI and Celery use via `DATABASE_URL`. Both `postgres` and Supabase `service_role` hold `BYPASSRLS` in PostgreSQL.
  2. **Applicability to Backend Connection (Architectural Limitation)**: Because FastAPI connects as `postgres` (`BYPASSRLS`) without switching roles (`SET LOCAL ROLE`) or setting transaction GUCs (`app.current_org_id`), **PostgreSQL RLS policies do NOT apply to backend SQLAlchemy queries**. Backend tenant isolation relies on FastAPI auth dependencies (`get_current_user`, `get_authenticated_entity`) and explicit org filters, while PostgreSQL RLS enforces defense-in-depth for direct PostgREST (`anon`/`authenticated`) access and role-scoped DB connections. Furthermore, `supabase_admin.py` does not write `app_metadata.org_id`, so PostgREST `authenticated` tokens fail closed (`current_org_id() = NULL`).
  3. **Why `FORCE ROW LEVEL SECURITY` Is Unsafe / Unnecessary**: Even with `FORCE ROW LEVEL SECURITY`, PostgreSQL roles holding `BYPASSRLS` (`postgres`/`service_role`) still bypass RLS. On any non-`BYPASSRLS` table owner, blindly enabling `FORCE ROW LEVEL SECURITY` would break Alembic inspection, `ensure_canonical_plans()`, `main.py` lifespan startup user counts, pre-auth OTP (`otp_challenges`), session lookups (`sessions`), billing webhooks, and cross-tenant Celery retention tasks unless the backend were refactored to dual DB roles (`agentguard_migrator` + `agentguard_app` `NOBYPASSRLS`) with per-request GUC transaction setup.
  4. **Concrete Policy Gaps Found in `20261125010000_idempotent_defense_in_depth_rls.sql`**:
     - `GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO authenticated;` granted `authenticated` direct read/write access to `public.alembic_version` without RLS.
     - `provenance_events` checked only `agent_id` ownership and omitted ownership verification for nullable `delegated_agent_id`.
- **Files Modified**:
  - `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`
  - `backend/tests/test_postgresql_rls_validation.py`
  - `backend/tests/test_checkpoint_1_5_staging_remediation.py`
- **Fix Implemented**:
  - Locked `public.alembic_version` (`ENABLE ROW LEVEL SECURITY`, `service_role_all`, and `REVOKE ALL ON public.alembic_version FROM anon, authenticated;` placed *after* the broad `GRANT` statement).
  - Separated `provenance_events` into an explicit policy checking BOTH `agent_id` and (`delegated_agent_id IS NULL OR EXISTS (...)`) against `current_org_id()` / `is_super_admin()`.
  - Documented table ownership, `BYPASSRLS`, and non-`FORCE` rationale inside the migration header comments.
- **Tests Added**:
  - `test_16_alembic_version_inaccessible_to_client_roles` & `test_17_provenance_events_cross_tenant_delegation_rejected` in `backend/tests/test_postgresql_rls_validation.py`.
  - Static SQL test `test_01_static_rls_sql_covers_all_50_tables_alembic_version_and_provenance` in `backend/tests/test_checkpoint_1_5_staging_remediation.py`.
- **Test Results**: Static SQL verification passed (`1/1`); live PostgreSQL suite `tests/test_postgresql_rls_validation.py` skipped `17/17` because no `POSTGRES_TEST_URL` instance is provisioned.
- **Remaining Limitations**: Live Supabase PostgreSQL execution of the updated RLS SQL (including `notifications` `auth.uid()` evaluation under `authenticated`) remains unverified until Checkpoint 1E.

---

### Finding `CHK1.5-03` (Checkpoint 1 `RSK-03`) — Billing Webhook Verification & Replay Protection
- **Original Issue**: `backend/routers/billing.py` enforced mandatory webhook signature verification only in `"production"`, allowing unauthenticated webhook mutations in `"staging"` when secrets or `BILLING_WEBHOOK_VERIFICATION_MANDATORY` were omitted. Additionally, Stripe `t=` header timestamps were extracted without replay expiration validation, and `_is_event_already_processed` scanned only `.limit(50)` audit entries.
- **Root Cause**: `is_production` gated strict mode on `== "production"` only; no timestamp tolerance check existed; `AuditLog` idempotency lookup truncated at 50 rows; `render.staging.yaml` omitted `BILLING_WEBHOOK_VERIFICATION_MANDATORY`.
- **Files Modified**:
  - `backend/routers/billing.py`
  - `render.staging.yaml`
  - `docs/deployment/AGENTGUARD_STAGING_ENVIRONMENT_VARIABLES.md`
  - `backend/tests/test_checkpoint_1_5_staging_remediation.py`
- **Fix Implemented**:
  - Extracted shared `_is_billing_verification_mandatory`, `_verify_stripe_signature`, and `_verify_razorpay_signature` helpers requiring mandatory signature checks whenever `ENVIRONMENT in ("production", "staging")`, when a webhook secret is configured, or when `BILLING_WEBHOOK_VERIFICATION_MANDATORY=true`.
  - After HMAC verification (preserving constant-time comparison and `"Invalid Stripe webhook signature"` error contracts), enforced numeric `t=` parsing and 300s timestamp replay tolerance (`STRIPE_WEBHOOK_TOLERANCE_SECONDS`) plus multi-`v1` signature rotation support.
  - Removed the `.limit(50)` cap in `_is_event_already_processed` so historical `event_id` replays remain idempotent without mutating licenses or recording duplicate `LICENSE_PROVISIONED` audits.
  - Added `BILLING_WEBHOOK_VERIFICATION_MANDATORY: "true"` to `render.staging.yaml`.
- **Tests Added (`TestCheckpoint15BillingWebhooks`)**:
  - `test_01_staging_requires_webhook_secrets_even_without_flag`
  - `test_02_staging_stripe_rejects_expired_and_future_timestamps_without_mutation`
  - `test_03_staging_stripe_and_razorpay_valid_signature_and_deep_replay_protection`
- **Test Results**: `3/3` new billing tests + `6/6` `test_billing_suite.py` + `29/29` `test_p0_phase1_remediation.py` passed (SQLite + local mock payloads).
- **Remaining Limitations**: Tested with mocked HTTP payloads against SQLite; live Stripe/Razorpay sandbox webhook delivery and Redis/worker async interactions remain unverified live.

---

### Finding `CHK1.5-04` (Checkpoint 1 `RSK-04`, `RSK-13`) — CORS, Trusted Hosts & Frontend Staging Isolation
- **Original Issue**:
  1. `backend/config.py` defaulted staging `CORS_ORIGIN_REGEX` to `^https://([a-zA-Z0-9_-]+\.)?vercel\.app$` (admitting production and arbitrary Vercel apps) and included `http://localhost:3000` / `http://127.0.0.1:3000` in default staging `CORS_ORIGINS`, without rejecting wildcard `*` or production domains if misconfigured in staging.
  2. `frontend/src/app/layout.tsx:5` defaulted `metadataBase` to `"https://agentguard-beta-ten.vercel.app"` if `NEXT_PUBLIC_SITE_URL` was omitted, and `frontend/next.config.mjs` / `src/lib/supabase.ts` / `src/lib/api.ts` did not reject missing `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL`, `NEXT_PUBLIC_SITE_URL`, or production backend alias `agentguard-spfg.onrender.com`, nor pass explicit environment-aware `emailRedirectTo` in Supabase `resend` calls.
- **Root Cause**: Backend regex/origin fallbacks only gated strict `None` on `is_prod` rather than `is_strict_cloud`; frontend lacked centralized build + client staging validation across API, WS, and Site URLs.
- **Files Modified**:
  - `backend/config.py`
  - `frontend/src/lib/staging-guard.mjs` (new)
  - `frontend/src/lib/staging-guard.d.ts` (new)
  - `frontend/next.config.mjs`
  - `frontend/src/lib/supabase.ts`
  - `frontend/src/lib/api.ts`
  - `frontend/src/app/layout.tsx`
  - `frontend/src/app/(app)/profile/page.tsx`
  - `frontend/src/app/(app)/settings/page.tsx`
  - `frontend/src/app/(app)/activity/page.tsx`
  - `frontend/src/app/(app)/reports/page.tsx`
  - `frontend/src/app/(app)/reports/history/page.tsx`
  - `frontend/src/app/platform/page.tsx`
  - `frontend/src/app/platform/reports/page.tsx`
  - `frontend/tests/staging-guard.test.mjs` (new)
  - `backend/tests/test_checkpoint_1_5_staging_remediation.py`
- **Fix Implemented**:
  - `backend/config.py`: `CORS_ORIGIN_REGEX` now defaults to `None` in both `production` and `staging` (`is_strict_cloud`); default staging `CORS_ORIGINS` restricts to `["https://agentguard-staging.vercel.app"]`; staging startup fails closed if `CORS_ORIGINS` contains `*` or production origins, if `CORS_ORIGIN_REGEX` matches forbidden/arbitrary Vercel/production origins, or if `TRUSTED_HOSTS` contains `*` or production hosts (`agentguard-backend.onrender.com`, `agentguard-spfg.onrender.com`, etc.).
  - `frontend/src/lib/staging-guard.mjs`: Shared ESM validator imported by `next.config.mjs` and TypeScript client/server modules (`supabase.ts`, `api.ts`, `layout.tsx`), failing closed (`[AgentGuard Staging Isolation Error]`) whenever staging/preview omits `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL`, or `NEXT_PUBLIC_SITE_URL`, or references production Supabase/backend/frontend domains.
  - Exported `getBaseApiUrl()`, `getWsUrl()`, and `getSiteUrl()` from `frontend/src/lib/api.ts`, replaced duplicated localhost fallbacks, and added explicit `emailRedirectTo: ${getSiteUrl()}/verify-email` on Supabase verification resends in `profile/page.tsx` & `settings/page.tsx`.
- **Tests Added**:
  - Backend: `TestCheckpoint15BackendCORSAndIsolation` (`4` tests in `test_checkpoint_1_5_staging_remediation.py`).
  - Frontend: `frontend/tests/staging-guard.test.mjs` (`7` Node tests including `next.config.mjs` isolated subprocess checks).
- **Test Results**: Backend CORS/isolation `4/4` passed; `tsc --noEmit` exit `0`; `npm run lint` zero warnings/errors; Node `staging-guard.test.mjs` `7/7` passed.
- **Remaining Limitations**: Verified via unit/FastAPI `TestClient` and Node build-config subprocesses; live Vercel build + Render browser CORS inspection still awaits Checkpoint 2.

---

### Finding `CHK1.5-05` (Checkpoint 1 `RSK-05`, `RSK-06`) — Alembic Revision & Dependency Consistency
- **Original Issue**: `backend/alembic/versions/0002_add_otp_challenges_table.py:16` defines `revision = '0002_add_otp_challenges'`, while staging runbooks instructed operators to expect `0002_add_otp_challenges_table`. `backend/requirements.txt` also omitted `alembic`, preventing containers built from `requirements.txt` from executing Alembic commands. Two Checkpoint 1 docs also mistyped the rollback SQL filename (`20261125010001_rollback_defense_in_depth_rls.sql` instead of `20261125010000_idempotent_defense_in_depth_rls_rollback.sql`).
- **Root Cause**: Filename (`0002_add_otp_challenges_table.py`) vs revision variable (`0002_add_otp_challenges`) divergence in documentation, plus omission of `alembic` from deployment dependency list.
- **Files Modified**:
  - `backend/requirements.txt` (added `alembic>=1.13.0`; dependency parity for operator shells, Render One-Off Jobs, and Docker containers while keeping migrations manual/CI-gated via `AUTO_BOOTSTRAP_DB=false`)
  - `docs/security/AGENTGUARD_STAGING_RLS_MIGRATION_RUNBOOK.md`
  - `docs/deployment/AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md`
  - `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md`
  - `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md`
  - `docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md`
  - `backend/tests/test_checkpoint_1_5_staging_remediation.py`
- **Fix Implemented**: Added `alembic>=1.13.0` to `backend/requirements.txt` without altering existing revision history (`0001_initial_canonical_schema` -> `0002_add_otp_challenges`), corrected runbook verification queries to expect `0002_add_otp_challenges`, and corrected the RLS rollback filename reference across all staging docs.
- **Tests Added**: `test_02_alembic_head_revision_and_requirements_parity` in `test_checkpoint_1_5_staging_remediation.py`.
- **Test Results**: Passed (`1/1`) alongside `test_alembic_baseline_reconciliation.py` (`18/18`).
- **Remaining Limitations**: Migrations were intentionally **not** executed against any live database.

---

## 3. Regression Verification Matrix (Post-Edit Observed Results)

All tests below executed **after** final code and documentation edits on `2026-12-01`:

| Suite / Command | Environment / Execution Mode | Result | Notes & Coverage |
| :--- | :--- | :--- | :--- |
| `tests/test_websocket_auth.py` | SQLite + in-memory / mock Redis & timeout adapters | **14 passed** | WS auth, single-use tickets, prod & staging fail-closed on missing/timeout Redis, expired/malformed/replayed tickets, dev mode |
| `tests/test_checkpoint_1_5_staging_remediation.py` | SQLite + mocked payloads + static SQL + FastAPI `TestClient` | **9 passed** | Billing staging mandatory signatures & replay, CORS/regex/hosts, static RLS SQL inspection, Alembic & runbook checks |
| `tests/test_billing_suite.py` | SQLite + sandbox mocks | **6 passed** | Checkout, simulate payment, webhooks in test env |
| `tests/test_p0_phase1_remediation.py` | SQLite + mocked HTTP/billing | **29 passed** | Execution gate token binding, P0 webhooks, tool credential hiding |
| `tests/test_global_rate_limiting.py` | SQLite + `MemorySlidingWindowEngine` / mock Redis + staging config tests | **40 passed** | AG-SEC-02 rate-limit rules, proxy anti-spoof, tenant identity, staging config fail-closed |
| `tests/test_test_database_isolation.py` | SQLite + URL target validation | **5 passed** | Test DB isolation guard |
| `tests/test_postgresql_rls_validation.py` | **PostgreSQL Required (Live DB)** | **17 skipped** | Correctly skipped (`POSTGRES_TEST_URL` unset; **0 actual PostgreSQL tests executed**) |
| `tests/test_authentication_and_otp_flows.py`, `test_phase1_auth_hardening.py` | SQLite + mocked email/Supabase | **51 passed** (`24 + 27`) | Registration, OTP, password login, session revocation |
| `tests/test_iam_role_matrix.py`, `test_phase5_enterprise_iam.py` | SQLite | **43 passed** (`4 + 39`) | RBAC roles, IAM policy boundaries |
| `tests/test_iam_direct.py` | Shared SQLite (`backend/test_agentguard_global.db`) | **4 failed** | **Non-regression pre-existing fixture defect**: hardcoded static emails (`bob_direct_test@enterprise.ai`, etc.) collide (`409 Conflict`) when `test_agentguard_global.db` persists across runs without cleanup |
| `tests/test_auth_suite.py` | Pytest collection | **0 collected** | File contains standalone script helpers rather than pytest test functions |
| `tests/test_tenant_isolation_and_security_audit.py`, `test_tenant_security_penetration.py`, `test_multitenant_saas_suite.py` | SQLite | **29 passed** (`11 + 11 + 7`) | API cross-tenant isolation & penetration checks |
| `tests/test_alembic_baseline_reconciliation.py` | SQLite + Alembic inspection | **18 passed** | Baseline reconciliation & schema parity checks |
| `tests/test_phase6d_infrastructure.py`, `test_phase6f_production_hardening.py` | SQLite + mocked Redis/Celery/Email | **64 passed** (`30 + 34`) | Health probes, SSRF webhook blocking, storage/email truthfulness |
| `tests/test_otp_brevo_delivery.py`, `test_otp_cleanup_and_reconciliation.py`, `test_otp_resend_delivery.py`, `test_registration_consistency_scenarios.py`, `test_secret_rotation_and_session_invalidation.py`, `test_production_readiness.py` | SQLite + mocked HTTP providers | **59 passed** | Brevo/Resend mock safety, OTP cleanup, registration rollback parity, key rotation, readiness |
| Frontend `npx tsc --noEmit` | TypeScript strict typecheck | **Passed (exit 0)** | All TS/TSX modules + `staging-guard.d.ts` |
| Frontend `npm run lint` | Next.js ESLint | **Passed (exit 0)** | Zero ESLint warnings or errors |
| Frontend `node --test tests/staging-guard.test.mjs` | Node.js v22 test runner + `next.config.mjs` subprocesses | **7 passed** | Positive/negative tests for Supabase, API, WS, and `NEXT_PUBLIC_SITE_URL` staging isolation |

---

## 4. Remaining Risks & Preconditions for Checkpoint 2

| Remaining Risk / Blocker | Classification | Impact | Next Action Required |
| :--- | :--- | :--- | :--- |
| **Supabase Free-Tier Quota (`mnyhhcqzrdvvwoahenrs`, 2/2 active)** | Infrastructure Blocker (`RSK-01`) | Blocks creating `AgentGuard-Staging` in `ap-southeast-1`. | Owner upgrades org, pauses `Dubiqo Website`, or selects alternate org. |
| **Uncommitted Local Changes & Zero CI Workflows** | Infrastructure Blocker (`RSK-02`) | Remote Render/Vercel builds lack Checkpoint 1/1.5 fixes & `render.staging.yaml` until pushed. | Owner commits/pushes to `staging` branch or configures cloud manually after review. |
| **Live PostgreSQL 50-Table + RLS Verification Unrun** | Unverified Infrastructure (`RSK-11`) | Updated `20261125010000_idempotent_defense_in_depth_rls.sql` (all 17 tests) not yet tested against Supabase Postgres 15/17. | Run Checkpoint 1D & 1E against `AgentGuard-Staging` DB. |
| **Live Render KeyValue Redis Behavior Unrun** | Unverified Infrastructure (`RSK-10`) | Lua rate-limit atomicity, real timeout/fail-closed 503 behavior, WS multi-instance tickets, and Celery Beat/Worker dispatch untested on real Redis. | Execute Real Redis Plan (`R1`–`R9`) during Checkpoint 1M. |
| **FastAPI Connects as `BYPASSRLS` (`postgres`)** | Architectural Design Limit (`RSK-08`) | RLS protects PostgREST/role-switched queries; backend ORM queries rely on FastAPI RBAC & org filters. | Maintain strict API cross-tenant regression suite; treat dual-role `NOBYPASSRLS` migration as optional future architectural hardening. |
| **`test_iam_direct.py` Shared-DB Static Email Collision** | Test Fixture Hygiene Issue | Returns `409 Conflict` whenever run more than once against persistent `test_agentguard_global.db`. | Future test hygiene cleanup: randomize emails in `test_iam_direct.py` (untouched here to avoid unrelated test refactoring). |
