# AGENTGUARD — Staging Database RLS Migration & Execution Plan

**Document Reference**: `AGENTGUARD-STAGING-RLS-PLAN-2026-11-28`  
**Classification**: `Restricted / Database Security Architecture & Migration Execution`  
**Target Environment**: `Dedicated Supabase Staging PostgreSQL 15+ Project`  
**Migration Script**: `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`  
**Rollback Script**: `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls_rollback.sql`  
**Status**: **PREPARATION ONLY — AWAITING STAGING DATABASE PROVISIONING**  
*(Execution strictly forbidden against production database `xjragvyzlailmtfwjfnm`)*

---

## 1. Executive Summary & Defense-in-Depth Rationale

AGENTGUARD employs a **Clearly Bounded Dual-Layer Security Architecture**:
1. **Application Layer (Active Enforcement for Backend API & Workers)**: FastAPI dependency injection (`get_current_user`, `get_authenticated_entity`), RBAC dependencies, and explicit SQLAlchemy `org_id` filters enforce tenant isolation on FastAPI HTTP, WebSocket, and Celery queries.
2. **Database Engine Layer (PostgREST Perimeter Defense)**: PostgreSQL Row Level Security (RLS) policies constrain Supabase PostgREST `anon` and `authenticated` roles (and explicit role-switched sessions such as `SET LOCAL ROLE authenticated`), blocking direct unauthorized PostgREST/Data API exposure and revoking access to `sessions`, `otp_challenges`, and `alembic_version`.

> [!NOTE]
> **Backend Role Architectural Boundary**: Because FastAPI and Celery currently connect via `DATABASE_URL` (`postgres` role, which defaults to `rolbypassrls = true` on Supabase and owns all tables — verify live via `pg_roles` once staging is provisioned), **PostgreSQL RLS does NOT enforce tenant isolation on current FastAPI backend queries**. See `docs/security/AGENTGUARD_NOBYPASSRLS_APPLICATION_ROLE_ARCHITECTURE.md` for the planned `NOBYPASSRLS` backend role design.

---

## 2. Supabase Auth Identity Provenance & `user_metadata` Security Rule

A fundamental security requirement in Supabase multi-tenant architecture is understanding the boundary between `user_metadata` and `app_metadata`:

### 2.1 The Vulnerability of `user_metadata`
- In Supabase Auth, `auth.users.raw_user_meta_data` is **client-editable** by default via `supabase.auth.updateUser({ data: ... })`.
- If an RLS policy or backend authorization system resolves `org_id` from `user_metadata`, an authenticated user can simply alter their metadata to target another tenant's `org_id`, instantly escalating privileges to any tenant on the platform.

### 2.2 The Authoritative Provenance of `app_metadata`
- `auth.users.raw_app_meta_data` can **ONLY be modified using the high-privilege Service Role Key** (`SUPABASE_SERVICE_ROLE_KEY`) via administrative backend endpoints.
- End users have zero permission to write or alter `app_metadata`.

### 2.3 Implementation Verification in AGENTGUARD SQL Helper
The authoritative SQL function `public.current_org_id()` strictly resolves client tenant context from `app_metadata`:

```sql
CREATE OR REPLACE FUNCTION public.current_org_id()
RETURNS uuid
LANGUAGE sql
STABLE
SET search_path = public, auth, pg_temp
AS $$
    SELECT CASE
        -- 1. Trusted backend role: permit transaction-scoped GUC or JWT context
        WHEN CURRENT_USER IN ('postgres', 'service_role') THEN
            COALESCE(
                nullif(current_setting('app.current_org_id', true), '')::uuid,
                nullif((nullif(current_setting('request.jwt.claims', true), ''))::jsonb -> 'app_metadata' ->> 'org_id', '')::uuid
            )
        -- 2. Authenticated PostgREST client: resolve STRICTLY from verified JWT app_metadata
        WHEN CURRENT_USER = 'authenticated' THEN
            nullif((nullif(current_setting('request.jwt.claims', true), ''))::jsonb -> 'app_metadata' ->> 'org_id', '')::uuid
        -- 3. Anonymous or untrusted roles fail closed
        ELSE NULL
    END;
$$;
```

**Security Invariant**: Any attempt by a client to inject an `org_id` into `user_metadata` is completely ignored by PostgreSQL RLS. The function returns `NULL` unless the organization ID was stamped into `app_metadata` by the trusted backend.

---

## 3. Table Coverage & Architectural Tier Analysis

The migration covers **all 50 tables** in the AGENTGUARD database across 5 distinct tiers:

### Tier 1: Direct Tenant Boundary Root (1 table)
- **Table**: `organizations`
- **Policy**: `tenant_isolation_organizations`: `id = public.current_org_id() OR public.is_super_admin()`
- **Behavior**: An authenticated caller can only view and update their own organization record.

### Tier 2: Direct Tenant-Bearing Tables (24 tables)
- **Tables**: `agents`, `users`, `api_keys`, `policies`, `webhook_endpoints`, `scheduled_reports`, `report_histories`, `security_incidents`, `runtime_risk_signals`, `sandbox_execution_jobs`, `agent_budget_configs`, `agent_executions`, `evaluation_datasets`, `evaluation_dataset_records`, `evaluation_scenarios`, `evaluation_scenario_records`, `siem_deliveries`, `user_invitations`, `licenses`, `license_usages`, `guardrail_rules`, `integration_configs`, `network_policies`, `optimization_rules`.
- **Policy**: `tenant_isolation_<table_name>`:
  ```sql
  USING (org_id = public.current_org_id() OR public.is_super_admin())
  WITH CHECK (org_id = public.current_org_id() OR public.is_super_admin())
  ```
