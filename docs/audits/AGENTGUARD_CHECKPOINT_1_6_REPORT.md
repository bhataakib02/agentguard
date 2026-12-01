# AGENTGUARD — Checkpoint 1.6: Test Reliability and Database Security Architecture Review Report

**Report ID**: `AG-CHK1_6-REVIEW-20261201`  
**Phase**: `Checkpoint 1.6 — Test Repeatability & PostgreSQL RLS Architecture Review`  
**Audit Date**: `2026-12-01`  
**Companion Specifications**:
- `docs/security/AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md` (`AG-SEC-NOBYPASSRLS-01`)
- `docs/audits/AGENTGUARD_CHECKPOINT_1_5_REMEDIATION_REPORT.md`
- `docs/audits/AGENTGUARD_CHECKPOINT_1_PREFLIGHT_REPORT.md`

> [!IMPORTANT]
> ## Final Verdict: **`READY FOR STAGING PROVISIONING WITH CONDITIONS`**
>
> All Checkpoint 1.6 engineering objectives are complete:
> 1. **`backend/tests/test_iam_direct.py` repeatability defect is resolved and verified across consecutive runs** (`4/4` Run 1, `4/4` Run 2, `94/94` IAM + Tenant Isolation group, and `321 passed, 17 skipped` full Checkpoint 1.6 backend regression on persistent `test_agentguard_global.db`).
> 2. **Database role topology and the three active security boundaries are accurately analyzed and documented**, eliminating misleading documentation claims that PostgreSQL RLS currently governs FastAPI SQLAlchemy queries under `postgres` / `BYPASSRLS`.
> 3. **Future `NOBYPASSRLS` application-role architecture is formally specified** in `docs/security/AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md` (with cryptographic XID-bound GUC anti-spoofing and narrow `internal_auth.*` / `agentguard_maintenance` separation).
> 4. **Frontend static and staging-isolation guards pass cleanly** (`tsc --noEmit`, `next lint`, and `7/7` `staging-guard.test.mjs`).
>
> **Staging provisioning remains gated by explicit preconditions (`RSK-01`, `RSK-02`, live cloud Postgres RLS `17/17`, and live Render Redis `R1`–`R9`)** recorded in Section 7. Zero cloud resources were created, zero migrations executed, and zero production systems accessed.

---

## 1. Executive Answers to Checkpoint 1.6 Governance Questions

| Question | Verified Finding |
| :--- | :--- |
| **1. Why did `test_iam_direct.py` fail intermittently across runs, and is it fixed without hiding failures or deleting unrelated DB data?** | **Confirmed root cause & fixed.** `backend/conftest.py` intentionally reuses a persistent file-backed SQLite database (`backend/test_agentguard_global.db`) across pytest invocations, whereas `backend/tests/test_iam_direct.py` previously registered static hardcoded emails (`bob_direct_test@enterprise.ai`, `admin_security@enterprise.ai`, etc.) with zero cleanup—causing Run 1 to pass (`4/4`) and immediate Run 2 to fail (`4/4`, HTTP `409 Conflict`). Fixed via `isolated_iam_registrations` using `uuid.uuid4().hex[:8]` suffixes and scoped `try...finally` teardown deleting only test-owned `created_user_ids` / `created_org_ids` / `created_emails` (`Session`, `AuditLog`, `User`, `License`, `Organization`). Passed Run 1 (`4/4`), Run 2 (`4/4`), IAM+Tenant group (`94/94`), and full backend suite (`321 passed, 17 skipped`). |
| **2. Does PostgreSQL RLS currently enforce tenant isolation on FastAPI backend SQLAlchemy queries?** | **No (static codebase architecture conclusion; live `pg_roles` confirmation pending staging DB provisioning).** Static inspection confirms `backend/database.py` (`SessionLocal`/`get_db()`) and all 8 Celery modules in `backend/tasks/` never execute `SET LOCAL app.current_org_id`, `SET LOCAL app.is_super_admin`, or `SET LOCAL ROLE`, and register zero SQLAlchemy `after_begin` hooks. Because standard Supabase `DATABASE_URL` connects as `postgres` (expected schema owner with `rolbypassrls = true`), backend queries rely on FastAPI auth dependencies (`core/deps.py`), RBAC, and SQLAlchemy `org_id` filters—while PostgreSQL RLS in `20261125010000_idempotent_defense_in_depth_rls.sql` protects Supabase PostgREST (`anon` / `authenticated`) and role-switched connections. |
| **3. Are any application files weakened or production defaults altered in Checkpoint 1.6?** | **No.** Zero production application files, migrations, or environment defaults were weakened or refactored unnecessarily; edits were strictly confined to `backend/tests/test_iam_direct.py` plus security/staging architecture and audit documentation. |
| **4. Did any real PostgreSQL RLS or real Redis tests run yet?** | **No.** Local `POSTGRES_TEST_URL` is unset (`17/17` tests in `tests/test_postgresql_rls_validation.py` skipped), and no cloud Redis instance is provisioned yet (`tests/test_global_rate_limiting.py` and `tests/test_websocket_auth.py` ran against in-memory/mock Redis adapters). Live Postgres and Render KeyValue Redis checks are mandatory during Checkpoint 2 staging validation. |

