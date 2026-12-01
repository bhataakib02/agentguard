# AGENTGUARD Staging Environment Variables Inventory & Provisioning Guide

**Document ID**: `AG-ENV-STAGING-01`  
**Classification**: `Restricted / Security & Deployment Baseline`  
**Release Target**: `AGENTGUARD Isolated Staging Environment`  
**Target Infrastructure**: `Render (Web API, Celery Worker, Celery Beat, KeyValue Redis) + Vercel (Frontend) + Supabase (PostgreSQL & Auth)`  
**Audit Verified Against Codebase**: `106` backend `os.getenv`/`os.environ` keys + `12` frontend `process.env` references + Render platform variables (`render.staging.yaml`)  
**Companion Documents**:
- `docs/deployment/AGENTGUARD_STAGING_PROVISIONING_PREFLIGHT.md`
- `docs/security/AGENTGUARD_STAGING_SECURITY_TEST_PLAN.md`
- `docs/security/AGENTGUARD_GLOBAL_RATE_LIMITING_IMPLEMENTATION_SPEC.md`

---

## 1. Executive Summary & Strict Isolation Rules

This document catalogs every environment variable observed directly in `backend/` and `frontend/` source code (`preflight_scan.py` & `git grep`), classified by service, requirement level, sensitivity, safe staging default/value, and secret sourcing/generation rule. Zero unverified or speculative variable names are included.

### 1.1 Non-Negotiable Isolation Rules

