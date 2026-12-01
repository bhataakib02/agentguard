# AGENTGUARD — Checkpoint 1.9: Independent Security Review & Adversarial Validation Report

**Report ID**: `AG-CHK1_9-ADVERSARIAL-REVIEW-20261201`  
**Phase**: `Checkpoint 1.9 — Independent Adversarial Review & Narrow Hardening Remediation`  
**Audit Date**: `2026-12-01`  
**Repository Baseline**: Branch `main`, HEAD `77f6ed0` + Checkpoint 1.9 local uncommitted hardening & test additions  

> [!IMPORTANT]
> ## Phase 8 Final Verdict: **`SECURITY REVIEW PASSED WITH CONDITIONS`**
>
> *(Selected from `SECURITY REVIEW PASSED`, `SECURITY REVIEW PASSED WITH CONDITIONS`, `SECURITY REVIEW FAILED`, `REVIEW INCOMPLETE`)*
>
> **Core Checkpoint 1.8 remediations (`RSK-16`..`RSK-19`) were genuinely implemented, and Checkpoint 1.9 adversarial inspection uncovered five concrete bypass/correctness gaps (`ADV-1.9-01` through `ADV-1.9-05`), all of which have been narrowly remediated and verified in automated tests and an isolated `next build`.** The verdict remains **`PASSED WITH CONDITIONS`** solely because live cloud runtime checks (Supabase staging PostgreSQL RLS execution `17/17`, Render live Redis `R1`–`R9`, Render ingress HSTS/host headers, browser CSP evaluation, and live Supabase email verification links) await external quota/approval clearance in Checkpoint 2 (`RSK-01`, `RSK-02`).

---

## 1. Governance & Safety Attestation

| Control Constraint | Status (`2026-12-01`) |
| :--- | :--- |
| **Production Database Accessed, Modified, Migrated, Reset, or Deleted?** | **NO**. |
| **Deployed to Production or Staging?** | **NO**. |
| **External Cloud Resources Provisioned / Modified?** | **NO**. |
| **Database Migrations Executed?** | **NO**. |
| **Git Commits or Pushes Performed?** | **NO** (all Checkpoint 1.9 edits/tests sit cleanly in working tree atop `77f6ed0`). |
| **Unrelated Refactoring Avoided & Uncommitted Work Preserved?** | **YES**. |
| **Secrets Exposed or Real Payments/Emails Sent?** | **NO** (isolated dummy staging env vars injected process-locally only for `next build`). |

---

## 2. Adversarial Review Findings & Checkpoint 1.9 Remediations

