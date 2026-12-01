# AGENTGUARD — Future `NOBYPASSRLS` Application Role Architecture Specification

**Document ID**: `AG-SEC-NOBYPASSRLS-01`  
**Phase**: `Checkpoint 1.6 — Future Database Enforcement Architecture Design`  
**Status**: `ARCHITECTURE SPECIFICATION ONLY — NOT IMPLEMENTED OR EXECUTED`  
**Companion Documents**:
- `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`
- `docs/audits/AGENTGUARD_CHECKPOINT_1_6_REPORT.md`

> [!IMPORTANT]
> **Current Architecture Boundary**: Today, AGENTGUARD's FastAPI backend, Celery worker, Celery Beat scheduler, and Alembic migrations all connect via `DATABASE_URL` (standard Supabase `postgres` / `postgres.<ref>` role), which in Supabase PostgreSQL defaults to `rolbypassrls = true` and table ownership. **PostgreSQL RLS therefore constrains direct Supabase PostgREST (`anon` / `authenticated`) connections, NOT current backend SQLAlchemy queries.** This specification defines the future migration path required to enforce PostgreSQL RLS on application queries using a dedicated `NOBYPASSRLS` application role.

---

## 1. Architectural Objectives & Security Invariants

1. **Zero `BYPASSRLS` in Runtime Web/Worker Paths**: FastAPI HTTP handlers, WebSocket handlers, and tenant-scoped Celery jobs must connect as an unprivileged PostgreSQL role (`agentguard_app`) that holds `NOSUPERUSER`, `NOBYPASSRLS`, `NOCREATEDB`, `NOCREATEROLE`, and owns **zero** application tables.
2. **Schema Ownership Separation**: All DDL (`alembic upgrade head`, proposed RLS scripts, index creation) executes strictly via a separate migration role (`agentguard_migrator` or `postgres`), never used by runtime application connection pools.
3. **Anti-Spoofing Tenant Context Binding**: Neither an untrusted PostgREST caller (`authenticated`, `anon`) nor a raw SQL/GUC manipulation within `agentguard_app` may impersonate another tenant by setting `SET app.current_org_id = ...` or `SET app.is_super_admin = 'true'`.
4. **Connection-Pool Safety (SQLAlchemy + Supavisor)**: Tenant context must strictly bind to a single PostgreSQL transaction (`is_local = true`) and automatically clear on `COMMIT` or `ROLLBACK`, leaving pooled TCP connections clean.
5. **Explicit Isolation of Pre-Auth, Machine, Webhook, and Maintenance Workflows**: Workflows that legitimately execute before or across tenant boundaries must run through strictly scoped narrow `SECURITY DEFINER` RPCs or dedicated narrow service roles rather than granting broad table-level `BYPASSRLS` to the web tier.

---

## 2. Role Topology Design

| Role Name | Type | Owner of Tables? | `SUPERUSER` | `BYPASSRLS` | Intended Consumers & Permissions |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `postgres` / `agentguard_migrator` | Admin / DDL | **Yes** (`public.*` + `internal_security.*`) | Supabase default (`false` in Supabase, owns schema) | **Yes** (`postgres` on Supabase; admin only) | Alembic migrations, manual RLS DDL, break-glass operator access. **Never** configured in web API or worker runtime `DATABASE_URL`. |
| `agentguard_app` | Runtime DML (`LOGIN`) | **No** (`NOSUPERUSER`) | `false` | **`false` (`NOBYPASSRLS`)** | FastAPI API (`backend/database.py`), WebSocket user checks, webhook billing handlers after tenant resolution, and tenant-scoped Celery tasks. Granted narrow `SELECT/INSERT/UPDATE/DELETE` on tenant/catalog tables; **revoked** from `sessions`, `otp_challenges`, `alembic_version`, `internal_security.*`, and `audit_logs UPDATE/DELETE`. |
| `agentguard_maintenance` | Restricted System Role (`LOGIN`) | **No** | `false` | `false` *(uses scoped policies/RPCs)* | Periodic Celery Beat cleanup/retention jobs (`cleanup_expired_otp_challenges_task`, `purge_expired_data_task`, `cleanup_expired_sandbox_artifacts_task`, `escalate_approvals_task`). Explicitly denied HTTP exposure; limited to retention/escalation tables or narrow maintenance functions. |
| `authenticator` -> `authenticated` / `anon` | Supabase PostgREST | **No** | `false` | `false` | Supabase client Data API only. Identity resolved strictly from verified Supabase JWT `request.jwt.claims -> 'app_metadata'`, never session GUCs. |
| `service_role` | Supabase Admin REST | **No** | `false` | `true` (Supabase managed) | Supabase Auth Admin API / explicit trusted platform administration only. |