1. **Zero Secret Reuse**: Every secret (`SECRET_KEY`, `LOCAL_AES_MASTER_KEY`, `AGENTGUARD_PASSPORT_PRIVATE_KEY`, `DATABASE_URL`, `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `REDIS_URL`, third-party API keys) must be freshly generated or provisioned exclusively for staging.
2. **Production Supabase Block**: `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_ANON_KEY` must never reference production project `xjragvyzlailmtfwjfnm` (`backend/config.py`, `backend/core/deps.py`, `backend/core/supabase_admin.py`, `frontend/next.config.mjs`, `frontend/src/lib/supabase.ts` all fail closed when staging flags are active).
3. **Production Host Block**: Frontend `NEXT_PUBLIC_API_URL` and `BACKEND_API_URL` must never point to `agentguard-backend.onrender.com`.
4. **Email Containment**: `EMAIL_PROVIDER` defaults in staging blueprint `render.staging.yaml` to `MOCK` (never `BREVO` production live delivery).
5. **No Tracked `.env` Secrets**: All real credentials are injected strictly via Render and Vercel encrypted dashboards/groups.

---

## 2. Independent Cryptographic Secret Generation (Staging Only)

Generate fresh values locally in an isolated operator shell before injecting them into Render staging dashboards:

```bash
# 1. Session & JWT signing secret (64 hex chars = 32 bytes; config.py rejects len < 32)
python -c "import secrets; print(secrets.token_hex(32))"
# -> SECRET_KEY

# 2. Tenant integration AES-256-GCM master key (64 hex chars = 32 bytes raw key)
python -c "import secrets; print(secrets.token_hex(32))"
# -> LOCAL_AES_MASTER_KEY

# 3. Dedicated Ed25519 Passport root seed (64 hex chars = 32-byte raw Ed25519 seed)
python -c "import secrets; print(secrets.token_hex(32))"
# -> AGENTGUARD_PASSPORT_PRIVATE_KEY

# 4. Internal staging webhook test secrets (if testing webhook signature verification)
python -c "import secrets; print(secrets.token_hex(32))"
```

> [!NOTE]
> `openssl rand -hex 32` produces identical 64-character hex output on hosts where `openssl` is installed; `python -c "import secrets; ..."` works natively on Windows workstations lacking `openssl`.

---

## 3. Codebase-Verified Backend Environment Variables (`106` Keys)

Service legend: **API** = `agentguard-staging-backend`, **Worker** = `agentguard-staging-worker`, **Beat** = `agentguard-staging-beat`, **Redis** = `agentguard-staging-redis`, **All Services** = `API + Worker + Beat`, **Scripts** = operator/CLI scripts only.

### 3.1 Core Runtime, Cryptography & Auth Policy

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ENVIRONMENT` | All Services, Scripts | **Yes** | No | `staging` | Activates fail-closed staging isolation guards in `backend/config.py`, `deps.py`, `supabase_admin.py`, and rate-limiter strict mode. |
| `SECRET_KEY` | All Services | **Yes** | **Yes** | `[GENERATED-64-HEX]` | **Generate independently for staging** (>=32 chars required by `backend/config.py:49`). Also derives fallback HKDF keys if dedicated AES/Passport keys are omitted. |
| `LOCAL_AES_MASTER_KEY` | All Services | **Yes** | **Yes** | `[GENERATED-64-HEX]` | **Generate independently for staging** (`backend/core/security.py:71`, 64-char hex or base64 32 bytes). |
| `LOCAL_AES_MASTER_KEY_PREVIOUS` | All Services | No | **Yes** | *(unset on initial staging)* | Only set during key-rotation verification drills (`backend/core/security.py:82`). |
| `AGENTGUARD_PASSPORT_KEY_ID` | All Services | No | No | `agentguard-staging-ed25519-v1` | Default `agentguard-root-ed25519-v1` (`backend/services/passport_service.py:25`). |
| `AGENTGUARD_PASSPORT_PRIVATE_KEY` | All Services | **Recommended** | **Yes** | `[GENERATED-64-HEX]` | **Generate independently for staging** (32-byte seed as 64 hex or base64; falls back to HKDF from `SECRET_KEY` if unset). |
| `ALLOW_LOCAL_LOGIN` | API | **Yes** | No | `true` | Enabled in `render.staging.yaml` for seeded QA/security tests; Supabase-linked (`auth_user_id IS NOT NULL`) accounts still blocked from `/auth/local-login`. |
| `AUTO_BOOTSTRAP_DB` | All Services | **Yes** | No | `false` | Defaults `False` in `staging`/`production`; schema is managed exclusively via Alembic + RLS runbook. |
| `RENDER_GIT_COMMIT` | API | Auto (Render) | No | *(injected by Render)* | Reported on `/health`, `/health/live`, `/health/ready` (`backend/config.py:33`). |
| `GIT_COMMIT_SHA` | API | No | No | *(fallback if not Render)* | Fallback commit identifier when `RENDER_GIT_COMMIT` is absent (`backend/config.py:34`). |

### 3.2 Network, CORS & Trusted Hosts

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `CORS_ORIGINS` | API | **Yes** | No | `https://agentguard-staging.vercel.app` | Must NOT contain `*` wildcard or production Vercel domains (`backend/config.py` fails closed in staging). `render.staging.yaml` marks `sync: false` on API service. |
| `CORS_ORIGIN_REGEX` | API | No | No | *(unset / `None`, or narrow `^https://agentguard-staging(-[a-zA-Z0-9-]+)?\.vercel\.app$`)* | **Remediated in Checkpoint 1.5**: Defaults to `None` in staging (`backend/config.py`) and rejects permissive patterns matching third-party/production origins. |
| `TRUSTED_HOSTS` | API | **Yes** | No | `agentguard-staging-backend.onrender.com,localhost,127.0.0.1` | Host header allowlist (`backend/config.py:96`). Set explicitly via Render `sync: false`. |

### 3.3 Database & Supabase Authentication

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DATABASE_URL` | All Services | **Yes** | **Yes** | `postgresql://postgres:[STAGING-DB-PW]@db.[STAGING-REF].supabase.co:5432/postgres?sslmode=require` | Dedicated `AgentGuard-Staging` DB URL (`postgresql://` normalized from `postgres://`). Production ref `xjragvyzlailmtfwjfnm` raises `RuntimeError`. |
| `DB_POOL_SIZE` | All Services | No | No | `10` | SQLAlchemy connection pool size (`backend/config.py:120`). Keep modest on Supabase starter/session pooler. |
| `DB_MAX_OVERFLOW` | All Services | No | No | `20` | Max overflow connections (`backend/config.py:121`). |
| `DB_POOL_TIMEOUT` | All Services | No | No | `30` | Connection wait timeout in seconds (`backend/config.py:122`). |
| `SUPABASE_URL` | All Services | **Yes** | No | `https://[STAGING-REF].supabase.co` | Dedicated `AgentGuard-Staging` API URL. Must NOT match production ref. |
| `SUPABASE_PUBLISHABLE_KEY` | All Services | **Yes** | No | `sb_publishable_[STAGING-KEY]` | From Staging Supabase Project Settings -> API. Production key raises `RuntimeError`. |
| `SUPABASE_JWT_SECRET` | All Services | **Yes** | **Yes** | `[STAGING-SUPABASE-JWT-SECRET]` | Minimum 16 chars enforced in staging (`backend/config.py:150`). Extracted from Staging Supabase Settings -> API -> JWT Settings. |
| `SUPABASE_SERVICE_ROLE_KEY` | All Services | **Yes** | **Yes** | `[STAGING-SERVICE-ROLE-KEY]` | Required for full Supabase Auth registration/reset sync (`backend/core/supabase_admin.py:54`). Never expose to frontend. |

### 3.4 Redis, Global Distributed Rate Limiting & Celery

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `REDIS_URL` | All Services | **Yes** | **Yes** | *(Render `fromService` `agentguard-staging-redis` `connectionString`)* | Internal private Render KeyValue `redis://...` (or external TLS `rediss://...`). |
| `CELERY_BROKER_URL` | All Services | **Yes** | **Yes** | *(Render `fromService` `agentguard-staging-redis` `connectionString`)* | Falls back to `REDIS_URL` if unset (`backend/config.py:199`). **Note**: If using external `rediss://`, append `?ssl_cert_reqs=CERT_REQUIRED` because `celery_app.py` does not pass `broker_use_ssl`. |
| `CELERY_RESULT_BACKEND` | All Services | **Yes** | **Yes** | *(Render `fromService` `agentguard-staging-redis` `connectionString`)* | Falls back to `REDIS_URL` if unset (`backend/config.py:200`). Same `rediss://` query param note applies. |
| `CELERY_TASK_ALWAYS_EAGER` | All Services | **Yes** | No | `false` | Forces true async Redis broker execution in staging (`render.staging.yaml:22`). |
| `RATE_LIMIT_ENABLED` | API | **Yes** | No | `true` | Enables AG-SEC-02 distributed middleware (`backend/config.py:210`). |
| `RATE_LIMIT_REDIS_URL` | API | No | **Yes** | *(defaults to `REDIS_URL`)* | Override only if rate limiter uses a separate Redis from Celery (`backend/config.py:211`). |
| `RATE_LIMIT_STORAGE_BACKEND` | API | **Yes** | No | `REDIS` | Set to `REDIS` in `render.staging.yaml:28` (`AUTO`, `REDIS`, `MEMORY`). |
| `RATE_LIMIT_PUBLIC_LIMIT` | API | No | No | `60` | Requests per `RATE_LIMIT_WINDOW_SECONDS` (`backend/config.py:212`). |
| `RATE_LIMIT_AUTH_LIMIT` | API | No | No | `5` | Sensitive auth endpoints (`/auth/login`, `/auth/local-login`, OTP routes) — fail-closed `503` if Redis down. |
| `RATE_LIMIT_MACHINE_AUTH_LIMIT` | API | No | No | `30` | Machine `/runtime/auth` limit per window — fail-closed `503` if Redis down. |
| `RATE_LIMIT_API_KEY_LIMIT` | API | No | No | `1200` | Per-tenant API key throughput limit (`backend/config.py:215`). |
| `RATE_LIMIT_AI_USER_LIMIT` | API | No | No | `20` | Per-user AI endpoint limit (`backend/config.py:216`). |
| `RATE_LIMIT_AI_TENANT_LIMIT` | API | No | No | `100` | Per-organization AI endpoint aggregate limit (`backend/config.py:217`). |
| `RATE_LIMIT_WINDOW_SECONDS` | API | No | No | `60` | Sliding window interval in seconds (`backend/config.py:218`). |
| `RATE_LIMIT_TRUSTED_PROXIES` | API | No | No | `127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` | Trusted reverse proxy CIDRs for `X-Forwarded-For` traversal (`backend/config.py:221`). |
| `RATE_LIMIT_TRUST_CLOUDFLARE_HEADERS` | API | **Yes** | No | `false` | Must remain `false` unless Cloudflare is explicitly deployed in front of Render (`render.staging.yaml:30`). |

### 3.5 Email & Alerting Notifications

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `EMAIL_PROVIDER` | API, Worker | **Yes** | No | `MOCK` *(or `SMTP` -> Mailtrap)* | `render.staging.yaml:24` sets `MOCK`. Blocks outbound emails to external users; `MOCK` stores messages per-process in memory. |
| `BREVO_API_KEY` | API, Worker | No | **Yes** | *(unset in staging)* | Must never hold production Brevo key (`backend/config.py:231`). |
| `BREVO_FROM_EMAIL` | API, Worker | No | No | *(unset)* | Optional staging-only sender if testing isolated Brevo sandbox. |
| `BREVO_FROM_NAME` | API, Worker | No | No | `AGENTGUARD Staging` | Default `"AGENTGUARD"` (`backend/config.py:233`). |
| `RESEND_API_KEY` | API, Worker | No | **Yes** | *(unset in staging)* | Never reuse production Resend API key (`backend/config.py:234`). |
| `RESEND_FROM_EMAIL` | API, Worker | No | No | `AgentGuard Staging <onboarding@resend.dev>` | Staging sender label if Resend sandbox is explicitly enabled (`backend/config.py:235`). |
| `SMTP_HOST` | API, Worker | No | No | `sandbox.smtp.mailtrap.io` *(when using `SMTP`)* | Leave blank when `EMAIL_PROVIDER=MOCK` (`backend/config.py:236`). |
| `SMTP_PORT` | API, Worker | No | No | `587` | Default `587` (`backend/config.py:237`). |
| `SMTP_USERNAME` | API, Worker | No | **Yes** | `[MAILTRAP-STAGING-USER]` *(optional)* | Required only when testing `EMAIL_PROVIDER=SMTP` against Mailtrap. |
| `SMTP_PASSWORD` | API, Worker | No | **Yes** | `[MAILTRAP-STAGING-PASS]` *(optional)* | Required only when testing `EMAIL_PROVIDER=SMTP` against Mailtrap. |
| `SMTP_USE_TLS` | API, Worker | No | No | `true` | Default `True` (`backend/config.py:240`). |
| `SMTP_FROM_EMAIL` | API, Worker | No | No | `staging-noreply@agentguard.local` | Default `noreply@agentguard.com` (`backend/config.py:241`). |
| `SLACK_WEBHOOK_URL` | API, Worker | No | **Yes** | *(unset or dedicated staging channel)* | Checked by `/integrations` and `/platform/settings` (`routers/integrations.py:51`). Never point at prod alerting Slack. |
| `SLACK_BOT_TOKEN` | API, Worker | No | **Yes** | *(unset in staging)* | Checked by `/integrations` & `/platform/settings`. |
| `TEAMS_WEBHOOK_URL` | API, Worker | No | **Yes** | *(unset in staging)* | Checked by `/integrations` (`routers/integrations.py:52`). |

### 3.6 LLM / AI Providers

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `LLM_PROVIDER` | API, Worker | No | No | `NONE` *(or `AUTO` with capped staging key)* | `backend/config.py:257`. Use `NONE` initially unless testing AI inference routes. |
| `OPENAI_API_KEY` | API, Worker | No | **Yes** | *(unset or low-cap staging key)* | Checked by `config.py:258` and `integrations.py:39`. Never reuse production quota key. |
| `OPENAI_MODEL` | API, Worker | No | No | `gpt-4o-mini` | Default `gpt-4o-mini` (`backend/config.py:259`). |
| `ANTHROPIC_API_KEY` | API, Worker | No | **Yes** | *(unset or low-cap staging key)* | Checked by `config.py:260` and `integrations.py:40`. |
| `ANTHROPIC_MODEL` | API, Worker | No | No | `claude-3-5-sonnet-20241022` | Default model (`backend/config.py:261`). |
| `GEMINI_API_KEY` | API, Worker | No | **Yes** | *(unset or low-cap staging key)* | Checked by `config.py:262` and `integrations.py:41`. |
| `GOOGLE_API_KEY` | API, Worker | No | **Yes** | *(unset)* | Alternative Gemini credential checked in `backend/routers/integrations.py:41`. |
| `GEMINI_MODEL` | API, Worker | No | No | `gemini-1.5-flash` | Default model (`backend/config.py:263`). |

### 3.7 Object Storage & Data Governance Retention

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `OBJECT_STORAGE_PROVIDER` | API, Worker | No | No | `LOCAL` | `LOCAL` or dedicated staging `S3` (`backend/config.py:244`). |
| `S3_ENDPOINT` | API, Worker | No | No | *(unset or staging endpoint)* | Custom S3-compatible endpoint (`backend/config.py:245`). |
| `S3_BUCKET` | API, Worker | No | No | *(unset or `agentguard-staging-reports`)* | Dedicated staging bucket only — never production bucket (`backend/config.py:246`). |
| `S3_ACCESS_KEY` | API, Worker | No | **Yes** | *(unset or staging IAM key)* | Staging-only scoped IAM access key (`backend/config.py:247`). |
| `S3_SECRET_KEY` | API, Worker | No | **Yes** | *(unset or staging IAM secret)* | Staging-only IAM secret (`backend/config.py:248`). |
| `S3_REGION` | API, Worker | No | No | `ap-southeast-1` | Defaults `us-east-1` (`backend/config.py:249`). |
| `AWS_ACCESS_KEY_ID` | API | No | **Yes** | *(unset)* | Checked by `/integrations` cloud storage status (`routers/integrations.py:48`). |
| `AWS_SECRET_ACCESS_KEY` | API | No | **Yes** | *(unset)* | Checked alongside `AWS_ACCESS_KEY_ID` (`routers/integrations.py:48`). |
| `AUDIT_LOG_RETENTION_DAYS` | Worker, Beat | No | No | `365` | Used by `tasks/retention_tasks.py` (`backend/config.py:252`). |
| `TELEMETRY_RETENTION_DAYS` | Worker, Beat | No | No | `90` | Used by `tasks/retention_tasks.py` (`backend/config.py:253`). |
| `EXPIRED_SESSION_RETENTION_DAYS` | Worker, Beat | No | No | `7` | Used by `tasks/retention_tasks.py` (`backend/config.py:254`). |

### 3.8 SIEM Forwarding Pipeline

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `SIEM_PROVIDER` | API, Worker | No | No | `GENERIC_HTTP` | `GENERIC_HTTP`, `SPLUNK_HEC`, or `DATADOG` (`backend/config.py:270`). |
| `SIEM_FORWARDER_URL` | API, Worker | No | No | *(unset or isolated staging HTTP sink)* | Never point at production SIEM (`backend/config.py:268`). |
| `SIEM_AUTH_TOKEN` | API, Worker | No | **Yes** | *(unset or staging sink token)* | Dedicated staging token (`backend/config.py:269`). |
| `SIEM_FORMAT` | API, Worker | No | No | `JSONL` | `JSONL` or `CEF` (`backend/config.py:271`). |
| `SIEM_BATCH_SIZE` | Worker | No | No | `100` | Default `100` (`backend/config.py:272`). |
| `SIEM_TIMEOUT_SECONDS` | API, Worker | No | No | `10` | Default `10` (`backend/config.py:273`). |
| `SIEM_MAX_RETRIES` | Worker, Beat | No | No | `3` | Default `3` (`backend/config.py:274`). |
| `SPLUNK_HEC_URL` | API, Worker | No | No | *(unset)* | Dedicated Splunk HEC staging endpoint (`backend/config.py:277`). |
| `SPLUNK_HEC_TOKEN` | API, Worker | No | **Yes** | *(unset)* | Dedicated Splunk staging HEC token (`backend/config.py:278`). |

### 3.9 Tool Proxy & External Sandbox Security

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `AGENTGUARD_ALLOW_LOCAL_TOOLS` | API, Worker | **Yes** | No | `false` | Defaults `false` (`backend/services/tool_proxy_service.py:187`). Set explicitly `false` in staging so localhost/SSRF tool calls are blocked identically to prod. |
| `AGENTGUARD_ALLOWED_TOOL_PORTS` | API, Worker | No | No | *(unset; defaults `80, 443`)* | `tool_proxy_service.py:310`. Leave unset in staging unless non-standard staging sink port is explicitly needed. |
| `AGENTGUARD_ALLOW_LOCAL_SANDBOX` | API, Worker | **Yes** | No | `false` | Defaults `false` (`backend/services/sandbox_service.py:238`). Prevents local process execution on cloud hosts. |
| `SANDBOX_PROVIDER` | API, Worker | No | No | `MOCK_TEST_WORKER` *(or `NOT_CONFIGURED`)* | `NOT_CONFIGURED`, `REMOTE_WORKER`, `GVISOR`, `FIRECRACKER`, or `MOCK_TEST_WORKER` (`backend/config.py:282`). |
| `SANDBOX_ENDPOINT_URL` | API, Worker | No | No | *(unset unless isolated remote sandbox exists)* | External sandbox worker URL (`backend/config.py:283`). |
| `SANDBOX_API_KEY` | API, Worker | No | **Yes** | *(unset or staging sandbox token)* | Auth key for remote sandbox (`backend/config.py:284`). |
| `SANDBOX_DEFAULT_TIMEOUT_SECONDS` | API, Worker | No | No | `30` | Default `30` (`backend/config.py:285`). |
| `SANDBOX_MAX_MEMORY_MB` | API, Worker | No | No | `512` | Default `512` (`backend/config.py:286`). |
| `SANDBOX_MAX_CPU_CORES` | API, Worker | No | No | `1.0` | Default `1.0` (`backend/config.py:287`). |
| `SANDBOX_MAX_PROCESSES` | API, Worker | No | No | `32` | Default `32` (`backend/config.py:288`). |
| `SANDBOX_MAX_OUTPUT_SIZE_BYTES` | API, Worker | No | No | `65536` | Default `65536` / 64 KB (`backend/config.py:289`). |
| `SANDBOX_ALLOW_NETWORK` | API, Worker | **Yes** | No | `false` | Defaults `False` (`backend/config.py:290`). Keep `false` in staging. |
| `SANDBOX_ARTIFACT_RETENTION_HOURS` | Worker, Beat | No | No | `24` | Used by `tasks/sandbox_tasks.py` (`backend/config.py:291`). |

### 3.10 Billing & Webhook Security

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `BILLING_WEBHOOK_VERIFICATION_MANDATORY` | API | **Yes** | No | `true` | **Remediated in Checkpoint 1.5**: `backend/routers/billing.py` enforces mandatory webhook verification in `production`/`staging`, and `render.staging.yaml` sets `"true"`. |
| `BILLING_SIMULATION_ENABLED` | API | No | No | *(unset -> `true` in staging/dev; strictly forbidden in prod)* | Optional Checkpoint 1.8 flag (`RSK-18`): set `"false"` if disabling `/api/billing/simulate-payment` in staging during Stripe Test Mode QA; production fails closed (`403`) regardless. |
| `BILLING_SANDBOX_CHECKOUT_BASE_URL` | API | No | No | *(defaults to staging `CORS_ORIGINS` / `FRONTEND_URL`)* | Checkpoint 1.8 validated base origin for `/api/billing/checkout` sandbox fallback (replaces hardcoded `app.agentguard.dev`). |
| `STRIPE_SECRET_KEY` | API | No | **Yes** | *(unset or `sk_test_...` only)* | Never set `sk_live_...` in staging (`backend/routers/billing.py:49`). |
| `STRIPE_API_KEY` | API | No | **Yes** | *(unset)* | Alternative check in `backend/routers/integrations.py:44`. |
| `STRIPE_PUBLISHABLE_KEY` | API | No | No | *(unset or `pk_test_...` only)* | Test mode only (`backend/routers/billing.py:50`). |
| `STRIPE_WEBHOOK_SECRET` | API | No | **Yes** | *(unset or `whsec_test_...`)* | Generated independently for staging webhook endpoint (`backend/routers/billing.py:189`). |
| `RAZORPAY_KEY_ID` | API | No | No | *(unset or `rzp_test_...` only)* | Never set `rzp_live_...` (`backend/routers/billing.py:51`). |
| `RAZORPAY_KEY_SECRET` | API | No | **Yes** | *(unset or test secret)* | Test mode only (`backend/routers/billing.py:52`). |
| `RAZORPAY_WEBHOOK_SECRET` | API | No | **Yes** | *(unset or staging test HMAC)* | Generated for staging webhook tests (`backend/routers/billing.py:285`). |

### 3.11 Operator / Admin Script Guard Flags

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Generation Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DEFAULT_USER_PASSWORD` | API (`platform.py`), Scripts | No | **Yes** | `[STAGING-TEST-SEED-PW]` | Optional default password when SUPER_ADMIN provisions org via `/api/platform/organizations` (`backend/routers/platform.py:369`). Set distinct staging test password if used. |
| `ALLOW_DEMO_SEED` | CLI Scripts Only | No | No | `false` *(set `true` only for one-off controlled staging seed)* | Fails closed unless `true` (`backend/scripts/seed_demo_orgs.py:21`). Never leave enabled in web env! |
| `DEMO_ACCOUNTS_PASSWORD` | CLI Scripts Only | No | **Yes** | `[STAGING-QA-DEMO-PW]` | Password used only by `seed_demo_orgs.py:35` when explicitly invoked. |
| `ALLOW_RAW_PURGE` | CLI Scripts Only | No | No | `false` | `clean_demo_data.py:14,28` already rejects `ENVIRONMENT=staging` AND unknown DB names; do not alter allowlist for staging. |
| `CONFIRM_PRODUCTION_WEBHOOK_MIGRATION` | CLI Scripts Only | No | No | *(not used in staging)* | Required only when `migrate_webhook_secrets.py:33` runs in `production`. |

---

## 4. Render Platform Keys (`render.staging.yaml`) & Blueprint Discrepancy Notes

| Variable Name | Service | Status in Code / Render | Preflight Note |
| :--- | :--- | :--- | :--- |
| `PYTHON_VERSION` | Render Build | `3.10.12` | Matches Docker `python:3.10-slim` and local `3.10.11`. |
| `PORT` | API (`uvicorn`) | Auto-injected by Render | Bound in `uvicorn ... --port $PORT`. |
| `PROJECT_NAME` | Declared in `render.staging.yaml:13` | **Not read from env** | `backend/config.py:15` sets `PROJECT_NAME = "AGENTGUARD"` statically without `os.getenv`. |
| `API_V1_STR` | Declared in `render.staging.yaml:15` | **Not read from env** | `backend/config.py:17` sets `API_V1_STR = "/api"` statically without `os.getenv`. |

---

## 5. Codebase-Verified Frontend Environment Variables (Vercel Staging — `12` References)

All `process.env.*` references found in `frontend/` (`git grep`):

| Variable Name | Service | Required | Secret | Safe Staging Value / Default | Source / Usage Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `NEXT_PUBLIC_APP_ENV` | Frontend (Build + Client) | **Yes** | No | `staging` | **Critical**: Activates fail-closed staging checks in **both** `frontend/next.config.mjs` (build time) and `frontend/src/lib/supabase.ts` (client runtime). |
| `NEXT_PUBLIC_ENVIRONMENT` | Frontend | Alias of above | No | `staging` *(optional if `NEXT_PUBLIC_APP_ENV=staging`)* | Alternate flag checked identically in `next.config.mjs:7` and `supabase.ts:9`. |
| `VERCEL_ENV` | Vercel System | Auto (Vercel) | No | `preview` (or `production` on dedicated project) | Checked by `next.config.mjs:8` & `supabase.ts:11`. |
| `NEXT_PUBLIC_VERCEL_ENV` | Vercel System | Auto (Vercel) | No | *(System Env Vars exposed)* | Checked by client `supabase.ts:10`. Do not rely on it alone — always set `NEXT_PUBLIC_APP_ENV=staging`. |
| `VERCEL_GIT_COMMIT_REF` | Vercel System | Auto (Vercel) | No | `staging` | Checked by `next.config.mjs:9`. |
| `NEXT_PUBLIC_SITE_URL` | Frontend | **Yes** | No | `https://agentguard-staging.vercel.app` | **Fail-closed in staging**: `frontend/src/lib/staging-guard.mjs` + `frontend/src/app/layout.tsx` abort build/runtime if omitted or referencing production domains. |
| `NEXT_PUBLIC_API_URL` | Frontend | **Yes** | No | `https://agentguard-staging-backend.onrender.com/api` | Build fails closed if targeting `agentguard-backend.onrender.com`. Used in `src/lib/api.ts`, `reports`, `platform`, and `next.config.mjs` rewrites. |
| `NEXT_PUBLIC_WS_URL` | Frontend | **Yes** | No | `wss://agentguard-staging-backend.onrender.com/ws` | Staging WebSocket endpoint (`src/lib/api.ts:54`, `src/app/(app)/activity/page.tsx:19`). |
| `BACKEND_API_URL` | Frontend (Server Rewrite) | Optional | No | `https://agentguard-staging-backend.onrender.com` | Server-side `/api/:path*` rewrite target in `frontend/next.config.mjs:41`; defaults to stripping `/api` off `NEXT_PUBLIC_API_URL` if unset. |
| `NEXT_PUBLIC_SUPABASE_URL` | Frontend | **Yes** | No | `https://[STAGING-REF].supabase.co` | Dedicated staging Supabase URL. Build & runtime abort if missing or matching prod ref `xjragvyzlailmtfwjfnm`. |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Frontend | **Yes** | No | `sb_publishable_[STAGING-KEY]` | Dedicated staging Supabase publishable/anon key. Build & runtime abort if missing or matching prod key. |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Frontend | Optional Alias | No | `sb_publishable_[STAGING-KEY]` | Accepted fallback alias in `next.config.mjs:16` and `supabase.ts:17`. |

---

## 6. Pre-Deploy Verification Gate

Before starting Render or Vercel staging deploys:
1. Verify all **Required** staging keys are populated with **newly generated / staging-only** values (`0` matches to production ref `xjragvyzlailmtfwjfnm` or `agentguard-backend.onrender.com`).
2. Confirm **`BILLING_WEBHOOK_VERIFICATION_MANDATORY=true`**, **`AGENTGUARD_ALLOW_LOCAL_TOOLS=false`**, **`AGENTGUARD_ALLOW_LOCAL_SANDBOX=false`**, **`EMAIL_PROVIDER=MOCK`**, and narrowed **`CORS_ORIGIN_REGEX`** are explicitly set in Render staging.
3. Confirm **`NEXT_PUBLIC_APP_ENV=staging`** and **`NEXT_PUBLIC_SITE_URL=https://agentguard-staging.vercel.app`** are set in Vercel staging before building.
