# AGENTGUARD — Isolated Staging Environment Deployment Runbook

**Document Reference**: `AGENTGUARD-STAGING-RUNBOOK-2026-11-28`  
**Classification**: `Restricted / Deployment Runbook & Standard Operating Procedure`  
**Target Environment**: `AGENTGUARD Dedicated Cloud Staging Infrastructure`  
**Authoritative Blueprint**: `render.staging.yaml`  
**Authoritative RLS Migration**: `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql`  
**Authoritative RLS Rollback**: `docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls_rollback.sql`  
**Status**: **PREPARATION & RUNBOOK SPECIFICATION ONLY**  
*(Execution strictly forbidden until explicit owner authorization)*

---

## 1. Overview & Operational Principles

This runbook provides the exact, copy-paste executable commands for deploying and validating the AGENTGUARD isolated staging environment.

### Core Safety Principles:
- **Zero Production Interaction**: No command in this runbook interacts with production databases, production Redis, or production Vercel/Render services.
- **Fail-Safe Aborts**: Every shell script begins with connection string verification to halt immediately if pointing to production.
- **Explicit Rollback Hooks**: Every step has an immediate, deterministic rollback command.

---

## 2. Pre-Provisioning Operator Shell Setup

Execute in a clean PowerShell or Bash session:

```bash
# 1. Create a clean staging deployment working directory
mkdir -p staging_ops && cd staging_ops

# 2. Verify git branch is clean
git status
# Must output clean working tree (or known uncommitted staging plans)

# 3. Generate Cryptographic Master Secrets for Staging
export STAGING_SECRET_KEY=$(openssl rand -hex 32)
export STAGING_LOCAL_AES_KEY=$(openssl rand -hex 32)
export STAGING_WEBHOOK_SECRET=$(openssl rand -hex 32)

echo "Staging cryptographic keys generated in memory."
```

---

## 3. Step-by-Step Staging Provisioning Sequence

