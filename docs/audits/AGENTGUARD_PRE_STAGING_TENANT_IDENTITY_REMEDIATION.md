# AGENTGUARD — Pre-Staging Tenant Identity Security Remediation

**Document Reference**: `AGENTGUARD-AUDIT-PRE-STAGING-TENANT-TRUST-2026-12-01`  
**Audit Scope**: Supabase JWT Classification, Claim Provenance & Distributed Rate-Limit Tenant Attribution  
**Status**: **REMEDIATED WITH CONDITIONS**  
*(Production readiness is explicitly NOT claimed by this report; live staging validation remains pending.)*

---

## 1. Original Security Finding

During Checkpoint 0 pre-provisioning inspection, static code analysis of [rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py) revealed that Supabase Auth JWT handling (`extract_caller_identity`) inspected client-mutable `user_metadata` and unvalidated top-level `org_id` claims when extracting organization identity:

```python
# Prior vulnerable logic in backend/core/rate_limiter.py
org_id = payload.get("org_id")
if not org_id:
    app_meta = payload.get("app_metadata", {})
    if isinstance(app_meta, dict):
        org_id = app_meta.get("org_id") or app_meta.get("tenant_id")
if not org_id:
    user_meta = payload.get("user_metadata", {})
    if isinstance(user_meta, dict):
        org_id = user_meta.get("org_id") or user_meta.get("tenant_id")
```