---

## 3. Anti-Spoofing Tenant Context Resolution (`current_org_id` & `is_super_admin`)

### 3.1 Why Raw `SET LOCAL app.current_org_id` Is Insufficient Alone

In PostgreSQL, any role can execute `SET LOCAL app.current_org_id = '<victim_uuid>'`. If `current_org_id()` trusts an unsigned GUC whenever `CURRENT_USER = 'agentguard_app'`, then:
- Any SQL injection or logic bug allowing stacked queries in an `agentguard_app` session could overwrite `app.current_org_id` or `app.is_super_admin`.
- A pooled connection whose transaction boundary was misconfigured could accidentally preserve stale context unless cryptographically verified per transaction.

### 3.2 Cryptographically Authenticated Transaction Context (`HMAC-SHA256` + Transaction XID)

To prevent GUC spoofing even on an active `agentguard_app` connection:

1. **Private Key Storage (`internal_security` Schema)**:
   - Owned exclusively by `postgres` / `agentguard_migrator`.
   - `REVOKE ALL ON SCHEMA internal_security FROM PUBLIC, agentguard_app, agentguard_maintenance, authenticated, anon;`
   - Holds a high-entropy server key (`DB_CONTEXT_HMAC_KEY`, distinct from `SECRET_KEY` and shared only with FastAPI/Celery runtime env).

2. **Per-Transaction Canonical Token Issued by FastAPI / Celery**:
   At transaction entry (`BEGIN`), FastAPI/Celery acquires `txid = pg_current_xact_id()::text` (or issues an explicit verified RPC call) and computes a compact HMAC over exact canonical context fields:
   ```text
   message = "{txid}|{org_id_or_empty}|{is_super_admin}|{actor_type}|{actor_id}"
   sig     = HMAC_SHA256(DB_CONTEXT_HMAC_KEY, message)
   ```
   Wait — to avoid an extra roundtrip for `txid` on every HTTP request, an alternative single-roundtrip binding sets transaction-local parameters via an **internal `SECURITY DEFINER` signer/verifier or per-boot nonce** OR issues:
   ```sql
   SELECT internal_security.bind_tenant_context(
       p_org_id := :org_id,          -- uuid or NULL
       p_is_super_admin := :is_super, -- boolean
       p_actor_type := :actor_type,   -- 'USER' | 'MACHINE' | 'SYSTEM'
       p_actor_id := :actor_id,       -- uuid/text
       p_issued_at := :ts_epoch,      -- unix int timestamp
       p_nonce := :nonce_hex,         -- random 16-byte hex per request
       p_sig := :hmac_hex             -- HMAC(DB_CONTEXT_HMAC_KEY, ts|nonce|org_id|is_super|actor_type|actor_id)
   );
   ```
   Look at how `internal_security.bind_tenant_context(...)` operates cleanly in **one single SQL roundtrip**:
   - **Time-bounded HMAC Check (`pgcrypto`)**: Verifies `abs(extract(epoch from now()) - p_issued_at) <= 10` seconds AND verifies `p_sig == encode(hmac(canonical_payload, key, 'sha256'), 'hex')` in constant time (`SECURITY DEFINER`, `SET search_path = internal_security, pg_catalog, pg_temp`).
   - **Transaction-Binding Without Caller Tampering**: Writes trusted state **combined with `pg_current_xact_id()::text`** into transaction-local settings (`set_config(..., ..., true)`) signed with a server-only **DB-internal ephemeral secret** generated inside PostgreSQL (unreadable to `agentguard_app`!) OR writes to an unlogged/temporary transaction-local verification state!
   - **Why `current_org_id()` Stays `SECURITY INVOKER`**:
     `public.current_org_id()` and `public.is_super_admin()` remain **`SECURITY INVOKER`**! Therefore `CURRENT_USER` always reflects the true PostgreSQL role (`agentguard_app`, `authenticated`, `anon`, `agentguard_maintenance`):
     - When `CURRENT_USER IN ('authenticated', 'anon')`: reads **ONLY** `request.jwt.claims -> 'app_metadata'` (never GUCs, zero `internal_security` call needed).
     - When `CURRENT_USER = 'agentguard_app'`: calls narrow validator `internal_security.verified_org_id()` which verifies the transaction-bound `(pg_current_xact_id(), org_id, super_flag)` signature created by `bind_tenant_context()` (using the DB-private key invisible to `agentguard_app`) and returns `NULL` on any mismatch or manually spoofed `SET LOCAL app.current_org_id`!
     - On `COMMIT` or `ROLLBACK`: all `set_config(..., true)` local parameters disappear automatically AND `pg_current_xact_id()` permanently invalidates any copied internal token!

