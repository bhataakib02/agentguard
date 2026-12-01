# AGENTGUARD — Staging Security & Infrastructure Validation Plan

**Document Reference**: `AGENTGUARD-STAGING-VALIDATION-2026-11-28`  
**Classification**: `Restricted / Security Verification & Quality Assurance Baseline`  
**Target Environment**: `AGENTGUARD Dedicated Isolated Staging Environment`  
**Release Association**: `Pre-Production Staging Verification Gate`  
**Execution Mode**: **VALIDATION TEST PLAN SPECIFICATION**  

---

## 1. Executive Summary & Objective

The objective of the Staging Security and Infrastructure Validation Plan is to provide an empirical, end-to-end verification framework for the freshly provisioned AGENTGUARD staging environment.

This plan tests:
1. **Application Security Invariants**: Multi-tenant isolation, RBAC/IAM permissions, SSRF defenses, machine authentication, runtime execution gate security, and distributed rate limiting.
2. **Infrastructure Reliability**: FastAPI backend health, Celery worker task execution, Celery Beat periodic scheduling, Redis connection pooling, and PostgreSQL connection pool behavior.
3. **Chaos & Failure Scenarios**: Simulated Redis network outages, database connectivity disruptions, worker crashes, expired/forged JWT injections, and cross-tenant penetration attacks.

---

## 2. Test Execution Matrix: Security Controls