---

## 2. Task 1 — `backend/tests/test_iam_direct.py` Repeatability Diagnosis & Fix

### 2.1 Root Cause & Reproduction (Observed Pre-Edit)
- **Before fix (`test_iam_direct.py`)**:
  - **Run 1** (clean state for those static emails): `4 passed in 5.47s`.
  - **Run 2** (immediate back-to-back run against persistent `backend/test_agentguard_global.db`): **`4 failed in 3.42s`**.
  - **Exact Failure Mode**: Registration endpoints returned HTTP `409 Conflict` with `{"detail":"An account with this email address already exists. Please log in."}` because `backend/conftest.py` keeps `backend/test_agentguard_global.db` persistent across test runs while `test_iam_direct.py` used static email strings with no teardown.

### 2.2 Implemented Remediation (`backend/tests/test_iam_direct.py`)
- Replaced static registration identities with the `isolated_iam_registrations` pytest fixture generating unique `uuid.uuid4().hex[:8]` suffixes per run.
- Added a clean `try...finally` teardown that deletes strictly `created_user_ids`, `created_org_ids`, and `created_emails` across `Session`, `AuditLog`, `User`, `License`, and `Organization` without deleting or truncating unrelated test records.
- Preserved all 4 security assertions without weakening any validation checks:
  1. `test_01_public_registration_forces_user_role`
  2. `test_02_super_admin_assignment_protection`
  3. `test_03_self_role_modification_protection`
  4. `test_04_organization_isolation`

### 2.3 Observed Repeatability Verification (Post-Edit)
| Run | Command / Scope | Result | Timing |
| :--- | :--- | :--- | :--- |
| **Consecutive Run 1** | `pytest tests/test_iam_direct.py` | **4 passed** (`0 failed`) | `13.79s` |
| **Consecutive Run 2** | `pytest tests/test_iam_direct.py` | **4 passed** (`0 failed`) | `10.74s` |
| **IAM + Tenant Group** | `test_iam_direct.py`, `test_iam_role_matrix.py`, `test_phase5_enterprise_iam.py`, `test_simulation_iam_alignment.py`, `test_tenant_isolation_and_security_audit.py`, `test_tenant_security_penetration.py`, `test_multitenant_saas_suite.py` | **94 passed** (`0 failed`) | `44.27s` |
| **Full Checkpoint 1.6 Suite (Run 3 on same DB)** | Included in 22-file regression (`task-1576`) | **4/4 passed** within `321 passed, 17 skipped` | `140.58s` |

---

## 3. Task 2 — Database & PostgreSQL RLS Architecture Audit