- **Behavior**: Restricts SELECT, INSERT, UPDATE, and DELETE strictly to the matching tenant.

### Tier 3: Parent-Child Indirect Tenant Tables (19 tables)
- **Tables**: `agent_credentials`, `agent_passports`, `agent_runtime_sessions`, `anomaly_events`, `behavior_profiles`, `budgets`, `circuit_breakers`, `permissions`, `provenance_events`, `reputation_scores`, `resource_usages`, `risk_scores`, `simulations`, `capability_tokens`, `security_tests`, `transactions`, `webhook_deliveries`, `policy_rules`, `agent_relationships`.
- **Policy**: Evaluates tenant boundary through parent entity join:
  ```sql
  USING (
      EXISTS (
          SELECT 1 FROM public.agents parent
          WHERE parent.id = child.agent_id
            AND (parent.org_id = public.current_org_id() OR public.is_super_admin())
      )
  )
  ```
- **Behavior**: Sub-entities without direct `org_id` columns inherit tenant boundaries from their parent agent, webhook, or policy.

### Tier 4: Polymorphic & Multi-Entity Tables (2 tables)
- **Tables**: `decisions` and `notifications`.
- **`decisions` Policy**: Validates dual polymorphic ownership:
  ```sql
  USING (
      (agent_id IS NOT NULL AND EXISTS (
          SELECT 1 FROM public.agents a WHERE a.id = decisions.agent_id AND a.org_id = public.current_org_id()
      ))
      OR
      (user_id IS NOT NULL AND EXISTS (
          SELECT 1 FROM public.users u WHERE u.id = decisions.user_id AND u.org_id = public.current_org_id()
      ))
      OR public.is_super_admin()
  )
  ```
- **`notifications` Policy**: Strictly scoped to recipient user:
  ```sql
  USING (
      EXISTS (
          SELECT 1 FROM public.users u
          WHERE u.id = notifications.user_id
            AND u.auth_user_id = auth.uid()
            AND u.org_id = public.current_org_id()
      )
      OR public.is_super_admin()
  )
  ```

### Tier 5: Locked Down & Public Catalog Tables (4 tables)
- **`audit_logs`**: Authenticated users can read their tenant logs (`org_id = public.current_org_id()`). Zero UPDATE or DELETE policies exist; audit logs are strictly append-only for the service role.
- **`sessions` & `otp_challenges`**: Client access is completely revoked (`REVOKE ALL ON public.sessions FROM anon, authenticated;`). Only backend connection pools can query sessions and OTPs.
- **`plans` & `ai_models`**: Read-only catalog for all authenticated users; modifications restricted to super admins.

---

## 4. Backend Service-Role Continuity & Bypass Architecture

A common operational hazard with RLS is accidentally breaking backend Celery workers, async scheduled reports, or FastAPI connection pools.

AGENTGUARD avoids breaking Alembic/pre-auth/Celery workflows under the current single-role model through two boundaries (verify actual flags on staging `pg_roles` once provisioned):
1. **Owner / `BYPASSRLS` Backend Connection (`postgres`)**: The direct `DATABASE_URL` typically connects as `postgres` (table owner and `rolbypassrls = true` under Supabase defaults). Consequently, FastAPI and Celery continue operating without requiring `SET LOCAL app.current_org_id`, **while relying on FastAPI application-layer isolation rather than engine RLS**.
2. **Explicit Service Role Policies**: Every RLS-protected table explicitly defines an unrestricted policy for Supabase's `service_role`:
   ```sql
   CREATE POLICY service_role_all_<table_name> ON public.<table_name>
       FOR ALL TO service_role USING (true) WITH CHECK (true);
   ```
This preserves background worker continuity while locking down PostgREST `anon` and `authenticated` client access (`sessions`, `otp_challenges`, `alembic_version` completely revoked; `provenance_events` validates both `agent_id` and non-null `delegated_agent_id`).

---

## 5. Execution Sequence on Staging Database

The RLS migration must strictly be executed according to this sequence:

```
[ Step 1: Pre-Migration Connection & Target Check ]
  - Verify STAGING_DATABASE_URL does NOT match production ref 'xjragvyzlailmtfwjfnm'.
  - Verify PostgreSQL version is >= 15.

[ Step 2: Alembic Baseline Execution ]
  - Run `alembic upgrade head` to construct all 50 tables, foreign keys, and indexes.
  - Verify `SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';` >= 50.

[ Step 3: Logical Backup Snapshot ]
  - Run `pg_dump -Fc -f staging_pre_rls.dump`.

[ Step 4: Transactional RLS Execution ]
  - Execute: `psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -f docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`
  - Transaction safety: Entire file is wrapped in `BEGIN ... COMMIT;`. Any error triggers instant rollback.

[ Step 5: Post-Execution Catalog Audit ]
  - Verify RLS enabled on all 50 application tables + alembic_version (total 51):
    `SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND rowsecurity = true;` -> 51 (when alembic_version exists).
  - Verify zero application tables with rowsecurity = false.

[ Step 6: Automated Integration Verification ]
  - Execute: `POSTGRES_TEST_URL="$STAGING_DATABASE_URL" python -m pytest backend/tests/test_postgresql_rls_validation.py -v`.
  - All 17 tenant isolation, provenance delegation, alembic_version lockdown, and anti-spoofing tests must pass.
```

---

## 6. Rollback Plan & Invariant Recovery

If the migration triggers unexpected query rejections during staging QA:

1. **Execute Authoritative Rollback**:
   ```bash
   psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -f docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls_rollback.sql
   ```
2. **Verification of Rollback**:
   ```sql
   SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND rowsecurity = true;
   -- Expected: 0
   ```
3. **Restoration of Baseline State**: The database returns immediately to application-layer-only filtering without downtime or data corruption.