| Category | Test Case / Scenario | Test Method / Endpoint | Expected Security Behavior | Automated Test Reference |
|:---|:---|:---|:---|:---|
| **Tenant Isolation** | Cross-Tenant Resource Reading | Authenticate as Tenant A; query `GET /api/v1/agents/{tenant_b_agent_id}` | HTTP 403 Forbidden or HTTP 404 Not Found (fail-closed, 0 rows leaked) | `test_tenant_security_penetration.py::test_03` |
| **Tenant Isolation** | Cross-Tenant Resource Modification | Authenticate as Tenant A; submit `PUT /api/v1/agents/{tenant_b_agent_id}` | HTTP 403 Forbidden; database record unmodified | `test_tenant_security_penetration.py::test_04` |
| **Tenant Isolation** | Direct DB Tenant Boundary (RLS) | Set local role to `authenticated` with Tenant A JWT; run `SELECT * FROM agents WHERE org_id = 'tenant_b'` | 0 rows returned at the PostgreSQL engine level | `test_postgresql_rls_validation.py::test_02` |
| **IAM & RBAC** | Self-Role Escalation Prevention | Authenticated `USER` submits `PATCH /api/v1/users/me` with `role="SUPER_ADMIN"` | HTTP 403 Forbidden; role remains `USER` in database | `test_iam_direct.py::test_03` |
| **IAM & RBAC** | Organization Isolation | Tenant Admin attempts to invite/create users into another organization | HTTP 403 Forbidden; audit log records security alert | `test_iam_direct.py::test_04` |
| **IDOR** | Direct Object Reference Manipulation | Change URL UUID to target another tenant's decision record | HTTP 403 Forbidden; zero cross-tenant metadata exposure | `test_tenant_isolation_and_security_audit.py::test_01` |
| **SSRF & DNS** | Cloud Metadata Blocking | Trigger webhook / tool execution to `http://169.254.169.254/latest/meta-data` | HTTP 400 / Connection blocked by SSRF egress guard | `test_ssrf_dns_rebinding_suite.py::test_cloud_metadata` |
| **SSRF & DNS** | Private IP / Loopback Blocking | Tool proxy call to `http://127.0.0.1:6379`, `10.0.0.1`, `192.168.1.1` | HTTP 400 Bad Request; outbound socket closed before connection | `test_ssrf_dns_rebinding_suite.py::test_loopback` |
| **SSRF & DNS** | DNS Rebinding Pinning | Domain resolves to public IP on check, private IP on connect | Connection pinning validates IP at socket level; connection aborted | `test_ssrf_dns_rebinding_suite.py::test_dns_rebinding` |
| **Runtime Auth** | Pre-Flight Execution Gate Token | Submit action to `/api/runtime/authorize` without machine credential | HTTP 401 Unauthorized; gate token is NOT issued | `test_runtime_security_invariants.py::test_01` |
| **Runtime Auth** | Single-Use Gate Token Replay | Re-submit already consumed gate token to `/api/runtime/execute` | HTTP 403 Forbidden; token invalidation is atomic and immediate | `test_runtime_security_invariants.py::test_08` |
| **Runtime Auth** | Ed25519 Passport Tamper Detection | Modify payload of agent passport without valid cryptographic key | Verification failure; execution halted | `test_runtime_security_invariants.py::test_12` |
| **Auth & OTP** | OTP 10-Minute Expiry | Submit verification OTP code after 601 seconds (`OTP_EXPIRY_MINUTES=10`) | HTTP 400 Bad Request (expired OTP rejected) | `test_authentication_and_otp_flows.py::test_10` |
| **Auth & OTP** | OTP Single-Use Consumption | Submit identical OTP code twice within validity window | 1st request succeeds; 2nd request returns HTTP 400 (consumed) | `test_authentication_and_otp_flows.py::test_11` |
| **Auth & OTP** | OTP Brute-Force Rate Limiting | Submit 6 consecutive invalid OTP guesses for a single challenge | 5th attempt exhausts quota; 6th attempt returns HTTP 429 | `test_authentication_and_otp_flows.py::test_12` |
| **Auth & OTP** | Password Reset & Session Revocation | Reset password via `/api/v1/auth/reset-password` | Password updated; all existing active sessions immediately revoked | `test_authentication_and_otp_flows.py::test_09` |
| **JWT Validation** | Algorithm Confusion Prevention | Submit token with header `{"alg": "none"}` or `{"alg": "RS256"}` | HTTP 401 Unauthorized; strictly rejected by HS256 validator | `test_global_rate_limiting.py::test_28` |
| **JWT Validation** | Expired JWT Rejection | Submit access token with past `exp` claim | HTTP 401 Unauthorized | `test_runtime_security_invariants.py::test_07` |
| **Machine Auth** | Rate Limiting & Fail-Closed | Send >30 requests/min to `/api/v1/runtime/auth` | 31st request returns HTTP 429 (`scope="MACHINE_AUTH"`) | `test_global_rate_limiting.py::test_26` |
| **AI Quotas** | Dual User & Tenant Quota | 5 users in one tenant send 20 requests each to `/api/v1/ai/chat` | 101st request blocked by `AI_TENANT` limit (100 req/min) | `test_global_rate_limiting.py::test_25` |
| **Rate Limiting** | CORS Header Preservation | Trigger HTTP 429 from allowed web origin (`localhost:3000`) | HTTP 429 response includes `Access-Control-Allow-Origin: localhost:3000` | `test_global_rate_limiting.py::test_21` |
| **Rate Limiting** | Unified Login Scope | Send 3 attempts to `/auth/login` and 2 attempts to `/auth/local-login` | 6th attempt to either endpoint returns HTTP 429 (`auth_login`) | `test_global_rate_limiting.py::test_24` |
| **Rate Limiting** | Reverse Proxy Anti-Spoofing | Inject spoofed `CF-Connecting-IP` / `X-Real-IP` from Render proxy | Spoofed headers ignored; true client IP extracted from XFF | `test_global_rate_limiting.py::test_22` |

---

## 3. Test Execution Matrix: Infrastructure & Reliability