3. **Result**: Neither a PostgREST client (`authenticated`), nor an attacker injecting `SET LOCAL app.current_org_id = '<victim>'` into an `agentguard_app` connection, nor a pooled connection reuse can forge or inherit another tenant's identity.

---

## 4. Handling All Application Workflows Under `NOBYPASSRLS`

### 4.1 Authenticated Human REST Endpoints (`/api/*`)
1. `get_current_user` opens/uses a pre-auth lookup or lightweight DB lookup (see Section 4.3) to resolve authoritative `User(id, org_id, role, status)` and `Organization(status)`.
2. Immediately afterward, FastAPI binds transaction context cleanly via `bind_tenant_context(org_id=user.org_id, is_super_admin=(user.role == 'SUPER_ADMIN'), actor_type='USER', actor_id=user.id, ...)`.
3. Every subsequent ORM query executes as `agentguard_app` inside that transaction and is enforced by **both** SQLAlchemy filters and PostgreSQL RLS.
4. For **`SUPER_ADMIN`**: `is_super_admin = true` is authorized **only** when `user.role == 'SUPER_ADMIN'` from DB (never from `user_metadata` or headers). Super-admin platform actions emit mandatory `AuditLog` entries.

### 4.2 Connection-Pool Safety (`QueuePool` & Supavisor Transaction Mode)
- Configure SQLAlchemy `engine` with `pool_reset_on_return="rollback"` and ensure `get_db()` guarantees `db.rollback()` on any exception and explicit transaction close in `finally: db.close()`.
- Never execute session-level `SET` (`is_local = false`) anywhere in application code.
- Compatible with Supavisor transaction pooling (`port 6543`) because `set_config(..., ..., true)` and `pg_current_xact_id()` live strictly within a single transaction block (`BEGIN ... COMMIT/ROLLBACK`) and hold zero session-level state. *(Avoid prepared statement caches if Supavisor transaction mode is used without psycopg2 protocol disabling.)*

### 4.3 Pre-Authentication Endpoints (`/auth/*`, `/api/runtime/auth`, `/ws`)

Pre-auth endpoints execute **before** a caller's `org_id` is known and touch tables revoked from normal tenant access (`sessions`, `otp_challenges`, `users` cross-tenant email lookup, `agent_credentials`).
Under `NOBYPASSRLS`:
- **`agentguard_app` must NOT receive blanket `SELECT *` across `users`, `sessions`, or `otp_challenges` without tenant context.**
- Instead, create narrow, explicit **`internal_auth.*` `SECURITY DEFINER` RPCs** (owned by `postgres`/`agentguard_migrator`, `SET search_path = public, internal_auth, pg_temp`, `GRANT EXECUTE TO agentguard_app`, `REVOKE ALL FROM anon, authenticated`):
  1. `internal_auth.lookup_user_for_auth(p_email text, p_auth_uid text)` -> returns minimal auth record (`id, org_id, role, status, password_hash, auth_user_id`).
  2. `internal_auth.create_session_and_audit(...)` / `internal_auth.validate_session_token(p_token_hash_or_id ...)` / `internal_auth.revoke_session(...)`.
  3. `internal_auth.otp_issue_challenge(...)`, `internal_auth.otp_verify_and_consume(...)`, `internal_auth.otp_record_failure(...)` — `otp_challenges` never leaves the backend RPC boundary.
  4. `internal_auth.register_org_and_user(...)` / `internal_auth.lookup_invitation(p_token text)`.
  5. `internal_auth.resolve_api_key_owner(p_key_prefix text)` (for `X-API-Key` header lookup prior to org binding).
  6. `internal_auth.lookup_machine_agent_for_auth(p_agent_code text)` (for `POST /api/runtime/auth` prior to binding `agent.org_id`).
  7. `internal_auth.verify_ws_user_and_org(p_user_id uuid)` (for `/ws` WebSocket handshake after Redis ticket redemption).
- **Critical**: Because `internal_auth.*` RPCs are `REVOKE ALL FROM PUBLIC, anon, authenticated` and only perform exact indexed point lookups by key/email/ID, `agentguard_app` never gains blanket cross-tenant `SELECT` on `users` or `otp_challenges`!