### 3.1 Session Lifecycle & Worker Execution Facts (Static Code Inspection)
- **FastAPI DB Sessions (`backend/database.py`)**: Uses `SessionLocal = sessionmaker(...)` and yields `db` via `get_db()`. Zero `SET LOCAL app.current_org_id`, `SET LOCAL app.is_super_admin`, `SET LOCAL ROLE`, or SQLAlchemy `after_begin` event listeners exist anywhere in runtime application code (`git grep` confirmed 0 occurrences).
- **Celery Workers (`backend/tasks/`)**: All 8 modules (`auth_tasks.py`, `escalation_tasks.py`, `notification_tasks.py`, `report_tasks.py`, `retention_tasks.py`, `sandbox_tasks.py`, `siem_tasks.py`, `webhook_tasks.py`) instantiate `SessionLocal()` directly and rely on Python-side ORM filtering. `retention_tasks.py` and `auth_tasks.py` intentionally operate cross-tenant when no `org_id_filter` is provided.
- **Pre-Authentication & Unbound Paths**:
  - `backend/services/otp_service.py`: Issues pre-auth 6-digit `secrets.randbelow` OTPs stored with HMAC-SHA256 hashes (`settings.SECRET_KEY`) and AES-256-GCM encrypted ephemeral credentials (`OTP_ENCRYPTION_KEY`/`SECRET_KEY`) before an authenticated session or org context exists.
  - `backend/routers/runtime.py` (`POST /runtime/auth`): Resolves agent credentials globally by `agent_code`/credential (`org_id` unknown pre-auth), writes `RUNTIME_AUTH_FAILED` audit with `org_id=None`, or binds `AgentRuntimeSession` & `RUNTIME_AUTHENTICATED` with `org_id=agent.org_id`.
- **PostgREST Metadata Alignment**: `backend/core/supabase_admin.py` does not write `app_metadata.org_id` into Supabase Auth users; combined with strict `app_metadata`-only extraction in `public.current_org_id()` (`docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`), direct PostgREST `authenticated` requests fail closed (`current_org_id() = NULL`) rather than trusting editable `user_metadata`.

### 3.2 Role Topology & Live Verification Boundary

> [!NOTE]
> **Static vs Live Verification Boundary**: Attributes marked *(Supabase default — verify live)* reflect documented Supabase PostgreSQL behavior and static SQL definitions in `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`. Actual live `pg_roles` / `pg_tables` confirmation **cannot occur until Checkpoint 2 provisioning creates `AgentGuard-Staging`**.

| Role | Usage Path | Owns Application Tables? | `BYPASSRLS` Status | RLS Enforced? |
| :--- | :--- | :--- | :--- | :--- |
| **`postgres`** | `DATABASE_URL` (FastAPI, Celery Worker/Beat, Alembic) | **Yes** *(created via `alembic upgrade head` — verify live)* | **Yes** *(Supabase default `rolbypassrls = true` — verify live via `pg_roles`)* | **No** (owner + `BYPASSRLS`, no GUC set) |
| **`service_role`** | Supabase Admin Auth / platform REST | No | **Yes** (Supabase managed) | **No** (`service_role_all` policies / `BYPASSRLS`) |
| **`authenticated` / `anon`** | Direct Supabase PostgREST Data API | No | **No** | **Yes** (via `20261125010000_idempotent_defense_in_depth_rls.sql`) |
| **`agentguard_app`** *(Proposed Future)* | Future runtime web/worker role (not yet implemented) | **No** (`NOSUPERUSER`) | **No (`NOBYPASSRLS`)** | **Yes** (with signed `bind_tenant_context()` + `internal_auth.*` RPCs) |

### 3.3 The Three Active Security Boundaries Today
1. **Boundary 1 — Direct Supabase PostgREST (`anon` / `authenticated`)**: Protected by PostgreSQL RLS (`51` public tables including locked-down `alembic_version`, `SECURITY INVOKER` `current_org_id()` reading strict `app_metadata`, and dual-agent `provenance_events` ownership validation) once `20261125010000_idempotent_defense_in_depth_rls.sql` is applied in Checkpoint 2.
2. **Boundary 2 — FastAPI & Celery Application Layer**: Enforced by FastAPI authentication dependencies (`core/deps.py`: `get_current_user`, `get_current_machine_agent`, `get_authenticated_entity` rejecting `ws_ticket` tokens), RBAC checks, and explicit SQLAlchemy `org_id` filters — **not** by PostgreSQL RLS under the current `postgres` connection.
3. **Boundary 3 — Future Role-Isolated `NOBYPASSRLS` Backend**: Architectural migration path documented in Section 4 below (`AG-SEC-NOBYPASSRLS-01`), separated intentionally from Checkpoint 2 provisioning to preserve low-risk staging rollout.