| Component | Target Verification | Verification Method | Pass Criteria |
|:---|:---|:---|:---|
| **Backend API** | Liveness Probe | `GET /health/live` | HTTP 200 OK: `{"status": "ALIVE", "process": "RUNNING", ...}` |
| **Backend API** | DB Readiness Probe | `GET /health/ready` | HTTP 200 OK: `{"status": "READY", "database": "CONNECTED", ...}` (DB-only probe) |
| **Backend System** | Composite Readiness Probe | `GET /api/system/readiness` (authenticated) | HTTP 200 OK: `database: CONNECTED`, `redis_broker: HEALTHY`, `rate_limiter: HEALTHY`, `celery_worker: HEALTHY` |
| **PostgreSQL Pool** | Connection Pool Recycling | Execute 50 concurrent SQL queries via FastAPI | Zero connection leaks; pool reuses active connections within limits |
| **Redis Broker** | Pub/Sub & Key-Value Ping | Internal Render health / Python `redis.from_url($REDIS_URL).ping()` | Returns `True` (`PONG`); `inspect_broker_health().status == "HEALTHY"` |
| **Celery Worker** | Async Task Execution | Dispatch background webhook task via Celery | Task completes cleanly on worker without eager fallback |
| **Celery Beat** | Periodic Scheduling | Monitor Celery Beat scheduler logs | Periodic cleanup/escalation/report tasks trigger on configured intervals |
| **Database RLS** | Defense-in-Depth Policy Check | Run catalog query on `pg_tables` in staging | 51 tables have `rowsecurity = true` (`50` app tables + `alembic_version`) |
| **Logging & SIEM** | Zero Secret Exposure | Scan staging backend and worker logs for passwords or keys | Zero plaintext tokens, passwords, or encryption keys in log streams |

---

## 4. Test Execution Matrix: Chaos & Failure Scenarios

| Scenario | Injected Failure | Execution Method | Expected Resilient Behavior |
|:---|:---|:---|:---|
| **Redis Outage** | Redis node suspended or unreachable | Suspend `agentguard-staging-redis` via Render dashboard | **Sensitive Auth**: `/api/v1/auth/login` and `/api/v1/runtime/auth` fail closed with HTTP 503 (`X-RateLimit-Degraded: fail_closed`).<br>**Public APIs**: `/api/v1/agents` fails open with HTTP 200/401 to preserve uptime. |
| **Database Outage** | Database pooler connection dropped | Pause staging Supabase project | `/health/ready` returns HTTP 503 (`"database": "DISCONNECTED"`). API returns clean HTTP 500 error envelopes without exposing SQL tracebacks. |
| **Worker Outage** | Background Celery worker terminated | Kill `agentguard-staging-worker` container | Webhook tasks queue durably in Redis broker. Upon worker restart, queued tasks resume and complete without data loss. |
| **Email Failure** | Sandbox SMTP server unreachable | Set invalid SMTP host or port | Passwordless login and registration capture failure gracefully; user receives clean retry prompt; audit log records delivery failure without leaking OTP code. |
| **Invalid JWT** | Malformed / tampered Bearer token | Send corrupted base64 string | Request rejected with HTTP 401 Unauthorized; rate limiter falls back to anonymous IP bucket. |
| **Cross-Tenant Attack** | Direct PostgREST query with forged tenant claims | Client connects to Supabase PostgREST with user-edited `user_metadata` | PostgreSQL RLS uses `app_metadata` exclusively; query returns 0 rows. |

---

## 5. Verification Schedule & Approval Sign-Off

```
[ Day 1: Cloud Provisioning ] ──> [ Day 2: Automated Suites & RLS ] ──> [ Day 3: Chaos & Outage Drills ] ──> [ Sign-Off ]
  - Supabase Project                - 17 RLS Integration Tests            - Redis Kill Drill (503/fail-closed)   - Security Lead
  - Render Services (4)             - 40 Rate Limiting Tests              - Database Pooler Drop Drill           - Release Engineer
  - Vercel Frontend                 - Full Regression Matrix              - Multi-User Concurrency Burst         - QA Lead
```

### Staging Verification Gate Threshold:
- **100% Pass Rate** across automated regression tests + `17/17` live PostgreSQL RLS tests + `R1`–`R9` real Redis checks (`docs/security/AGENTGUARD_STAGING_EXECUTION_MATRIX.md`).
- **Zero Cross-Tenant Leaks** across RLS, API, and WebSockets.
- **Fail-Closed Confirmed** on live authentication routes during Redis outage.
- **Zero Plaintext Secrets** identified in staging log streams.
