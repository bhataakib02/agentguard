"""
Checkpoint 1.8 Automated Security Remediation Tests
Covers:
- RSK-16: TrustedHostMiddleware enforcement, host spoofing resistance, Render health probe behavior, config validation
- RSK-17: Security headers across normal and error responses, HSTS conditional enforcement, CSP parity
- RSK-18: Billing simulation strict environment gating, fallback checkout URL validation, entitlements, tenant isolation, audit logging
"""

import os
import sys
import uuid
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import Settings, settings
from database import SessionLocal
from main import app
from core.security import create_access_token
from core.rate_limiter import rate_limiter, MemorySlidingWindowEngine
import models


class TestCheckpoint18SecurityRemediation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SessionLocal()
        from bootstrap import ensure_canonical_plans
        ensure_canonical_plans(cls.db)

        suffix = uuid.uuid4().hex[:8]
        cls.org_a = models.Organization(
            name=f"CHK18 Billing Org A {suffix}",
            domain=f"chk18-a-{suffix}.example.local",
            status="ACTIVE",
        )
        cls.org_b = models.Organization(
            name=f"CHK18 Billing Org B {suffix}",
            domain=f"chk18-b-{suffix}.example.local",
            status="ACTIVE",
        )
        cls.db.add_all([cls.org_a, cls.org_b])
        cls.db.flush()

        cls.lic_a = models.License(org_id=cls.org_a.id, plan_id="FREE", status="ACTIVE")
        cls.lic_b = models.License(org_id=cls.org_b.id, plan_id="FREE", status="ACTIVE")
        cls.db.add_all([cls.lic_a, cls.lic_b])

        cls.admin_a = models.User(
            org_id=cls.org_a.id,
            email=f"admin_a_{suffix}@chk18.local",
            full_name="CHK18 Admin A",
            role="ADMIN",
            status="ACTIVE",
        )
        cls.viewer_a = models.User(
            org_id=cls.org_a.id,
            email=f"viewer_a_{suffix}@chk18.local",
            full_name="CHK18 Viewer A",
            role="VIEWER",
            status="ACTIVE",
        )
        cls.admin_b = models.User(
            org_id=cls.org_b.id,
            email=f"admin_b_{suffix}@chk18.local",
            full_name="CHK18 Admin B",
            role="ADMIN",
            status="ACTIVE",
        )
        cls.db.add_all([cls.admin_a, cls.viewer_a, cls.admin_b])
        cls.db.commit()
        cls.db.refresh(cls.org_a)
        cls.db.refresh(cls.org_b)
        cls.db.refresh(cls.admin_a)
        cls.db.refresh(cls.viewer_a)
        cls.db.refresh(cls.admin_b)

        cls.hdr_admin_a = {
            "Authorization": f"Bearer {create_access_token(str(cls.admin_a.id), email=cls.admin_a.email, role='ADMIN')}"
        }
        cls.hdr_viewer_a = {
            "Authorization": f"Bearer {create_access_token(str(cls.viewer_a.id), email=cls.viewer_a.email, role='VIEWER')}"
        }
        cls.hdr_admin_b = {
            "Authorization": f"Bearer {create_access_token(str(cls.admin_b.id), email=cls.admin_b.email, role='ADMIN')}"
        }

    @classmethod
    def tearDownClass(cls):
        try:
            org_ids = [cls.org_a.id, cls.org_b.id]
            user_ids = [cls.admin_a.id, cls.viewer_a.id, cls.admin_b.id]
            cls.db.query(models.Session).filter(models.Session.user_id.in_(user_ids)).delete(synchronize_session=False)
            cls.db.query(models.AuditLog).filter(models.AuditLog.org_id.in_(org_ids)).delete(synchronize_session=False)
            cls.db.query(models.User).filter(models.User.id.in_(user_ids)).delete(synchronize_session=False)
            cls.db.query(models.License).filter(models.License.org_id.in_(org_ids)).delete(synchronize_session=False)
            cls.db.query(models.Organization).filter(models.Organization.id.in_(org_ids)).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    def setUp(self):
        self._orig_env = settings.ENVIRONMENT
        self._orig_trusted = list(settings.TRUSTED_HOSTS)
        self._orig_cors = list(settings.CORS_ORIGINS)
        self._orig_sandbox_base = getattr(settings, "BILLING_SANDBOX_CHECKOUT_BASE_URL", "")
        self.client = TestClient(app)

    def tearDown(self):
        settings.ENVIRONMENT = self._orig_env
        settings.TRUSTED_HOSTS = self._orig_trusted
        settings.CORS_ORIGINS = self._orig_cors
        settings.BILLING_SANDBOX_CHECKOUT_BASE_URL = self._orig_sandbox_base
        self.db.rollback()

    # =========================================================================
    # RSK-16: TrustedHostMiddleware & Config Validation
    # =========================================================================
    def test_rsk16_trusted_host_allows_valid_local_and_rejects_disallowed_hosts(self):
        res_ok = self.client.get("/health/live", headers={"Host": "localhost:8000"})
        self.assertEqual(res_ok.status_code, 200)

        res_ipv6 = self.client.get("/health/live", headers={"Host": "[::1]:8000"})
        self.assertEqual(res_ipv6.status_code, 200)

        for malicious_host in (
            "evil.attacker.com",
            "localhost@evil.com",
            "agentguard-backend.onrender.com",
            "bad host",
            "",
        ):
            res_bad = self.client.get("/api/health", headers={"Host": malicious_host})
            self.assertEqual(res_bad.status_code, 400, f"Expected 400 for Host={malicious_host!r}")
            self.assertIn("Invalid host header", res_bad.text)

    def test_rsk16_ignores_x_forwarded_host_spoofing(self):
        settings.ENVIRONMENT = "staging"
        settings.TRUSTED_HOSTS = ["agentguard-staging-backend.onrender.com", "localhost", "testserver"]

        res_spoof = self.client.get(
            "/api/health",
            headers={
                "Host": "evil.attacker.com",
                "X-Forwarded-Host": "agentguard-staging-backend.onrender.com",
            },
        )
        self.assertEqual(res_spoof.status_code, 400)

        res_staging = self.client.get(
            "/api/health",
            headers={"Host": "agentguard-staging-backend.onrender.com"},
        )
        self.assertEqual(res_staging.status_code, 200)

        res_prod_on_staging = self.client.get(
            "/api/health",
            headers={"Host": "agentguard-backend.onrender.com"},
        )
        self.assertEqual(res_prod_on_staging.status_code, 400)

    def test_rsk16_health_probe_allows_internal_private_ip_but_rejects_external_or_api_private_ip(self):
        settings.ENVIRONMENT = "staging"
        settings.TRUSTED_HOSTS = ["agentguard-staging-backend.onrender.com"]

        res_probe_ok = self.client.get("/health/ready", headers={"Host": "10.0.12.45:10000"})
        self.assertEqual(res_probe_ok.status_code, 200)

        res_probe_evil = self.client.get("/health/ready", headers={"Host": "evil.attacker.com"})
        self.assertEqual(res_probe_evil.status_code, 400)

        res_api_private_ip = self.client.get("/api/health", headers={"Host": "10.0.12.45:10000"})
        self.assertEqual(res_api_private_ip.status_code, 400)

    def test_rsk16_config_disallows_wildcards_and_cross_env_hosts(self):
        s_dev = Settings()
        self.assertNotIn("*", s_dev.TRUSTED_HOSTS)
        self.assertIn("localhost", s_dev.TRUSTED_HOSTS)

        with patch.dict(
            os.environ,
            {
                "ENVIRONMENT": "production",
                "SECRET_KEY": "a" * 64,
                "DATABASE_URL": "postgresql://postgres:pw@db.example.supabase.co:5432/postgres",
                "TRUSTED_HOSTS": "*",
            },
            clear=False,
        ):
            with self.assertRaises(RuntimeError):
                Settings()

        with patch.dict(
            os.environ,
            {
                "ENVIRONMENT": "production",
                "SECRET_KEY": "a" * 64,
                "DATABASE_URL": "postgresql://postgres:pw@db.example.supabase.co:5432/postgres",
                "TRUSTED_HOSTS": "agentguard-staging-backend.onrender.com",
            },
            clear=False,
        ):
            with self.assertRaises(RuntimeError):
                Settings()

    # =========================================================================
    # RSK-17: Security Headers & HSTS Conditions
    # =========================================================================
    def test_rsk17_security_headers_on_normal_and_error_responses(self):
        res_ok = self.client.get("/api/health")
        self.assertEqual(res_ok.status_code, 200)
        for res in (
            res_ok,
            self.client.get("/api/health", headers={"Host": "evil.attacker.com"}),  # 400 from TrustedHost
            self.client.get("/api/billing/subscription"),  # 401
        ):
            self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(res.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
            self.assertEqual(res.headers.get("Permissions-Policy"), "camera=(), microphone=(), geolocation=()")
            csp = res.headers.get("Content-Security-Policy", "")
            self.assertIn("default-src 'none'", csp)
            self.assertIn("frame-ancestors 'none'", csp)
            # Local HTTP testing must NOT emit HSTS
            self.assertIsNone(res.headers.get("Strict-Transport-Security"))

    def test_rsk17_hsts_emitted_only_for_cloud_https_and_429_preserves_headers(self):
        settings.ENVIRONMENT = "staging"
        settings.TRUSTED_HOSTS = ["agentguard-staging-backend.onrender.com", "testserver"]

        res_https = self.client.get(
            "/api/health",
            headers={
                "Host": "agentguard-staging-backend.onrender.com",
                "X-Forwarded-Proto": "https",
            },
        )
        self.assertEqual(res_https.status_code, 200)
        self.assertEqual(
            res_https.headers.get("Strict-Transport-Security"),
            "max-age=31536000; includeSubDomains",
        )

        # Verify both 503 (fail-closed) and 429 rate-limited responses retain CORS and Security headers
        orig_enabled = settings.RATE_LIMIT_ENABLED
        orig_pub_limit = settings.RATE_LIMIT_PUBLIC_LIMIT
        orig_storage = rate_limiter._storage_backend
        try:
            settings.RATE_LIMIT_ENABLED = True

            req_headers = {
                "Origin": "http://localhost:3000",
                "Host": "agentguard-staging-backend.onrender.com",
                "X-Forwarded-Proto": "https",
                "x-test-rate-limit": "1",
                "X-Forwarded-For": "198.51.100.210",
            }
            # 1. Fail-closed 503 when Redis is unavailable on /auth/login
            res_503 = self.client.post(
                "/api/auth/login",
                json={"email": "probe@example.com", "password": "bad"},
                headers=req_headers,
            )
            self.assertEqual(res_503.status_code, 503)
            self.assertEqual(res_503.headers.get("Access-Control-Allow-Origin"), "http://localhost:3000")
            self.assertEqual(res_503.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(res_503.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                res_503.headers.get("Strict-Transport-Security"),
                "max-age=31536000; includeSubDomains",
            )

            # 2. HTTP 429 with MemorySlidingWindowEngine on /api/agents
            rate_limiter._storage_backend = "MEMORY"
            settings.RATE_LIMIT_PUBLIC_LIMIT = 1
            rate_limiter._memory_engine.clear()

            _ = self.client.get("/api/agents", headers=req_headers)
            res_429 = self.client.get("/api/agents", headers=req_headers)
            self.assertEqual(res_429.status_code, 429)
            self.assertEqual(res_429.headers.get("Access-Control-Allow-Origin"), "http://localhost:3000")
            self.assertEqual(res_429.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(res_429.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                res_429.headers.get("Strict-Transport-Security"),
                "max-age=31536000; includeSubDomains",
            )
        finally:
            settings.RATE_LIMIT_ENABLED = orig_enabled
            settings.RATE_LIMIT_PUBLIC_LIMIT = orig_pub_limit
            rate_limiter._storage_backend = orig_storage

    # =========================================================================
    # RSK-18: Billing Simulation Environment Gating & Checkout URL Safety
    # =========================================================================
    def test_rsk18_simulation_denied_in_production_and_unknown_environments(self):
        # Reset Org A license to FREE explicitly so test order never affects isolation assertion
        lic_init = self.db.query(models.License).filter(models.License.org_id == self.org_a.id).first()
        lic_init.plan_id = "FREE"
        self.db.commit()

        # 1. Production & unknown envs denied even if BILLING_SIMULATION_ENABLED=true is forged in env
        for blocked_env in ("production", "PRODUCTION", "", "unknown-env", "qa"):
            settings.ENVIRONMENT = blocked_env
            with patch.dict(os.environ, {"BILLING_SIMULATION_ENABLED": "true"}):
                gw = self.client.get("/api/billing/gateways", headers=self.hdr_admin_a)
                self.assertEqual(gw.status_code, 200)
                self.assertFalse(gw.json().get("sandbox_simulation_supported"))

                res = self.client.post(
                    "/api/billing/simulate-payment",
                    headers=self.hdr_admin_a,
                    json={"plan_id": "ENTERPRISE", "payment_reference": "prod_bypass_attempt"},
                )
                self.assertEqual(res.status_code, 403, f"Expected 403 for ENVIRONMENT={blocked_env!r}")

        # Verify blocked audit event recorded and org A stays FREE
        self.db.expire_all()
        lic = self.db.query(models.License).filter(models.License.org_id == self.org_a.id).first()
        self.assertEqual(lic.plan_id, "FREE")
        blocked_audit = (
            self.db.query(models.AuditLog)
            .filter(
                models.AuditLog.org_id == self.org_a.id,
                models.AuditLog.event_type == "BILLING_SIMULATION_BLOCKED",
            )
            .first()
        )
        self.assertIsNotNone(blocked_audit)

    def test_rsk18_simulation_authz_tenant_isolation_entitlements_and_no_provider_calls(self):
        # Unauthenticated denied
        self.assertEqual(
            self.client.post("/api/billing/simulate-payment", json={"plan_id": "STARTER"}).status_code,
            401,
        )
        # Non-admin denied
        self.assertEqual(
            self.client.post(
                "/api/billing/simulate-payment",
                headers=self.hdr_viewer_a,
                json={"plan_id": "STARTER"},
            ).status_code,
            403,
        )

        # Permitted in testing & staging without live gateway keys or network calls
        for allowed_env in ("test", "staging"):
            settings.ENVIRONMENT = allowed_env
            with patch("urllib.request.urlopen") as mock_urlopen:
                res = self.client.post(
                    "/api/billing/simulate-payment",
                    headers=self.hdr_admin_a,
                    json={"plan_id": "ENTERPRISE", "payment_reference": f"ref_{allowed_env}"},
                )
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.json().get("simulation"))
                mock_urlopen.assert_not_called()

        # Verify Org A upgraded entitlements synced from ENTERPRISE plan while Org B remained FREE
        self.db.expire_all()
        ent_plan = self.db.query(models.Plan).filter(models.Plan.id == "ENTERPRISE").first()
        lic_a = self.db.query(models.License).filter(models.License.org_id == self.org_a.id).first()
        lic_b = self.db.query(models.License).filter(models.License.org_id == self.org_b.id).first()
        self.assertEqual(lic_a.plan_id, "ENTERPRISE")
        self.assertEqual(lic_a.max_users, ent_plan.max_users)
        self.assertEqual(lic_a.max_ai_agents, ent_plan.max_ai_agents)
        self.assertEqual(lic_b.plan_id, "FREE")

        sim_audit = (
            self.db.query(models.AuditLog)
            .filter(
                models.AuditLog.org_id == self.org_a.id,
                models.AuditLog.action == "PLAN_UPGRADED_AND_LICENSE_RENEWED",
            )
            .order_by(models.AuditLog.timestamp.desc())
            .first()
        )
        self.assertIsNotNone(sim_audit)
        self.assertEqual(sim_audit.actor_type, "USER")
        self.assertEqual(sim_audit.actor_id, str(self.admin_a.id))
        self.assertTrue(sim_audit.metadata_json.get("simulation"))
        self.assertEqual(sim_audit.metadata_json.get("payment_reference"), "ref_staging")

    def test_rsk18_checkout_replaces_hardcoded_domain_and_fails_closed_in_prod_without_gateway(self):
        # 1. Production without real gateway fails closed (503) rather than emitting sandbox URL
        settings.ENVIRONMENT = "production"
        with patch.dict(os.environ, {"STRIPE_SECRET_KEY": "", "RAZORPAY_KEY_ID": ""}):
            res_prod = self.client.post(
                "/api/billing/checkout",
                headers=self.hdr_admin_b,
                json={"plan_id": "STARTER", "gateway": "stripe"},
            )
            self.assertEqual(res_prod.status_code, 503)

        # 2. Staging without gateway uses validated staging origin (never app.agentguard.dev)
        settings.ENVIRONMENT = "staging"
        settings.CORS_ORIGINS = ["https://agentguard-staging.vercel.app"]
        settings.BILLING_SANDBOX_CHECKOUT_BASE_URL = ""
        res_stg = self.client.post(
            "/api/billing/checkout",
            headers=self.hdr_admin_b,
            json={"plan_id": "STARTER", "gateway": "stripe"},
        )
        self.assertEqual(res_stg.status_code, 200)
        checkout_url = res_stg.json()["checkout_url"]
        self.assertNotIn("app.agentguard.dev", checkout_url)
        self.assertTrue(checkout_url.startswith("https://agentguard-staging.vercel.app/billing/checkout/sandbox"))


if __name__ == "__main__":
    unittest.main()