### 4.4 Machine Agents (`/api/runtime/*`, `AuthenticatedAgent`)
1. `POST /api/runtime/auth` verifies credential via `internal_auth.lookup_machine_agent_for_auth`, binds signed context for `(org_id = agent.org_id, is_super_admin = false, actor_type = 'MACHINE', actor_id = agent.id)`, records `AgentRuntimeSession` and `AuditLog` inside the tenant-bound transaction.
2. Subsequent runtime API calls authenticate via `get_current_machine_agent` / `get_authenticated_entity`, then immediately call `bind_tenant_context` with `org_id = agent.org_id` and `is_super_admin = false` (machine identities can **never** escalate to `is_super_admin`).

### 4.5 Billing Webhooks (`/api/billing/webhook/stripe`, `/api/billing/webhook/razorpay`)
1. Verify HMAC signature + timestamp tolerance **before** touching the database (`backend/routers/billing.py`).
2. Extract tenant org ID (`client_reference_id` / `notes.org_id`), verify existence via `internal_auth.check_org_exists(p_org_id uuid)`.
3. Open transaction and call `bind_tenant_context(org_id = target_org_id, is_super_admin = false, actor_type = 'SYSTEM', actor_id = 'SYSTEM_BILLING_GATEWAY')` before querying `AuditLog`, updating `License`, and inserting `AuditLog`. RLS guarantees a billing payload for `Org A` cannot mutate `Org B` rows even if code logic erred!

### 4.6 Audit Logging (`audit_logs`)
- **Tenant-Scoped Audit Events**: Inserted under `agentguard_app` after `bind_tenant_context(org_id = ...)` (`WITH CHECK (org_id = current_org_id() OR is_super_admin())`). `agentguard_app` has `SELECT, INSERT` ONLY on `audit_logs` (zero `UPDATE`/`DELETE` grants except constrained retention purge under `agentguard_maintenance`).
- **Unauthenticated / Failed Pre-Auth Audits (`org_id IS NULL`)**: e.g., failed `RUNTIME_AUTH_FAILED` (`routers/runtime.py:71`) or OTP request rejections: write via narrow `internal_auth.write_security_audit_log(...)` (`INSERT`-only `SECURITY DEFINER` RPC) so `agentguard_app` itself cannot insert arbitrary unscoped `org_id IS NULL` records or read global system audit logs across tenants!

### 4.7 Celery Worker Tenant Context & Background Retention / Maintenance Jobs
1. **Tenant-Scoped Async Tasks**:
   - `dispatch_webhook_task(delivery_id)`: looks up `(org_id)` via narrow RPC `internal_tasks.resolve_webhook_delivery_org(delivery_id)`, then immediately opens an `agentguard_app` transaction calling `bind_tenant_context(org_id = ..., actor_type = 'SYSTEM', actor_id = 'WEBHOOK_WORKER')`.
   - `forward_siem_batch_task(delivery_id)`: same pattern via `internal_tasks.resolve_siem_delivery_org(delivery_id)` -> `bind_tenant_context(org_id = ...)`.
   - `deliver_notification_task(notification_id)`: resolves recipient `org_id` + `user_id` -> `bind_tenant_context`.
   - `execute_scheduled_reports_task()`: queries active scheduled report IDs + `org_id`s via `agentguard_maintenance` / `internal_tasks.list_due_report_targets()`, then processes **each schedule inside a dedicated per-tenant `agentguard_app` transaction bound to `sched.org_id`**, preventing cross-tenant report contamination!
2. **System-Wide Scheduled Cleanup & Retention Jobs (`agentguard_maintenance`)**:
   - `cleanup_expired_otp_challenges_task`: runs as `agentguard_maintenance` (granted execute on `internal_auth.cleanup_expired_otp_challenges(batch_size)`).
   - `cleanup_expired_sandbox_artifacts_task`: fetches `(execution_id, org_id)` batches and executes per-org status updates via `bind_tenant_context` (or `agentguard_maintenance` scoped policy when `org_id_filter` is NULL).
   - `escalate_approvals_task`: lists pending `(approval_id, org_id)` pairs via narrow `internal_tasks`, then processes each alert/notification strictly inside a per-org `agentguard_app` transaction!
   - `purge_expired_data_task`: runs under `agentguard_maintenance` (only role besides `postgres` permitted controlled `DELETE` on aged retention tables `agent_runtime_sessions`, `capability_tokens`, `audit_logs` older than `AUDIT_LOG_RETENTION_DAYS`), writing a summary audit record on completion.

---

## 5. Phased Migration Strategy & Rollback Plan

