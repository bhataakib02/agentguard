"""
AGENTGUARD Checkpoint 1.5 Remediation Verification Suite
Tests (offline/mocked/static SQLite & static file inspection — NOT live cloud DB/Redis):
- Task 2: Static inspection of docs/proposed_migrations/20261125010000_idempotent_defense_in_depth_rls.sql
- Task 3: Staging billing webhook fail-closed enforcement, Stripe timestamp expiration, & replay idempotency
- Task 4: Backend staging CORS origins, strict CORS_ORIGIN_REGEX, and TRUSTED_HOSTS isolation
- Task 5: Alembic revision consistency & dependency parity
"""

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from config import Settings, settings
from core.rate_limiter import RateLimitingMiddleware
from database import SessionLocal
from main import app
import models

client = TestClient(app)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
RLS_SQL_PATH = REPO_ROOT / "docs" / "proposed_migrations" / "20261125010000_idempotent_defense_in_depth_rls.sql"


class TestCheckpoint15BillingWebhooks:
    """Task 3: Staging & Production billing webhook security and replay protection (SQLite-backed)."""

    @classmethod
    def setup_class(cls):
        from bootstrap import ensure_canonical_plans
        cls.db = SessionLocal()
        ensure_canonical_plans(cls.db)
        cls.org = models.Organization(
            name=f"Billing Chk15 {uuid.uuid4().hex[:6]}",
            slug=f"billing-chk15-{uuid.uuid4().hex[:6]}",
            status="ACTIVE",
        )
        cls.db.add(cls.org)
        cls.db.commit()
        cls.db.refresh(cls.org)

    @classmethod
    def teardown_class(cls):
        try:
            cls.db.query(models.AuditLog).filter(models.AuditLog.org_id == cls.org.id).delete()
            cls.db.query(models.License).filter(models.License.org_id == cls.org.id).delete()
            cls.db.query(models.Organization).filter(models.Organization.id == cls.org.id).delete()
            cls.db.commit()
        finally:
            cls.db.close()

    def _stripe_sig(self, secret: str, ts: int, payload: bytes) -> str:
        signed = f"{ts}.".encode("utf-8") + payload
        digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
        return f"t={ts},v1={digest}"

    def _razorpay_sig(self, secret: str, payload: bytes) -> str:
        return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()

    def test_01_staging_requires_webhook_secrets_even_without_flag(self):
        payload = json.dumps({
            "id": f"evt_no_sec_{uuid.uuid4().hex[:6]}",
            "type": "checkout.session.completed",
            "data": {"object": {"client_reference_id": str(self.org.id), "metadata": {"plan_id": "ENTERPRISE"}}},
        }).encode("utf-8")

        with patch.object(settings, "ENVIRONMENT", "staging"):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("STRIPE_WEBHOOK_SECRET", None)
                os.environ.pop("RAZORPAY_WEBHOOK_SECRET", None)
                os.environ.pop("BILLING_WEBHOOK_VERIFICATION_MANDATORY", None)

                r_stripe = client.post("/api/billing/webhook/stripe", content=payload, headers={"Content-Type": "application/json"})
                assert r_stripe.status_code == 500
                assert "secret is not configured" in r_stripe.json()["detail"]

                r_rzp = client.post("/api/billing/webhook/razorpay", content=payload, headers={"Content-Type": "application/json"})
                assert r_rzp.status_code == 500
                assert "secret is not configured" in r_rzp.json()["detail"]

        self.db.expire_all()
        assert self.org.plan_id == "FREE"

    def test_02_staging_stripe_rejects_expired_and_future_timestamps_without_mutation(self):
        secret = "whsec_staging_replay_secret_1234"
        payload = json.dumps({
            "id": f"evt_ts_{uuid.uuid4().hex[:6]}",
            "type": "checkout.session.completed",
            "data": {"object": {"client_reference_id": str(self.org.id), "metadata": {"plan_id": "ENTERPRISE"}}},
        }).encode("utf-8")

        now = int(time.time())
        with patch.object(settings, "ENVIRONMENT", "staging"):
            with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": secret}, clear=False):
                # Expired (10 minutes old > 300s default tolerance)
                old_sig = self._stripe_sig(secret, now - 600, payload)
                r_old = client.post(
                    "/api/billing/webhook/stripe",
                    content=payload,
                    headers={"Content-Type": "application/json", "Stripe-Signature": old_sig},
                )
                assert r_old.status_code == 400
                assert "Expired Stripe webhook timestamp" in r_old.json()["detail"]

                # Future timestamp (+600s > 300s tolerance)
                future_sig = self._stripe_sig(secret, now + 600, payload)
                r_future = client.post(
                    "/api/billing/webhook/stripe",
                    content=payload,
                    headers={"Content-Type": "application/json", "Stripe-Signature": future_sig},
                )
                assert r_future.status_code == 400
                assert "Expired Stripe webhook timestamp" in r_future.json()["detail"]

                # Non-numeric timestamp with matching HMAC must fail cleanly
                bad_ts_sig = hmac.new(secret.encode("utf-8"), b"abc." + payload, hashlib.sha256).hexdigest()
                r_bad_ts = client.post(
                    "/api/billing/webhook/stripe",
                    content=payload,
                    headers={"Content-Type": "application/json", "Stripe-Signature": f"t=abc,v1={bad_ts_sig}"},
                )
                assert r_bad_ts.status_code == 400

        self.db.expire_all()
        assert self.org.plan_id == "FREE"

    def test_03_staging_stripe_and_razorpay_valid_signature_and_deep_replay_protection(self):
        stripe_secret = "whsec_staging_valid_5678"
        rzp_secret = "rzp_staging_valid_5678"

        # Seed >55 historical LICENSE_PROVISIONED entries to prove removal of the previous .limit(50) blind spot
        early_event_id = f"evt_early_{uuid.uuid4().hex[:8]}"
        self.db.add(models.AuditLog(
            org_id=self.org.id,
            event_type="LICENSE_PROVISIONED",
            actor_type="SYSTEM",
            actor_id="SYSTEM_BILLING_GATEWAY",
            action="PLAN_UPGRADED_AND_LICENSE_RENEWED",
            resource="license:STARTER",
            result="SUCCESS",
            metadata_json={"event_id": early_event_id, "plan_id": "STARTER"},
        ))
        for idx in range(55):
            self.db.add(models.AuditLog(
                org_id=self.org.id,
                event_type="LICENSE_PROVISIONED",
                actor_type="SYSTEM",
                actor_id="SYSTEM_BILLING_GATEWAY",
                action="PLAN_UPGRADED_AND_LICENSE_RENEWED",
                resource="license:STARTER",
                result="SUCCESS",
                metadata_json={"event_id": f"evt_pad_{idx}_{uuid.uuid4().hex[:4]}", "plan_id": "STARTER"},
            ))
        self.db.commit()

        replay_payload = json.dumps({
            "id": early_event_id,
            "type": "checkout.session.completed",
            "data": {"object": {"client_reference_id": str(self.org.id), "metadata": {"plan_id": "ENTERPRISE"}}},
        }).encode("utf-8")

        fresh_stripe_id = f"evt_fresh_{uuid.uuid4().hex[:8]}"
        fresh_stripe_payload = json.dumps({
            "id": fresh_stripe_id,
            "type": "checkout.session.completed",
            "data": {"object": {"client_reference_id": str(self.org.id), "metadata": {"plan_id": "STARTER"}}},
        }).encode("utf-8")

        now = int(time.time())
        with patch.object(settings, "ENVIRONMENT", "staging"):
            with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": stripe_secret, "RAZORPAY_WEBHOOK_SECRET": rzp_secret}, clear=False):
                # 1. Early event (>55 entries deep) is still detected as duplicate
                sig_replay = self._stripe_sig(stripe_secret, now, replay_payload)
                r_dup_deep = client.post(
                    "/api/billing/webhook/stripe",
                    content=replay_payload,
                    headers={"Content-Type": "application/json", "Stripe-Signature": sig_replay},
                )
                assert r_dup_deep.status_code == 200
                assert r_dup_deep.json().get("duplicate") is True
                self.db.expire_all()
                assert self.org.plan_id == "FREE"

                # 2. Key-rotation multi-v1 header with one valid signature succeeds
                signed_fresh = f"{now}.".encode("utf-8") + fresh_stripe_payload
                good_v1 = hmac.new(stripe_secret.encode("utf-8"), signed_fresh, hashlib.sha256).hexdigest()
                r_ok = client.post(
                    "/api/billing/webhook/stripe",
                    content=fresh_stripe_payload,
                    headers={"Content-Type": "application/json", "Stripe-Signature": f"t={now},v1=0000deadbeef,v1={good_v1}"},
                )
                assert r_ok.status_code == 200
                assert r_ok.json().get("received") is True
                self.db.expire_all()
                assert self.org.plan_id == "STARTER"

                # 3. Razorpay valid vs invalid vs duplicate in staging
                rzp_id = f"pay_stg_{uuid.uuid4().hex[:8]}"
                rzp_payload = json.dumps({
                    "id": f"evt_rzp_{uuid.uuid4().hex[:6]}",
                    "event": "order.paid",
                    "payload": {"payment": {"entity": {"id": rzp_id, "notes": {"org_id": str(self.org.id), "plan_id": "PROFESSIONAL"}}}},
                }).encode("utf-8")

                r_rzp_bad = client.post(
                    "/api/billing/webhook/razorpay",
                    content=rzp_payload,
                    headers={"Content-Type": "application/json", "X-Razorpay-Signature": "deadbeef"},
                )
                assert r_rzp_bad.status_code == 400

                rzp_sig = self._razorpay_sig(rzp_secret, rzp_payload)
                r_rzp_ok = client.post(
                    "/api/billing/webhook/razorpay",
                    content=rzp_payload,
                    headers={"Content-Type": "application/json", "X-Razorpay-Signature": rzp_sig},
                )
                assert r_rzp_ok.status_code == 200
                assert r_rzp_ok.json().get("duplicate") is not True
                self.db.expire_all()
                assert self.org.plan_id == "PROFESSIONAL"

                r_rzp_dup = client.post(
                    "/api/billing/webhook/razorpay",
                    content=rzp_payload,
                    headers={"Content-Type": "application/json", "X-Razorpay-Signature": rzp_sig},
                )
                assert r_rzp_dup.status_code == 200
                assert r_rzp_dup.json().get("duplicate") is True