### Security Impact
1. **Cross-Tenant Quota Exhaustion (DoS)**: Because Supabase allows authenticated users to update their own `user_metadata` via `supabase.auth.updateUser({ data: ... })`, an attacker holding a valid Supabase JWT could set `user_metadata.org_id = "<victim-org-uuid>"`, obtain a validly signed Supabase JWT, and consume the victim organization's `AI_TENANT` rate-limit quota (`100 req/min`).
2. **Quota Bypass Across Organization Members**: Even without spoofing, inspection of [supabase_admin.py](file:///d:/AGENTGUARD/backend/core/supabase_admin.py#L120-L200) showed that AGENTGUARD's backend does **not** populate `app_metadata.org_id` during user provisioning (`create_user` / `update_user`). Consequently, legitimate users authenticating directly via Supabase GoTrue tokens had `org_id = None` at the rate-limiting layer and fell back to separate per-user buckets instead of sharing their organization's aggregate tenant limit.
3. **Weakened Claim Validation**: Supabase JWT decoding in `rate_limiter.py` previously set `verify_aud: False`, did not enforce `require_exp: True`, and did not reject non-session tokens (`role == "anon"`, `ws_ticket`, `password_reset` tickets).

---

## 2. Authentication & Claim Provenance Investigation

A full end-to-end trace across AGENTGUARD's authentication architecture confirmed the provenance of every token type:

| Token Path | Source / Signing Key | Claims Populated at Issuance | Authoritative `org_id` Provenance |
|:---|:---|:---|:---|
| **Local Human Access Tokens** ([auth.py](file:///d:/AGENTGUARD/backend/routers/auth.py#L390-L1372)) | `security.create_access_token` (`settings.SECRET_KEY`, `HS256`) | `sub`, `email`, `role`, `token_type="user_access"`, `exp`, `org_id` across all 6 issuance endpoints | Authoritative server-minted `org_id` + DB `models.User.org_id` lookup in [deps.py](file:///d:/AGENTGUARD/backend/core/deps.py#L275-L321) |
| **Machine Agent JWTs** ([machine_auth_service.py](file:///d:/AGENTGUARD/backend/services/machine_auth_service.py#L203-L247)) | `issue_machine_jwt` (`settings.SECRET_KEY`, `HS256`) | `sub`, `agent_id`, `agent_code`, `org_id`, `token_type="machine"`, `credential_id`, `jti`, `exp` | Authoritative server-minted `org_id` verified against `models.Agent` in DB |
| **WebSocket & Password-Reset Tickets** ([otp_service.py](file:///d:/AGENTGUARD/backend/services/otp_service.py#L467-L482), [auth.py](file:///d:/AGENTGUARD/backend/routers/auth.py#L1216-L1236)) | `settings.SECRET_KEY`, `HS256` | `token_type="ws_ticket"` / `ticket_id` or `purpose="password_reset"` | Single-purpose tickets; MUST NOT authenticate HTTP endpoints |
| **Supabase Auth JWTs** ([supabase_admin.py](file:///d:/AGENTGUARD/backend/core/supabase_admin.py#L120-L199), GoTrue) | Supabase Auth (`SUPABASE_JWT_SECRET`, `HS256`) | `sub`, `email`, `aud="authenticated"`, `role="authenticated"`, `user_metadata.full_name` (NO `app_metadata.org_id` set by `supabase_admin`) | PostgreSQL/SQLAlchemy `models.User` matched via `auth_user_id == sub` in [deps.py](file:///d:/AGENTGUARD/backend/core/deps.py#L275-L294) (`app_metadata` is server-controlled by `service_role`, whereas `user_metadata` is user-editable) |
| **Direct PostgreSQL RLS** ([20261125010000_idempotent_defense_in_depth_rls.sql](file:///d:/AGENTGUARD/docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql#L19-L38)) | PostgreSQL `authenticated` role | Reads `request.jwt.claims -> 'app_metadata' ->> 'org_id'` strictly | Strictly excludes `user_metadata` |

### Key Provenance Conclusions
1. **`app_metadata` is server-controlled by Supabase**, so it cannot be tampered with by end users—**however**, it is **not sufficient alone** in AGENTGUARD because `supabase_admin.py` does not currently write `org_id` into Supabase Auth's `app_metadata`.
2. **AGENTGUARD's PostgreSQL/SQLAlchemy `models.User` table** is the canonical, authoritative source of active user status and organization membership (`user.org_id`), matching how `get_current_user` in [deps.py](file:///d:/AGENTGUARD/backend/core/deps.py#L275-L321) authorizes every business request.

---

## 3. Implemented Remediation ([rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py) & [deps.py](file:///d:/AGENTGUARD/backend/core/deps.py))

1. **Complete Removal of `user_metadata` & Unvalidated Top-Level `org_id`**:
   - Removed inspection of `user_metadata` and top-level `org_id` from Supabase JWT handling in [rate_limiter.py#L700-L745](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L700-L745).
2. **Authoritative Server-Side DB Lookup with Bounded TTL Cache**:
   - Added `_resolve_db_user_identity()` ([rate_limiter.py#L581-L636](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L581-L636)) with thread-safe 60-second TTL cache (capped at 4096 entries) and `clear_identity_cache()`.
   - For verified Supabase JWTs (and local human JWTs), resolves `models.User` via `auth_user_id == sub` / `id == sub` (or `email` only when `email_verified is True` and `user.auth_user_id is None`).
   - If the user record exists:
     - Suspended/inactive accounts (`status != "ACTIVE"`) are downgraded to `ANONYMOUS` so they cannot consume tenant or authenticated quotas.
     - Active accounts receive canonical `actor_id = str(user.id)` and `org_id = str(user.org_id)` strictly from the database, overriding stale JWT claims.
   - If no DB profile exists yet:
     - Only server-controlled `app_metadata.org_id` / `app_metadata.tenant_id` is accepted (never `user_metadata`); otherwise `org_id` remains `None`.
3. **Isolated Namespace for Unassigned Callers**:
   - In `evaluate_request()` ([rate_limiter.py#L874-L878](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L874-L878)), callers without an `org_id` resolve to `effective_org = f"unassigned:{actor_id}"`, preventing any collision with real organization buckets.
4. **Strict JWT Signature, Expiration, Audience & Ticket Validation**:
   - Both [rate_limiter.py#L671-L745](file:///d:/AGENTGUARD/backend/core/rate_limiter.py#L671-L745) and [deps.py#L45-L55](file:///d:/AGENTGUARD/backend/core/deps.py#L45-L55) now enforce `HS256`, `audience="authenticated"` (for Supabase tokens), `options={"verify_exp": True, "require_exp": True}`, `role != "anon"`, and mandatory `sub`.
   - Local JWT inspection explicitly rejects `token_type="ws_ticket"`, `ticket_id`, and `purpose="password_reset"` tickets by downgrading them to `ANONYMOUS`.

---

## 4. Verification & Adversarial Test Evidence

Added tests `test_29` through `test_35` in [test_global_rate_limiting.py](file:///d:/AGENTGUARD/backend/tests/test_global_rate_limiting.py#L714-L936) and verified across regression suites:

| Suite / Scope | Command Executed | Result | Verified Coverage |
|:---|:---|:---|:---|
| **Rate Limiting & Pre-Staging Trust** | `pytest backend/tests/test_global_rate_limiting.py -v` | **40 passed** (`16.89s`) | `user_metadata` spoofing (`test_29`), `app_metadata` vs `user_metadata` conflict (`test_30`), DB lookup precedence (`test_31`), cross-tenant AI quota isolation (`test_32`), `unassigned:` isolation (`test_33`), missing-`exp`/`alg=none`/wrong-`aud`/`ws_ticket`/`reset_ticket` rejection (`test_34`), suspended DB user downgrade (`test_35`) |
| **Auth, OTP, WebSockets, IAM & Secret Rotation** | `pytest backend/tests/test_authentication_and_otp_flows.py backend/tests/test_registration_consistency_scenarios.py backend/tests/test_phase1_auth_hardening.py backend/tests/test_websocket_auth.py backend/tests/test_iam_direct.py backend/tests/test_secret_rotation_and_session_invalidation.py -v` | **81 passed** (`30.16s`) | Zero auth/OTP/session/IAM regressions |
| **Tenant Isolation, Runtime, Hardening & DB Isolation** | `pytest backend/tests/test_tenant_isolation_and_security_audit.py backend/tests/test_tenant_security_penetration.py backend/tests/test_runtime_security_invariants.py backend/tests/test_phase6f_production_hardening.py backend/tests/test_phase6d_infrastructure.py backend/tests/test_test_database_isolation.py -v` | **104 passed** (`58.39s`) | Zero tenant isolation, runtime gate, or hardening regressions |

---

## 5. Remaining Risks & Conditions

1. **Direct Supabase PostgREST `app_metadata` Sync**: Currently [supabase_admin.py](file:///d:/AGENTGUARD/backend/core/supabase_admin.py) creates Supabase Auth users without populating `app_metadata.org_id`. While FastAPI + SQLAlchemy (`deps.py` and `rate_limiter.py`) resolve authoritative `org_id` from PostgreSQL `models.User`, any future feature allowing direct browser queries to Supabase PostgREST would require populating `app_metadata.org_id` server-side via `service_role_key` so RLS `public.current_org_id()` receives a non-null organization UUID.
2. **TTL Cache Propagation Window**: `_resolve_db_user_identity` caches active DB `(user_id, org_id, status)` for up to 60 seconds per backend process to prevent middleware DB exhaustion; immediate cross-tenant reassignment or suspension may take up to 60s to reflect at the rate-limiting tier (while `deps.py` database lookups still block unauthorized business access immediately).
3. **Live Cloud Validation**: Verification so far uses SQLite/test doubles (`ENVIRONMENT=testing`); live Supabase GoTrue JWTs in isolated staging must be validated during Checkpoints 3 and 7.

---

## 6. Verdict

### **VERDICT: REMEDIATED WITH CONDITIONS**

Client-editable `user_metadata` spoofing and untrusted claim-based tenant quota attribution have been eliminated in [rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py) and hardened with authoritative DB lookup, strict JWT claim checks, and 100% passing regression verification (**225 automated pytest cases passed**). Final sign-off remains conditional on live Supabase Auth JWT verification during isolated staging Checkpoints 3 and 7 (and syncing `app_metadata.org_id` prior to enabling any direct browser PostgREST access). **Production readiness is NOT claimed.**