### Phase 0 — Additive Schema & Role Setup (Zero Downtime)
1. Apply additive DDL creating `agentguard_app` (`NOBYPASSRLS`), `agentguard_maintenance`, `internal_security`, `internal_auth`, and `internal_tasks` schemas/RPCs while keeping runtime connecting as `postgres`.
2. Provision `DB_CONTEXT_HMAC_KEY` into `internal_security` and Render secret groups.

### Phase 1 — Dual-Mode Backend Integration & Tests
1. Add transaction context binding (`bind_tenant_context`) inside SQLAlchemy session lifecycle (`database.py` / `deps.py` / workers / billing / runtime).
2. Migrate pre-auth lookups (`auth.py`, `deps.py`, `runtime.py`) to `internal_auth.*` RPCs.
3. Verify full test suite against real PostgreSQL with **`DATABASE_URL` connected as `agentguard_app` (`NOBYPASSRLS`)**, proving both positive access and negative anti-GUC spoofing.

### Phase 2 — Controlled Staging Cutover
1. Switch staging `agentguard-staging-backend` and `agentguard-staging-worker` `DATABASE_URL` to `agentguard_app` (keeping `ALEMBIC_DATABASE_URL` / operator migration URL on `postgres` / `agentguard_migrator`), and switch `agentguard-staging-beat` maintenance jobs as required.
2. Monitor `/api/system/readiness`, pre-auth OTP/login, `/ws`, billing webhooks, and Celery jobs in staging.

### Phase 3 — Rollback Strategy
- **Immediate Instant Rollback**: Point runtime `DATABASE_URL` back to `postgres` / `service_role` pool URI (reverts behavior cleanly to application-layer filtering + PostgREST RLS without dropping any tables or data).
- Keep Alembic schema untouched; additive `internal_*` schemas/roles can remain dormant or be dropped in a clean teardown migration.

---

## 6. Compatibility Risks & Required Verification Tests

| Risk / Compatibility Area | Mitigation |
| :--- | :--- |
| **SQLite Local Unit Tests Lack PostgreSQL Roles & `pgcrypto` HMAC** | Abstract `bind_tenant_context` cleanly behind dialect check (`if engine.dialect.name == "postgresql": ...`), and run all `NOBYPASSRLS` role/GUC tests against real PostgreSQL (`POSTGRES_TEST_URL`). |
| **Main Startup (`ensure_canonical_plans()`, `lifespan()` User Audit)** | `plans` is globally readable; grant `agentguard_app` read (`SELECT`) on `plans`, and use narrow `internal_auth.get_startup_auth_metrics()` RPC (or `agentguard_maintenance`) for `main.py:53` startup counts instead of blanket `users` SELECT. |
| **Supavisor Pooler vs Session/Transaction State** | Ensure every FastAPI & Celery DB operation starts an explicit transaction before issuing `bind_tenant_context` and terminates cleanly via `COMMIT`/`ROLLBACK`. Use Supavisor Session Mode or disable incompatible client-side prepared statements in Transaction Mode. |
| **Latency Overhead** | Single `bind_tenant_context()` call adds 1 lightweight DB roundtrip per HTTP request transaction (combine with `internal_auth` session/user check when feasible). |

### Mandatory PostgreSQL Verification Tests Before Switching Live Traffic to `NOBYPASSRLS`
1. Verify `pg_roles` confirms `agentguard_app` has `rolsuper = false`, `rolbypassrls = false`, and owns `0` tables in `public`.
2. Connect as `agentguard_app` **without** calling `bind_tenant_context` -> prove `SELECT count(*) FROM agents` returns `0` (`current_org_id() IS NULL`, fail-closed).
3. Connect as `agentguard_app`, manually execute `SET LOCAL app.current_org_id = '<Org B>'` and `SET LOCAL app.is_super_admin = 'true'` -> prove RLS **ignores unsigned GUCs** and returns `0` rows (`current_org_id() IS NULL`, `is_super_admin() = false`).
4. Bind Org A via `bind_tenant_context(org_a)` -> prove Org A rows are readable/writable, Org B rows return `0` / fail `WITH CHECK`, and `COMMIT` leaves next pooled connection transaction cleanly at `current_org_id() IS NULL`.
5. Connect as `agentguard_app` and attempt `SELECT * FROM public.sessions`, `otp_challenges`, `alembic_version`, or `internal_security.rls_keys` -> prove `permission denied`.
6. Execute end-to-end pre-auth (`/auth/login`, `/auth/register/*`, `/runtime/auth`), `/ws`, billing webhooks, and all Celery/Beat tasks under `agentguard_app` / `agentguard_maintenance` against live staging PostgreSQL.