class TestCheckpoint15BackendCORSAndIsolation:
    """Task 4: Backend CORS, CORS_ORIGIN_REGEX, and TRUSTED_HOSTS staging isolation."""

    def _base_staging_env(self):
        return {
            "ENVIRONMENT": "staging",
            "SECRET_KEY": "s" * 64,
            "DATABASE_URL": "postgresql://postgres:pw@db.stagingisolated01.supabase.co:5432/postgres",
            "SUPABASE_URL": "https://stagingisolated01.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_staging_isolated_01",
            "SUPABASE_JWT_SECRET": "staging-jwt-secret-minimum-32-chars",
        }

    def test_01_staging_defaults_disable_permissive_cors_regex_and_localhost(self):
        with patch.dict(os.environ, self._base_staging_env(), clear=True):
            s = Settings()
            assert s.CORS_ORIGINS == ["https://agentguard-staging.vercel.app"]
            assert s.CORS_ORIGIN_REGEX is None
            assert "http://localhost:3000" not in s.CORS_ORIGINS
            assert "agentguard-staging-backend.onrender.com" in s.TRUSTED_HOSTS
            assert "agentguard-backend.onrender.com" not in s.TRUSTED_HOSTS

    def test_02_staging_rejects_wildcard_or_prod_cors_and_trusted_hosts(self):
        bad_cases = [
            {"CORS_ORIGINS": "*"},
            {"CORS_ORIGINS": "https://agentguard.vercel.app"},
            {"CORS_ORIGINS": "https://agentguard-staging.vercel.app,https://agentguard-beta-ten.vercel.app"},
            {"CORS_ORIGIN_REGEX": r"^https://([a-zA-Z0-9_-]+\.)?vercel\.app$"},
            {"CORS_ORIGIN_REGEX": ".*"},
            {"TRUSTED_HOSTS": "*"},
            {"TRUSTED_HOSTS": "agentguard-staging-backend.onrender.com,agentguard-backend.onrender.com"},
            {"TRUSTED_HOSTS": "agentguard-spfg.onrender.com"},
        ]
        for override in bad_cases:
            env = {**self._base_staging_env(), **override}
            with patch.dict(os.environ, env, clear=True):
                with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                    Settings()

    def test_03_staging_allows_narrow_preview_regex_and_enforces_middleware_cors(self):
        env = {
            **self._base_staging_env(),
            "CORS_ORIGINS": "https://agentguard-staging.vercel.app",
            "CORS_ORIGIN_REGEX": r"^https://agentguard-staging-[a-z0-9-]+\.vercel\.app$",
        }
        with patch.dict(os.environ, env, clear=True):
            s = Settings()

        mini_app = FastAPI()
        mini_app.add_middleware(RateLimitingMiddleware)
        mini_app.add_middleware(
            CORSMiddleware,
            allow_origins=s.CORS_ORIGINS,
            allow_origin_regex=s.CORS_ORIGIN_REGEX,
            allow_credentials=True,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
        )

        @mini_app.get("/api/ping")
        def _ping():
            return {"ok": True}

        mini_client = TestClient(mini_app)
        with patch.object(settings, "RATE_LIMIT_ENABLED", False):
            # Allowed explicit staging origin
            r1 = mini_client.get("/api/ping", headers={"Origin": "https://agentguard-staging.vercel.app"})
            assert r1.status_code == 200
            assert r1.headers.get("access-control-allow-origin") == "https://agentguard-staging.vercel.app"

            # Allowed narrowed preview origin
            r2 = mini_client.get("/api/ping", headers={"Origin": "https://agentguard-staging-pr42.vercel.app"})
            assert r2.status_code == 200
            assert r2.headers.get("access-control-allow-origin") == "https://agentguard-staging-pr42.vercel.app"

            # Disallowed production & unrelated Vercel origins must get NO allow-origin
            for bad_origin in ("https://agentguard.vercel.app", "https://agentguard-beta-ten.vercel.app", "https://evil-tenant.vercel.app"):
                r_bad = mini_client.get("/api/ping", headers={"Origin": bad_origin})
                assert r_bad.headers.get("access-control-allow-origin") is None

    def test_04_production_defaults_remain_unchanged(self):
        env = {
            "ENVIRONMENT": "production",
            "SECRET_KEY": "p" * 64,
            "DATABASE_URL": "postgresql://postgres:pw@db.xjragvyzlailmtfwjfnm.supabase.co:5432/postgres",
            "SUPABASE_URL": "https://xjragvyzlailmtfwjfnm.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_ShxAT_hZy_0hMbhdceiw0A_7zB8Xjmq",
            "SUPABASE_JWT_SECRET": "prod-jwt-secret-32-chars-minimum",
        }
        with patch.dict(os.environ, env, clear=True):
            s = Settings()
            assert "https://agentguard.vercel.app" in s.CORS_ORIGINS
            assert "https://agentguard-beta-ten.vercel.app" in s.CORS_ORIGINS
            assert s.CORS_ORIGIN_REGEX is None
            assert "agentguard-backend.onrender.com" in s.TRUSTED_HOSTS