### 3.4 Router Endpoint Tenant-Enforcement Summary (`248` Endpoints Across `39` Routers)
Static scan of all `248` routes registered across `39` routers in `backend/routers/` plus targeted inspection (`core/deps.py`, `audit.py`, `webhooks.py`, `policies.py`, `decisions.py`, `telemetry.py`, `ai.py`, `runtime.py`, `billing.py`, `auth.py`) confirmed:
- **Tenant-Scoped Routes**: Resolve caller `org_id` from server-validated auth dependencies (`get_current_user`, `get_authenticated_entity`, `get_current_machine_agent`) and enforce explicit query filters / ownership checks (e.g., `_get_scoped_audit_query` in `audit.py`, `_check_webhook_tenant_access` in `webhooks.py`, `_check_policy_tenant_access` in `policies.py`, `decisions.py`, `telemetry.py`), overriding `target_org_id` or ignoring body/query `org_id` tampering unless caller holds `SUPER_ADMIN`.
- **Pre-Auth / Webhook / Health / Immutability Endpoints**: Intentionally operate outside authenticated tenant sessions (`auth.py`, `/runtime/auth`, `/billing/webhook/*` verifying HMAC + timestamp replay tolerance prior to tenant mutation, `/health*`, `audit.reject_audit_log_modification`).
- **Global Reference Catalog Routes**: Intentionally share reference catalog tables (`AiModel`, `ModelPricing`, payment gateway metadata) across tenants (`ai.py` `/models`, `/pricing`, `/select`; `telemetry.py` `/pricing`; `billing.py` `/gateways`). Note: as an existing catalog write scope observation (unchanged in Checkpoint 1.6), `POST /api/ai/models` (`backend/routers/ai.py:138`) checks `get_current_user` and `POST /api/telemetry/pricing` (`backend/routers/telemetry.py:566`) allows `ADMIN`/`SUPER_ADMIN`.

---

## 4. Task 3 — Future `NOBYPASSRLS` Role Architecture Design

Created standalone specification: **[AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md)** (`AG-SEC-NOBYPASSRLS-01`, **Specification Only — Not Implemented**). Key design invariants:
1. **Strict DDL vs Runtime Split**: Migrations run as `postgres`/`agentguard_migrator`; HTTP/WS/tenant Celery run as `agentguard_app` (`NOSUPERUSER`, `NOBYPASSRLS`, zero table ownership); system-wide cleanup/retention/escalation runs via `agentguard_maintenance` or narrow per-org task handoff.
2. **Anti-Spoofing Transaction Context (`bind_tenant_context`)**: Prevents raw `SET LOCAL app.current_org_id` or `SET LOCAL app.is_super_admin` forgery even on an active `agentguard_app` session by binding `pg_current_xact_id()`, timestamp/nonce, `org_id`, `is_super_admin`, and `actor_type`/`actor_id` with an `HMAC-SHA256` signature verified inside a private `internal_security` schema, while keeping `public.current_org_id()` and `public.is_super_admin()` as `SECURITY INVOKER` so PostgREST callers still route exclusively through `request.jwt.claims -> 'app_metadata'`.
3. **Narrow `internal_auth.*` `SECURITY DEFINER` RPCs**: Eliminates blanket `SELECT` across `users`, `sessions`, and `otp_challenges` during login, OTP, API key, WebSocket, and `/runtime/auth` lookups.
4. **Connection Pool Safety**: Mandatory transaction-local `is_local = true` parameters, `pool_reset_on_return="rollback"`, Supavisor transaction-mode compatibility notes, instant rollback toggle back to privileged pool URI, and `6` required live PostgreSQL verification tests before cutover.

---

## 5. Task 4 — Security & Staging Documentation Corrections

Audited and corrected overstated, stale, or inconsistent PostgreSQL RLS and migration claims across **8 documents**:

| Document | Corrections Applied |
| :--- | :--- |
| [POSTGRESQL_SECURITY_ARCHITECTURE.md](file:///d:/AGENTGUARD/docs/security/POSTGRESQL_SECURITY_ARCHITECTURE.md) | Updated Section 1 architecture flow to remove false claim of an active runtime SQLAlchemy `SET LOCAL` pool; clearly separated Layer 1 FastAPI filters vs `postgres`/`BYPASSRLS` pool vs Layer 2 PostgREST RLS; replaced stale Section 4 SQL (which referenced `user_metadata` and recursive `public.users` lookup) with the actual `SECURITY INVOKER` `CASE WHEN CURRENT_USER` SQL; marked Sections 5 & 6 (`@event.listens_for` / Celery `SET LOCAL`) explicitly as future `NOBYPASSRLS` design pattern not currently active. |
| [AGENTGUARD_STAGING_RLS_EXECUTION_PLAN.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_RLS_EXECUTION_PLAN.md) | Removed overstated claim that RLS prevents omitted FastAPI `org_id` filters or ORM SQLi under current `postgres` connection; updated table count (`51` when `alembic_version` exists), RLS test count (`17`), and clarified Supabase `postgres` `BYPASSRLS` defaults vs live `pg_roles` SQL verification. |
| [AGENTGUARD_STAGING_RLS_MIGRATION_RUNBOOK.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_RLS_MIGRATION_RUNBOOK.md) | Clarified Section 1 defense-layer boundary (`postgres` `BYPASSRLS` vs PostgREST RLS); updated expected RLS table count (`51`) and pytest count (`17`); fixed Step 4 troubleshooting table (removed stale database-profile fallback and misleading `service_role` credential advice). |
| [RLS_PRODUCTION_READINESS.md](file:///d:/AGENTGUARD/docs/security/RLS_PRODUCTION_READINESS.md) | Added explicit 3-boundary applicability banner (`PostgREST`, `FastAPI ORM`, and current `postgres` role bypassing RLS) and corrected row 6 JWT claim source to strict `app_metadata`. |
| [AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md](file:///d:/AGENTGUARD/docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md) | Synchronized `51` RLS-enabled table count, `17` PostgreSQL RLS tests, and `alembic>=1.13.0` dependency parity. |
| [AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md) | Synchronized `51` RLS table count, `17` RLS tests, and `alembic>=1.13.0` parity. |
| [AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md) | Synchronized `51` RLS table count and `17` RLS validation tests. |
| [AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md](file:///d:/AGENTGUARD/docs/deployment/AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md) | Synchronized `51` RLS table count, `17` RLS validation tests, and Checkpoint 1.5/1.6 parity. |

---

## 6. Task 5 — Post-Edit Full Verification Matrix

All checks below ran **after** every code, test, and documentation edit on `2026-12-01` (exact command exits and counts observed from tool outputs):

### 6.1 Backend Regression (`338` items collected across `22` files: **`321 passed, 17 skipped`**, `exit 0`, `140.58s`)

| Test Suite File | Execution Environment & Mode | Observed Result |
| :--- | :--- | :--- |
| `tests/test_iam_direct.py` | Persistent SQLite (`test_agentguard_global.db`) + scoped cleanup | **4 passed** (`0 failed`) |
| `tests/test_iam_role_matrix.py` | SQLite | **4 passed** |
| `tests/test_phase5_enterprise_iam.py` | SQLite | **39 passed** |
| `tests/test_simulation_iam_alignment.py` | SQLite | **18 passed** |
| `tests/test_authentication_and_otp_flows.py` | SQLite + mocked email/Supabase | **24 passed** |
| `tests/test_phase1_auth_hardening.py` | SQLite | **27 passed** |
| `tests/test_otp_brevo_delivery.py` | SQLite + mocked Brevo HTTP | **18 passed** |
| `tests/test_otp_cleanup_and_reconciliation.py` | SQLite + Celery task / mocked Supabase | **8 passed** |
| `tests/test_otp_resend_delivery.py` | SQLite + mocked Resend HTTP | **13 passed** |
| `tests/test_registration_consistency_scenarios.py` | SQLite + mocked Supabase | **10 passed** |
| `tests/test_secret_rotation_and_session_invalidation.py` | SQLite | **6 passed** |
| `tests/test_tenant_isolation_and_security_audit.py` | SQLite | **11 passed** |
| `tests/test_tenant_security_penetration.py` | SQLite | **11 passed** |
| `tests/test_multitenant_saas_suite.py` | SQLite | **7 passed** |
| `tests/test_websocket_auth.py` | SQLite + in-memory/mock Redis & timeout adapters | **14 passed** |
| `tests/test_billing_suite.py` | SQLite + sandbox mocks | **6 passed** |
| `tests/test_p0_phase1_remediation.py` | SQLite + mocked HTTP/billing | **29 passed** |
| `tests/test_checkpoint_1_5_staging_remediation.py` | SQLite + mocked billing + static RLS SQL + Alembic | **9 passed** |
| `tests/test_global_rate_limiting.py` | SQLite + `MemorySlidingWindowEngine`/mock Redis + staging config | **40 passed** |
| `tests/test_alembic_baseline_reconciliation.py` | SQLite + Alembic inspection | **18 passed** |
| `tests/test_test_database_isolation.py` | SQLite + DB target validation | **5 passed** |
| `tests/test_postgresql_rls_validation.py` | **Requires live PostgreSQL (`POSTGRES_TEST_URL` unset)** | **17 skipped (`0` live Postgres run)** |

### 6.2 Frontend Verification (Executed Cleanly in `frontend/`, `exit 0`)

| Command | Scope | Observed Result |
| :--- | :--- | :--- |
| `npx tsc --noEmit` | Full TypeScript typecheck (`staging-guard.d.ts`, `api.ts`, `supabase.ts`, pages) | **Passed (`exit 0`)** |
| `npm run lint` | `next lint` ESLint validation | **Passed (`exit 0`, zero warnings/errors)** |
| `node --test tests/staging-guard.test.mjs` | Staging isolation + `next.config.mjs` fail-closed subprocess tests | **7 passed (`0` failed, `0` skipped)** |

> [!WARNING]
> **Explicit Coverage Limits**:
> - **0 real PostgreSQL RLS tests executed locally** (`17 skipped` because `POSTGRES_TEST_URL` is unset).
> - **0 real Redis integration tests executed locally** (all Redis tests used in-memory/mock adapters).
> - **0 live Stripe/Razorpay webhooks, live Brevo/Resend SMTP/API sends, or live Supabase Auth emails executed.**

---

## 7. Remaining Preconditions for Checkpoint 2 (Cloud Staging Provisioning)

| Condition / Risk | Category | Required Action Before / During Checkpoint 2 |
| :--- | :--- | :--- |
| **`RSK-01`: Supabase Organization Project Quota (`2/2` active on Free tier)** | External Blocker | Owner resolves quota (upgrade org, pause `Dubiqo Website`, or use alternate org) so `AgentGuard-Staging` can be created in `ap-southeast-1`. |
| **`RSK-02`: Uncommitted Local Security & Staging Changes** | Repository Gate | Owner reviews and explicitly authorizes committing/pushing uncommitted work to a staging branch (or manually mirroring env/build state). |
| **Live Supabase PostgreSQL Role & RLS Verification** | Mandatory Cloud Gate | Run live SQL query `SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN ('postgres', 'service_role', 'authenticator', 'authenticated', 'anon');` and table-ownership check on `AgentGuard-Staging`, execute `alembic upgrade head` + `20261125010000_idempotent_defense_in_depth_rls.sql`, then run all **`17/17` tests in `test_postgresql_rls_validation.py`** against live staging PostgreSQL. |
| **Live Render KeyValue Redis Validation (`R1`–`R9`)** | Mandatory Cloud Gate | Verify TLS `rediss://` / internal `redis://` distributed rate limiting, WS ticket single-use failover (`503` / `1008`), and Celery Worker + Beat dispatch against real staging Redis. |
| **Post-Staging Future Hardening (Optional Phase)** | Future Architecture | Implement `AG-SEC-NOBYPASSRLS-01` (`agentguard_app` `NOBYPASSRLS` + `bind_tenant_context` + `internal_auth.*` RPCs) and audit global catalog write permissions (`POST /api/ai/models` currently gated on `get_current_user`) as a dedicated future engineering milestone. |