### Step 1: Provision Staging Supabase Project
1. Log into [Supabase Dashboard](https://supabase.com/dashboard).
2. Click **New Project**:
   - Organization: Select your enterprise organization.
   - Project Name: `AgentGuard-Staging`
   - Database Password: Generate strong 32-character password (record as `STAGING_DB_PASSWORD`).
   - Region: `ap-southeast-1` (Singapore) to match Render services.
   - Pricing Plan: Free or Pro (matching staging evaluation scope).
3. Wait for database provisioning to finish (~2 minutes).
4. Navigate to **Project Settings -> API**:
   - Copy **Project URL**: `https://[staging-ref].supabase.co`
   - Copy **anon/public key**: `sb_publishable_[staging-anon-key]`
   - Copy **service_role key**: `sb_secret_[staging-service-key]`
   - Copy **JWT Secret**: `[staging-jwt-secret]`
5. Navigate to **Project Settings -> Database**:
   - Copy **URI Direct connection (Port 5432)**:
     `postgresql://postgres:[STAGING_DB_PASSWORD]@db.[staging-ref].supabase.co:5432/postgres`
   - Copy **Session Pooler IPv4 (Port 5432)** for runtime API (`psycopg2` compatible):
     `postgresql://postgres.[staging-ref]:[STAGING_DB_PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require`
     *(Do NOT append `?pgbouncer=true` — `psycopg2`/`libpq` rejects `pgbouncer` as an invalid DSN query parameter, and `backend/database.py` passes `options=-c search_path=public,extensions`, which works cleanly on Session Pooler port `5432` rather than Transaction Mode `6543`.)*

---

### Step 2: Validate Target Database Isolation Guard
Export staging database variables and run the isolation check:

```bash
export STAGING_DATABASE_URL="postgresql://postgres:[STAGING_DB_PASSWORD]@db.[staging-ref].supabase.co:5432/postgres"

# Safety verification check:
if [[ "$STAGING_DATABASE_URL" == *"xjragvyzlailmtfwjfnm"* ]]; then
    echo "FATAL CRITICAL ERROR: Connection string points to PRODUCTION! Aborting immediately."
    exit 1
fi

echo "Staging database target verified. Connecting..."
psql "$STAGING_DATABASE_URL" -c "SELECT current_database(), current_user, inet_server_addr();"
```

---

### Step 3: Execute Alembic Baseline Migrations
Initialize the schema and create all 50 tables:

```bash
cd backend

# Execute Alembic migration using the staging direct connection
DATABASE_URL="$STAGING_DATABASE_URL" alembic upgrade head

# Verify table count in staging public schema
psql "$STAGING_DATABASE_URL" -c "
SELECT count(*) AS total_tables 
FROM information_schema.tables 
WHERE table_schema = 'public';
"
# Expected output: >= 50

# Verify Alembic stamp
psql "$STAGING_DATABASE_URL" -c "SELECT version_num FROM alembic_version;"
# Expected output: 0002_add_otp_challenges
```

---

### Step 4: Apply PostgreSQL Row Level Security (RLS)
Execute the idempotent defense-in-depth RLS migration:

```bash
# 1. Take logical snapshot before applying RLS
pg_dump "$STAGING_DATABASE_URL" -Fc -f "staging_pre_rls_backup.dump"
echo "Pre-RLS snapshot created: staging_pre_rls_backup.dump"

# 2. Apply RLS Migration (wrapped in transaction)
psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -f ../docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql

# 3. Verify all 50 application tables + alembic_version have RLS enabled
psql "$STAGING_DATABASE_URL" -c "
SELECT count(*) AS rls_enabled_tables 
FROM pg_tables 
WHERE schemaname = 'public' AND rowsecurity = true;
"
# Expected output: 51 (50 application tables + alembic_version)

# 4. Verify helper functions exist and have execution grants
psql "$STAGING_DATABASE_URL" -c "
SELECT routine_name, routine_type 
FROM information_schema.routines 
WHERE routine_schema = 'public' AND routine_name IN ('current_org_id', 'is_super_admin');
"
```

---

### Step 5: Execute Automated RLS Integration Tests
Validate tenant boundary enforcement against live staging PostgreSQL:

```bash
export POSTGRES_TEST_URL="$STAGING_DATABASE_URL"
python -m pytest tests/test_postgresql_rls_validation.py -v --tb=short

# Expected output: 17 passed, 0 failed, 0 errors
```

---

### Step 6: Deploy Render Staging Services via Blueprint
1. Log into [Render Dashboard](https://dashboard.render.com).
2. Navigate to **Blueprints -> New Blueprint Instance**.
3. Select the repository: `AGENTGUARD`.
4. Branch: `staging` (or `main`).
5. Blueprint Spec File Path: `render.staging.yaml`.
6. Render will parse the spec and propose 4 services:
   - `agentguard-staging-redis` (Key-Value)
   - `agentguard-staging-backend` (Web Service)
   - `agentguard-staging-worker` (Background Worker)
   - `agentguard-staging-beat` (Background Worker)
7. Click **Apply Blueprint**.
8. Navigate to **Environment Groups -> agentguard-staging-shared**:
   Inject the staging secrets (additionally configure `AGENTGUARD_ALLOW_LOCAL_TOOLS=false`, `AGENTGUARD_ALLOW_LOCAL_SANDBOX=false`, optional `AGENTGUARD_PASSPORT_PRIVATE_KEY`, and test-mode `STRIPE_*` / `RAZORPAY_*` keys if testing live billing webhooks):
   - `DATABASE_URL`: `postgresql://postgres.[staging-ref]:[STAGING_DB_PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require` (without `?pgbouncer=true`)
   - `SECRET_KEY`: Value of `$STAGING_SECRET_KEY`
   - `LOCAL_AES_MASTER_KEY`: Value of `$STAGING_LOCAL_AES_KEY`
   - `SUPABASE_URL`: `https://[staging-ref].supabase.co`
   - `SUPABASE_PUBLISHABLE_KEY`: `sb_publishable_[staging-anon-key]`
   - `SUPABASE_JWT_SECRET`: `[staging-jwt-secret]`
   - `SUPABASE_SERVICE_ROLE_KEY`: `sb_secret_[staging-service-key]`
   - `CORS_ORIGINS`: `https://agentguard-staging.vercel.app` (or comma-separated staging custom domain if provisioned)
   - `TRUSTED_HOSTS`: `agentguard-staging-backend.onrender.com,localhost,127.0.0.1`
   - `EMAIL_PROVIDER`: `MOCK`
   - `ALLOW_LOCAL_LOGIN`: `true`
   - `RATE_LIMIT_ENABLED`: `true`
   - `RATE_LIMIT_STORAGE_BACKEND`: `REDIS`
   - `BILLING_WEBHOOK_VERIFICATION_MANDATORY`: `true`
9. Trigger deployment of all 4 services.

---

### Step 7: Verify Render Service Health
Test live backend health probes:

```bash
export STAGING_BACKEND_URL="https://agentguard-staging-backend.onrender.com"

# 1. Test basic root status
curl -s "$STAGING_BACKEND_URL/api/health" | jq .
# Expected: {"platform": "AGENTGUARD", "status": "RUNNING", ...}

# 2. Test DB readiness LB probe (database-only check)
curl -s "$STAGING_BACKEND_URL/health/ready" | jq .
# Expected: {"status": "READY", "database": "CONNECTED", ...}

# 3. Test liveness check
curl -s "$STAGING_BACKEND_URL/health/live" | jq .
# Expected: {"status": "ALIVE", "process": "RUNNING", ...}

# 4. Test authenticated composite readiness gate (DB + Redis + Rate Limiter + Worker)
curl -s -H "Authorization: Bearer $STAGING_ADMIN_JWT" "$STAGING_BACKEND_URL/api/system/readiness" | jq .
# Expected: {"status": "READY", "checks": {"database": "CONNECTED", "redis_broker": "HEALTHY", "rate_limiter": "HEALTHY", "celery_worker": "HEALTHY", ...}}
```

---

### Step 8: Deploy Vercel Staging Frontend
1. Log into [Vercel Dashboard](https://vercel.com/dashboard).
2. Create or link project: `agentguard-frontend`.
3. Set Production/Staging Branch: `staging`.
4. Inject Staging Environment Variables:
   - `NEXT_PUBLIC_SITE_URL`: `https://agentguard-staging.vercel.app`
   - `NEXT_PUBLIC_API_URL`: `https://agentguard-staging-backend.onrender.com/api`
   - `NEXT_PUBLIC_WS_URL`: `wss://agentguard-staging-backend.onrender.com/ws`
   - `NEXT_PUBLIC_SUPABASE_URL`: `https://[staging-ref].supabase.co`
   - `NEXT_PUBLIC_SUPABASE_ANON_KEY`: `sb_publishable_[staging-anon-key]`
5. Trigger staging deployment.
6. Verify deployment finishes with status **Ready**.

---

### Step 9: Live Distributed Rate Limiting & Outage Drills
Validate real distributed rate limiting and fail-closed security against live staging:

```bash
# 1. Verify Rate Limiting Exhaustion (5 attempts on /auth/login)
for i in {1..5}; do
  curl -s -o /dev/null -w "%{http_code}\n" -X POST "$STAGING_BACKEND_URL/api/v1/auth/login" \
    -H "Content-Type: application/json" \
    -d '{"email":"probe@agentguard.io","password":"wrong"}'
done
# Expected: 401, 401, 401, 401, 401

# 6th request must return HTTP 429
curl -s -i -X POST "$STAGING_BACKEND_URL/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email":"probe@agentguard.io","password":"wrong"}' | grep -E "HTTP|Retry-After|X-RateLimit"
# Expected: HTTP/1.1 429 Too Many Requests, X-RateLimit-Remaining: 0

# 2. Execute Staging Redis Outage Drill
# In Render Dashboard -> agentguard-staging-redis -> Settings -> Suspend Service
# Immediately probe auth endpoint:
curl -s -i -X POST "$STAGING_BACKEND_URL/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email":"probe@agentguard.io","password":"wrong"}' | grep -E "HTTP|X-RateLimit-Degraded"
# Expected: HTTP/1.1 503 Service Unavailable, X-RateLimit-Degraded: fail_closed

# Probe public business endpoint (fail-open):
curl -s -o /dev/null -w "%{http_code}\n" "$STAGING_BACKEND_URL/api/v1/agents"
# Expected: 200 or 401 (fails open, not 503)

# Resume Redis service in Render dashboard
```

---

## 4. Emergency Rollback Procedures

### Layer 1: PostgreSQL RLS Rollback
If RLS policies block legitimate background jobs or queries:
```bash
psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -f ../docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls_rollback.sql

# Verify RLS disabled
psql "$STAGING_DATABASE_URL" -c "
SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND rowsecurity = true;
"
# Expected: 0
```

### Layer 2: Render Staging Services Rollback
If a deployment defect is identified in staging backend or workers:
1. In Render Dashboard, select `agentguard-staging-backend`.
2. Navigate to **Deploys -> Previous Passing Deploy -> Rollback**.
3. Repeat for `agentguard-staging-worker` and `agentguard-staging-beat`.

### Layer 3: Vercel Frontend Rollback
1. In Vercel Dashboard, navigate to **Deployments**.
2. Select previous stable deployment.
3. Click **Promote to Staging / Assign Domain**.

---

## 5. Post-Deployment Sign-Off Gate

| Gate # | Milestone | Sign-Off Criteria | Owner Verification |
|:---:|:---|:---|:---:|
| **G1** | Staging Database Isolation | Zero shared connections with production verified via host string. | [ ] |
| **G2** | Schema & RLS Execution | 50 app tables + `alembic_version` created; RLS enabled on 51 (`rowsecurity = true`); 17 RLS integration tests pass (`test_postgresql_rls_validation.py`). | [ ] |
| **G3** | Render Service Health | Backend, worker, beat, and redis all show green/active status. | [ ] |
| **G4** | Distributed Rate Limiting | 429 quota exhaustion and 503 fail-closed verified live. | [ ] |
| **G5** | Vercel Frontend Integration | Staging dashboard renders; login flow connects to staging backend. | [ ] |
| **G6** | Zero Secret Leakage | No plaintext secrets in logs, reports, or version control. | [ ] |