### 2.1 `ADV-1.9-05` (High) — Unhandled `500` Exception Responses Bypassed `SecurityHeadersMiddleware`
- **Root Cause Found**: In Starlette/FastAPI (`build_middleware_stack`), `@app.exception_handler(Exception)` attaches to outer `ServerErrorMiddleware`, which wraps **outside** `app.add_middleware(SecurityHeadersMiddleware)`. While manual HTTP errors passed through `SecurityHeadersMiddleware`, an unhandled Python exception triggered through `global_exception_handler` in [backend/main.py](file:///d:/AGENTGUARD/backend/main.py) previously returned a `500` response missing `X-Content-Type-Options`, `X-Frame-Options`, `Content-Security-Policy`, `Referrer-Policy`, `Permissions-Policy`, and `Strict-Transport-Security`.
- **Fix Applied**: Extracted shared `_build_security_headers()` and `attach_security_headers(response, request)` in [backend/core/security_middleware.py](file:///d:/AGENTGUARD/backend/core/security_middleware.py#L228-L250) and invoked `attach_security_headers(response, request)` inside [backend/main.py](file:///d:/AGENTGUARD/backend/main.py#L108-L116) `global_exception_handler`.
- **Adversarial Verification**: Overrode `get_db` on real `app` in `TestClient(..., raise_server_exceptions=False)` to trigger an unhandled `RuntimeError` -> verified `500` response contains all security headers and conditional HTTPS `HSTS`.

### 2.2 `ADV-1.9-02` (High) — Staging Live Gateway Key Exposure, Sandbox URL Parsing & Webhook Env Default
- **Root Causes Found**:
  1. In [backend/routers/billing.py](file:///d:/AGENTGUARD/backend/routers/billing.py), `_is_billing_simulation_allowed()` checked `STRIPE_SECRET_KEY` (`sk_live`) and `RAZORPAY_KEY_ID` (`rzp_live`), omitting `STRIPE_API_KEY`, `rk_live*`, and `STRIPE_PUBLISHABLE_KEY` (`pk_live*`), and `POST /api/billing/checkout` did not block live gateway keys when `ENVIRONMENT == "staging"`.
  2. `_validate_sandbox_base_url()` did not reject `userinfo` (`user:pass@host`), query strings, fragments, non-empty paths, `*.agentguard.dev` subdomains, or plain non-localhost `http://` schemes in `staging`.
  3. `_is_billing_verification_mandatory()` required `env_name in ("production", "staging")`, silently disabling mandatory webhook signature enforcement if `ENVIRONMENT` was unset/empty or misspelled (e.g., `"unknown"` or `"prod"`).
- **Fixes Applied**:
  - Added `_has_live_gateway_keys()` across `sk_live`, `rk_live`, `STRIPE_API_KEY`, `pk_live`, and `rzp_live`, blocking both `POST /api/billing/checkout` (`503`) in `staging` and simulation (`403`).
  - Tightened `_validate_sandbox_base_url()` to reject `username`, `password`, `query`, `fragment`, `path`, `*.agentguard.dev`, production host markers, and non-localhost HTTP in `staging`.
  - Switched `_is_billing_verification_mandatory()` to fail closed outside explicit `("development", "dev", "local", "test", "testing")` environments.
  - Normalized `req.plan_id.strip().upper()` and bounded `payment_reference` to 128 chars cleanly.

### 2.3 `ADV-1.9-01` (Medium) — Host Parsing Boundaries, Health Probe Method Bypass & `X-Forwarded-Proto` Hop Order
- **Root Causes Found** in [backend/core/security_middleware.py](file:///d:/AGENTGUARD/backend/core/security_middleware.py):
  1. Python 3.10 classifies `0.0.0.0/8` as `is_private=True`, allowing `Host: 0.0.0.0` or `0.1.2.3` on health probes, and multicast IPs were not explicitly excluded.
  2. Internal-IP health-probe exemption lacked a `GET`/`HEAD` HTTP method restriction (allowing `POST /health/ready` with an internal IP `Host`).
  3. `_extract_raw_host()` accepted invalid TCP port numbers (`localhost:0`, `localhost:99999`, `[::1]:0`, `[::1]:99999`).
  4. Wildcard host matching did not guard against leading/trailing dots (`.domain`, `host.domain.`) and path normalization differed between `AgentGuardTrustedHostMiddleware` and `SecurityHeadersMiddleware`.
  5. `SecurityHeadersMiddleware._is_https_request()` inspected `split(",")[0]` (client-spoofable leftmost value) instead of the rightmost trusted reverse-proxy hop (`[-1]`).
- **Fixes Applied**: Shared `_normalize_scope_path(scope)` and `_is_valid_port(port_part)` helpers; restricted internal health-probe IP exemption to `GET`/`HEAD`, excluded `0.0.0.0/8`, `is_unspecified`, `is_multicast`, and `is_link_local`, enforced `1..65535` port bounds on both IPv4 & bracketed IPv6, tightened wildcard boundary matching, and inspected rightmost `x-forwarded-proto` hop (`xf_hops[-1] == "https"`).

### 2.4 `ADV-1.9-03` & `ADV-1.9-04` (Medium/High) — React 18 StrictMode Verification Race, Missing Auth Rate Limit on `/resend-verification` & Cookie/Redirect Hardening
- **Root Causes Found**:
  1. [frontend/next.config.mjs](file:///d:/AGENTGUARD/frontend/next.config.mjs) enables `reactStrictMode: true`, while [frontend/src/app/(auth)/verify-email/page.tsx](file:///d:/AGENTGUARD/frontend/src/app/(auth)/verify-email/page.tsx) scrubbed `window.location.search`/`hash` immediately on Mount #1 and cancelled async state updates on simulated unmount, causing Mount #2 to overwrite UI with `MISSING` while discarding valid verification completion.
  2. `POST /api/auth/resend-verification` was absent from `AUTH_CANONICAL_PREFIXES` in [backend/core/rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py), leaving an unauthenticated email-trigger endpoint in the `60/min` fail-open public bucket rather than `5/min` fail-closed `AUTH` rate limiting; [backend/routers/auth.py](file:///d:/AGENTGUARD/backend/routers/auth.py#L1239-L1270) also accepted unvalidated `dict` payloads and echoed input email strings.
  3. `agentguard_token` cookie assignment in `/verify-email` omitted `; Secure` over HTTPS and still routed users to `/dashboard` even when `/auth/login` sync did not yield a backend session token.
  4. `handleResend()` masked backend `429`/`503` rate-limit errors with `.catch(() => null)` before calling `supabase.auth.resend`.
  5. `sanitizePostVerifyRedirect()` in [frontend/src/lib/email-verification.mjs](file:///d:/AGENTGUARD/frontend/src/lib/email-verification.mjs) passed malformed percent sequences (`/%E0%A4%A`) without decoding validation.
- **Fixes Applied**:
  - Guarded verification effect with `verificationStartedRef` and `isMountedRef` for React 18 StrictMode idempotency and single-use token safety.
  - Added `; Secure` when `window.location.protocol === "https:"`, added `hasSyncedSession` gating (falling back to `/login?verified=true`), and removed `.catch(() => null)` so HTTP `429`/`503` errors abort resend cleanly.
  - Added `"auth/resend-verification"` to `AUTH_CANONICAL_PREFIXES`, enforced email string validation (`<=254` chars, single `@`, domain `.`, non-enumerating message) in `routers/auth.py`, and validated `decodeURIComponent(parsed.pathname)` in `sanitizePostVerifyRedirect()`.

---

## 3. Verification Matrix (Re-Run After All Final Code Edits)

### 3.1 Backend Security & Hardening Suite (`27` Files, `437` Items: **`420 passed, 17 skipped`**, `exit 0`, `193.36s`)

| Check / Suite | Latest Result | Adversarial / Scope Notes |
| :--- | :--- | :--- |
| `backend/tests/test_checkpoint_1_9_adversarial_validation.py` | **11 passed** | Duplicate raw ASGI `Host`, IPv4/IPv6 port bounds, trailing/leading dots, `0.0.0.0`/link-local/`POST` probe blocks, WS invalid `Host`, `307`/`500` `global_exception_handler` headers + rightmost `X-Forwarded-Proto`, staging `sk_live`/`pk_live`/`rzp_live` `503` checkout block, unknown-env webhook fail-closed, `resend-verification` `5/min` + staging Redis `503` outage |
| `backend/tests/test_checkpoint_1_8_security_remediation.py` | **9 passed** | Core `RSK-16`, `RSK-17`, `RSK-18` suite |
| Remaining `24` Offline Security/Auth/IAM/Infrastructure Suites | **400 passed** | Billing, RBAC/IAM (`test_iam_direct.py` repeatable), OTP/SMTP mocks, WS auth (`14`), Global Rate Limiting (`40`), Alembic parity (`18`), DB isolation (`5`), Phase 6d/6f (`64`) |
| `backend/tests/test_postgresql_rls_validation.py` | **17 skipped** | `POSTGRES_TEST_URL` unset offline — **requires live staging PostgreSQL execution in Checkpoint 2** |

### 3.2 Frontend TypeScript, Lint, Unit & Production Build Checks (`exit 0`)

| Check | Latest Result | Observed Outcome |
| :--- | :--- | :--- |
| `npx tsc --noEmit` | **Passed (`exit 0`)** | Zero TypeScript errors |
| `npm run lint` | **Passed (`exit 0`)** | `✔ No ESLint warnings or errors` |
| `node --test tests/staging-guard.test.mjs tests/security-headers-and-verify-email.test.mjs tests/checkpoint-1-9-adversarial-verify-email.test.mjs` | **16 passed (`0` failed)** | `staging-guard` (`7`) + `RSK-17`/`RSK-19` (`6`) + Checkpoint 1.9 adversarial/StrictMode/CSP/open-redirect (`3`) |
| Isolated Staging `npm run build` (`next build` with dummy staging env vars) | **Passed (`exit 0`)** | Compiled `63/63` static routes including `/verify-email` (`6.29 kB`) and `Middleware` (`27 kB`); `.next/routes-manifest.json` confirmed staging CSP (no `unsafe-eval`, scoped strictly to dummy staging URLs), security headers, HSTS, and `/api/:path*` rewrite |

---

## 4. Checkpoint 1.9 File Inventory (`git status -s` atop `HEAD 77f6ed0`)

- **Modified**:
  - [backend/core/security_middleware.py](file:///d:/AGENTGUARD/backend/core/security_middleware.py)
  - [backend/main.py](file:///d:/AGENTGUARD/backend/main.py)
  - [backend/routers/billing.py](file:///d:/AGENTGUARD/backend/routers/billing.py)
  - [backend/core/rate_limiter.py](file:///d:/AGENTGUARD/backend/core/rate_limiter.py)
  - [backend/routers/auth.py](file:///d:/AGENTGUARD/backend/routers/auth.py)
  - [frontend/src/app/(auth)/verify-email/page.tsx](file:///d:/AGENTGUARD/frontend/src/app/(auth)/verify-email/page.tsx)
  - [frontend/src/lib/email-verification.mjs](file:///d:/AGENTGUARD/frontend/src/lib/email-verification.mjs)
  - [docs/audits/AGENTGUARD_STAGING_BLOCKER_AND_RISK_REGISTER.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_STAGING_BLOCKER_AND_RISK_REGISTER.md)
- **Added**:
  - [backend/tests/test_checkpoint_1_9_adversarial_validation.py](file:///d:/AGENTGUARD/backend/tests/test_checkpoint_1_9_adversarial_validation.py)
  - [frontend/tests/checkpoint-1-9-adversarial-verify-email.test.mjs](file:///d:/AGENTGUARD/frontend/tests/checkpoint-1-9-adversarial-verify-email.test.mjs)
  - [docs/audits/AGENTGUARD_CHECKPOINT_1_9_REPORT.md](file:///d:/AGENTGUARD/docs/audits/AGENTGUARD_CHECKPOINT_1_9_REPORT.md)

---

## 5. Residual Tradeoffs & Live Cloud Conditions Required Before Production

1. **CSP `'unsafe-inline'` (`frontend/next.config.mjs`)**: Documented Next.js 14 App Router hydration/Recharts compatibility tradeoff (`script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'`; `'unsafe-eval'` disabled outside dev). Per-request nonce SSR middleware remains deferred unless security policy mandates strict nonce-only CSP before GA production.
2. **External Staging Gate (`RSK-01`, `RSK-02`)**: Provisioning remains blocked cleanly until the owner frees/upgrades the Supabase org quota and authorizes committing/pushing `77f6ed0` + Checkpoint 1.9 changes to `staging` and deploying Render/Vercel resources.
3. **Required Live Checkpoint 2 Smoke Suite**:
   - Execute `alembic upgrade head`, RLS SQL migration, and **`17/17`** `test_postgresql_rls_validation.py` on `AgentGuard-Staging`.
   - Execute real Redis validation **`R1`–`R9`** against `agentguard-staging-redis`.
   - Verify live Render `/health/ready`, `Host: evil.example.com` (`400` + headers), `500` error headers, and HTTPS `Strict-Transport-Security`.
   - Verify real browser navigation on `agentguard-staging.vercel.app` (zero CSP console errors) and live Supabase `/verify-email` email confirmation + `429` resend throttling.