class TestCheckpoint15RLSSQLAndAlembicConsistency:
    """Tasks 2 & 5: Static PostgreSQL RLS SQL checks and Alembic/runbook parity checks."""

    def test_01_static_rls_sql_covers_all_50_tables_alembic_version_and_provenance(self):
        rls_sql = RLS_SQL_PATH.read_text(encoding="utf-8")

        # Parse all 50 Alembic table names
        m1 = (BACKEND_DIR / "alembic" / "versions" / "0001_initial_canonical_schema.py").read_text(encoding="utf-8")
        m2 = (BACKEND_DIR / "alembic" / "versions" / "0002_add_otp_challenges_table.py").read_text(encoding="utf-8")
        alembic_tables = set(re.findall(r"op\.create_table\(\s*'([a-z0-9_]+)'", m1 + "\n" + m2))
        assert len(alembic_tables) == 50

        rls_tables = set()
        for arr in re.findall(r"ARRAY\[(.*?)\]", rls_sql, re.S):
            rls_tables.update(re.findall(r"'([a-z0-9_]+)'", arr))
        rls_tables.update(re.findall(r"ALTER TABLE(?:\s+IF EXISTS)?\s+public\.([a-z0-9_]+)", rls_sql))
        assert alembic_tables.issubset(rls_tables)

        # Verify no blind FORCE ROW LEVEL SECURITY statement exists in executable SQL
        executable_sql = "\n".join(
            line for line in rls_sql.splitlines() if not line.lstrip().startswith("--")
        )
        assert "FORCE ROW LEVEL SECURITY" not in executable_sql.upper()

        # Verify alembic_version hardening & revocation after GRANT ALL TO authenticated
        assert "public.alembic_version" in rls_sql
        assert "REVOKE ALL ON public.alembic_version FROM anon, authenticated;" in rls_sql
        assert rls_sql.index("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO authenticated;") < rls_sql.index(
            "REVOKE ALL ON public.alembic_version FROM anon, authenticated;"
        )

        # Verify provenance_events validates delegated_agent_id ownership
        assert "public.provenance_events.delegated_agent_id IS NULL" in rls_sql

    def test_02_alembic_head_revision_and_requirements_parity(self):
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        assert script.get_heads() == ["0002_add_otp_challenges"]

        req_lines = [line.strip().lower() for line in (BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()]
        assert any(line.startswith("alembic") for line in req_lines)

        for rel in (
            "docs/security/AGENTGUARD_STAGING_RLS_MIGRATION_RUNBOOK.md",
            "docs/deployment/AGENTGUARD_STAGING_DEPLOYMENT_RUNBOOK.md",
            "docs/deployment/AGENTGUARD_STAGING_PROVISIONING_CHECKLIST.md",
        ):
            doc_text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            assert "0002_add_otp_challenges_table`" not in doc_text
            assert "Expected: 0002_add_otp_challenges_table" not in doc_text
            assert "Expected output: 0002_add_otp_challenges_table" not in doc_text
