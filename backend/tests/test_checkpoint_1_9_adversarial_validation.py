"""
Checkpoint 1.9 Independent Adversarial Security Validation Tests
Covers:
- ADV-1.9-01: Duplicate Host headers, invalid TCP ports (IPv4 & bracketed IPv6), trailing/leading dot host spoofing,
              health-probe internal IP boundaries (0.0.0.0/8, 169.254/16, CGNAT, multicast, POST rejection, multi-slash),
              WebSocket disallowed Host rejection, rightmost X-Forwarded-Proto HSTS, and 307/400/500 security headers.
- ADV-1.9-02: Billing sandbox checkout URL hardening (userinfo/query/fragment/path/HTTP in staging),
              staging fail-closed guard against live gateway keys (sk_live/rk_live/pk_live/rzp_live) on /checkout,
              and fail-closed webhook signature checks outside explicit dev/local/test environments.
- ADV-1.9-03: /api/auth/resend-verification fail-closed AUTH rate limiting (5/min, 503 on Redis outage in staging),
              payload validation, and non-enumerating responses.
"""

import asyncio
import os
import sys
import uuid
import unittest
from unittest.mock import patch
from fastapi import FastAPI, status
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import settings
from database import SessionLocal
from main import app
from core.security import create_access_token
from core.security_middleware import AgentGuardTrustedHostMiddleware, SecurityHeadersMiddleware
from core.rate_limiter import rate_limiter, MemorySlidingWindowEngine
from routers.billing import _validate_sandbox_base_url, _is_billing_verification_mandatory
import models


async def _run_raw_asgi_http(asgi_app, path: str, headers: list, method: str = "GET"):
    """Executes a raw ASGI HTTP call with exact wire headers (including duplicates)."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 8000),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await asgi_app(scope, receive, send)
    start_msg = next(msg for msg in sent if msg["type"] == "http.response.start")
    body = b"".join(msg.get("body", b"") for msg in sent if msg["type"] == "http.response.body")
    resp_headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start_msg.get("headers", [])}
    return start_msg["status"], resp_headers, body


class TestCheckpoint19AdversarialValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SessionLocal()
        from bootstrap import ensure_canonical_plans
        ensure_canonical_plans(cls.db)

        suffix = uuid.uuid4().hex[:8]
        cls.org = models.Organization(
            name=f"CHK19 Org {suffix}",
            domain=f"chk19-{suffix}.example.local",
            status="ACTIVE",
        )
        cls.db.add(cls.org)
        cls.db.flush()

        cls.lic = models.License(org_id=cls.org.id, plan_id="FREE", status="ACTIVE")
        cls.db.add(cls.lic)

        cls.admin = models.User(
            org_id=cls.org.id,
            email=f"admin_{suffix}@chk19.local",
            full_name="CHK19 Admin",
            role="ADMIN",
            status="ACTIVE",
        )
        cls.db.add(cls.admin)
        cls.db.commit()
        cls.db.refresh(cls.org)
        cls.db.refresh(cls.admin)

        cls.hdr_admin = {
            "Authorization": f"Bearer {create_access_token(str(cls.admin.id), email=cls.admin.email, role='ADMIN')}"
        }
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.query(models.Session).filter(models.Session.user_id == cls.admin.id).delete(synchronize_session=False)
            cls.db.query(models.AuditLog).filter(models.AuditLog.org_id == cls.org.id).delete(synchronize_session=False)
            cls.db.query(models.AuditLog).filter(
                models.AuditLog.event_type == "EMAIL_VERIFICATION_RESENT",
                models.AuditLog.actor_id == "anonymous",
            ).delete(synchronize_session=False)
            cls.db.query(models.License).filter(models.License.org_id == cls.org.id).delete(synchronize_session=False)
            cls.db.query(models.User).filter(models.User.id == cls.admin.id).delete(synchronize_session=False)
            cls.db.query(models.Organization).filter(models.Organization.id == cls.org.id).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    # ------------------------------------------------------------------
    # ADV-1.9-01: TrustedHost & Security Headers Adversarial Checks
    # ------------------------------------------------------------------
    def test_duplicate_host_headers_rejected_with_security_headers(self):
        raw_headers = [(b"host", b"localhost"), (b"host", b"evil.attacker.com")]
        status_code, resp_headers, body = asyncio.run(
            _run_raw_asgi_http(app, "/health/live", raw_headers)
        )
        self.assertEqual(status_code, 400)
        self.assertIn(b"Invalid host header", body)
        self.assertEqual(resp_headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(resp_headers.get("x-frame-options"), "DENY")
        self.assertIn("frame-ancestors 'none'", resp_headers.get("content-security-policy", ""))

    def test_host_header_port_bounds_and_spoofing_variants(self):
        bad_hosts = [
            "localhost:0",
            "localhost:65536",
            "localhost:99999",
            "localhost:abc",
            "[::1]:0",
            "[::1]:65536",
            "[::1]:99999",
            "localhost.",
            "evil.com@localhost",
            "localhost/admin",
            "127.0.0.1\\evil.com",
        ]
        for bad in bad_hosts:
            res = self.client.get("/health/live", headers={"Host": bad})
            self.assertEqual(res.status_code, 400, f"Expected 400 for malformed/spoofed Host '{bad}', got {res.status_code}")

        for good in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000", "[::1]"):
            res = self.client.get("/health/live", headers={"Host": good})
            self.assertEqual(res.status_code, 200, f"Expected 200 for valid Host '{good}', got {res.status_code}")

    def test_wildcard_leading_and_trailing_dot_rejected(self):
        mini = FastAPI()
        mini.add_middleware(AgentGuardTrustedHostMiddleware)
        mini.add_middleware(SecurityHeadersMiddleware)

        @mini.get("/ping")
        def _ping():
            return {"ok": True}

        tc = TestClient(mini)
        with patch.object(settings, "ENVIRONMENT", "development"), patch.object(
            settings, "TRUSTED_HOSTS", ["*.agentguard-staging.vercel.app"]
        ):
            self.assertEqual(tc.get("/ping", headers={"Host": "preview.agentguard-staging.vercel.app"}).status_code, 200)
            self.assertEqual(tc.get("/ping", headers={"Host": ".agentguard-staging.vercel.app"}).status_code, 400)
            self.assertEqual(tc.get("/ping", headers={"Host": "preview.agentguard-staging.vercel.app."}).status_code, 400)
            self.assertEqual(tc.get("/ping", headers={"Host": "evil-agentguard-staging.vercel.app"}).status_code, 400)

        # In strict cloud environments (staging/production), wildcard entries are stripped completely
        with patch.object(settings, "ENVIRONMENT", "staging"), patch.object(
            settings, "TRUSTED_HOSTS", ["*.agentguard-staging.vercel.app"]
        ):
            self.assertEqual(tc.get("/ping", headers={"Host": "preview.agentguard-staging.vercel.app"}).status_code, 400)

    def test_internal_health_ip_boundaries_and_method_restriction(self):
        # Private RFC1918 allowed only for GET/HEAD health probes
        res_get = self.client.get("/health/ready", headers={"Host": "10.0.0.5:8000"})
        self.assertEqual(res_get.status_code, 200)
        res_head = self.client.head("/health/ready", headers={"Host": "10.0.0.5:8000"})
        self.assertIn(res_head.status_code, (200, 405))
        self.assertNotEqual(res_head.status_code, 400)

        # Multi-slash variants normalize cleanly (not rejected as 400 Invalid host header on GET, but strictly 400 on POST)
        res_multi_get = self.client.get("/health///ready/", headers={"Host": "10.0.0.5:8000"})
        self.assertNotEqual(res_multi_get.status_code, 400)
        raw_status, _, _ = asyncio.run(
            _run_raw_asgi_http(app, "//health///ready/", [(b"host", b"10.0.0.5:8000")])
        )
        self.assertNotEqual(raw_status, 400)
        raw_post_status, _, _ = asyncio.run(
            _run_raw_asgi_http(app, "//health///ready/", [(b"host", b"10.0.0.5:8000")], method="POST")
        )
        self.assertEqual(raw_post_status, 400)

        # POST /health/ready with internal IP must NOT bypass TrustedHost
        res_post = self.client.post("/health/ready", headers={"Host": "10.0.0.5:8000"})
        self.assertEqual(res_post.status_code, 400)

        # Non-health endpoints must reject internal IP host headers
        res_api = self.client.get("/api/billing/gateways", headers={**self.hdr_admin, "Host": "10.0.0.5:8000"})
        self.assertEqual(res_api.status_code, 400)

        # Disallowed IP classes (0.0.0.0/8, cloud metadata link-local, CGNAT, multicast, public, IPv6 link-local/ULA)
        for forbidden_ip in ("0.0.0.0", "0.1.2.3", "169.254.169.254", "100.64.0.1", "224.0.0.1", "8.8.8.8", "[fe80::1]", "[fd00::1]"):
            res = self.client.get("/health/live", headers={"Host": forbidden_ip})
            self.assertEqual(res.status_code, 400, f"Expected 400 for forbidden health host '{forbidden_ip}'")

    def test_websocket_disallowed_host_rejected_before_accept(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/ws", headers={"Host": "evil.attacker.com"}):
                pass

    def test_security_headers_on_redirect_and_500_and_rightmost_xfproto(self):
        from database import get_db

        mini = FastAPI()
        mini.add_middleware(AgentGuardTrustedHostMiddleware)
        mini.add_middleware(SecurityHeadersMiddleware)

        @mini.get("/redir")
        def _redir():
            return RedirectResponse(url="/health/live", status_code=status.HTTP_307_TEMPORARY_REDIRECT)

        tc = TestClient(mini, raise_server_exceptions=False)
        with patch.object(settings, "ENVIRONMENT", "staging"), patch.object(
            settings, "TRUSTED_HOSTS", ["localhost", "testserver"]
        ):
            # Redirect response (follow_redirects=False) must still carry security headers
            r_redir = tc.get("/redir", headers={"Host": "localhost", "X-Forwarded-Proto": "https"}, follow_redirects=False)
            self.assertEqual(r_redir.status_code, 307)
            self.assertEqual(r_redir.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(r_redir.headers.get("x-frame-options"), "DENY")
            self.assertIn("max-age=", r_redir.headers.get("strict-transport-security", ""))

            # Spoofed leftmost https over actual http rightmost proxy hop must NOT emit HSTS
            r_spoof = tc.get("/redir", headers={"Host": "localhost", "X-Forwarded-Proto": "https, http"}, follow_redirects=False)
            self.assertNotIn("strict-transport-security", {k.lower() for k in r_spoof.headers.keys()})

            # HTTP client hop upgraded to HTTPS at trusted rightmost edge proxy emits HSTS
            r_edge = tc.get("/redir", headers={"Host": "localhost", "X-Forwarded-Proto": "http, https"}, follow_redirects=False)
            self.assertIn("max-age=", r_edge.headers.get("strict-transport-security", ""))

            # Real unhandled 500 via main app global_exception_handler (ServerErrorMiddleware) keeps security headers
            def _boom_db():
                raise RuntimeError("boom_test")

            app.dependency_overrides[get_db] = _boom_db
            try:
                app_tc = TestClient(app, raise_server_exceptions=False)
                r_500 = app_tc.get("/health/ready", headers={"Host": "localhost", "X-Forwarded-Proto": "https"})
                self.assertEqual(r_500.status_code, 500)
                self.assertEqual(r_500.headers.get("x-content-type-options"), "nosniff")
                self.assertEqual(r_500.headers.get("x-frame-options"), "DENY")
                self.assertIn("frame-ancestors 'none'", r_500.headers.get("content-security-policy", ""))
                self.assertIn("max-age=", r_500.headers.get("strict-transport-security", ""))
            finally:
                app.dependency_overrides.pop(get_db, None)

    # ------------------------------------------------------------------
    # ADV-1.9-02: Billing URL Hardening, Live Key Block & Webhook Fail-Closed
    # ------------------------------------------------------------------
    def test_sandbox_url_validator_rejects_injection_and_insecure_staging_urls(self):
        unsafe_candidates = [
            "*",
            "https://user:pass@agentguard-staging.vercel.app",
            "https://agentguard-staging.vercel.app?next=https://evil.com",
            "https://agentguard-staging.vercel.app#frag",
            "https://agentguard-staging.vercel.app/admin",
            "https://app.agentguard.dev",
            "https://api.agentguard.dev",
            "https://agentguard-backend.onrender.com",
            "https://agentguard.vercel.app",
            "http://agentguard-staging.vercel.app",  # plain HTTP disallowed for non-localhost in staging
            "javascript:alert(1)",
        ]
        for bad in unsafe_candidates:
            self.assertIsNone(_validate_sandbox_base_url(bad, "staging"), f"Expected rejection of '{bad}'")

        self.assertEqual(
            _validate_sandbox_base_url("https://agentguard-staging.vercel.app/", "staging"),
            "https://agentguard-staging.vercel.app",
        )
        self.assertEqual(
            _validate_sandbox_base_url("http://localhost:3000/", "staging"),
            "http://localhost:3000",
        )

    def test_staging_blocks_live_gateway_keys_across_checkout_and_simulation(self):
        live_key_cases = [
            {"STRIPE_SECRET_KEY": "sk_live_staging_leak"},
            {"STRIPE_API_KEY": "sk_live_api_leak"},
            {"STRIPE_PUBLISHABLE_KEY": "pk_live_staging_leak"},
            {"RAZORPAY_KEY_ID": "rzp_live_staging_leak", "RAZORPAY_KEY_SECRET": "sec_123"},
        ]
        clean_env = {
            "STRIPE_SECRET_KEY": "",
            "STRIPE_API_KEY": "",
            "STRIPE_PUBLISHABLE_KEY": "",
            "RAZORPAY_KEY_ID": "",
            "RAZORPAY_KEY_SECRET": "",
        }
        with patch.object(settings, "ENVIRONMENT", "staging"):
            for case in live_key_cases:
                env_patch = {**clean_env, **case}
                with patch.dict(os.environ, env_patch, clear=False):
                    r_gw = self.client.get("/api/billing/gateways", headers=self.hdr_admin)
                    self.assertEqual(r_gw.status_code, 200)
                    self.assertFalse(r_gw.json()["sandbox_simulation_supported"])

                    r_chk = self.client.post(
                        "/api/billing/checkout",
                        json={"plan_id": "STARTER", "gateway": "stripe"},
                        headers=self.hdr_admin,
                    )
                    self.assertEqual(r_chk.status_code, 503, f"Expected staging checkout 503 for {case}, got {r_chk.status_code}")

                    r_sim = self.client.post(
                        "/api/billing/simulate-payment",
                        json={"plan_id": "STARTER"},
                        headers=self.hdr_admin,
                    )
                    self.assertEqual(r_sim.status_code, 403, f"Expected simulation 403 for {case}, got {r_sim.status_code}")

    def test_billing_webhooks_fail_closed_when_environment_unknown_or_empty(self):
        for weird_env in ("", "unknown", "qa", "production", "staging"):
            with patch.object(settings, "ENVIRONMENT", weird_env), patch.dict(
                os.environ,
                {"STRIPE_WEBHOOK_SECRET": "", "BILLING_WEBHOOK_VERIFICATION_MANDATORY": "false"},
                clear=False,
            ):
                self.assertTrue(_is_billing_verification_mandatory(""))
                res = self.client.post(
                    "/api/billing/webhook/stripe",
                    json={"id": "evt_unknown_env", "type": "checkout.session.completed"},
                )
                self.assertEqual(res.status_code, 500)

        with patch.object(settings, "ENVIRONMENT", "development"), patch.dict(
            os.environ,
            {"STRIPE_WEBHOOK_SECRET": "", "BILLING_WEBHOOK_VERIFICATION_MANDATORY": "false"},
            clear=False,
        ):
            self.assertFalse(_is_billing_verification_mandatory(""))

    # ------------------------------------------------------------------
    # ADV-1.9-03: Resend Verification Fail-Closed Rate Limit & Validation
    # ------------------------------------------------------------------
    def test_resend_verification_validation_and_non_enumeration(self):
        for bad_payload in ({}, {"email": ""}, {"email": "not-an-email"}, {"email": f"{'a' * 250}@example.com"}):
            res = self.client.post("/api/auth/resend-verification", json=bad_payload)
            self.assertEqual(res.status_code, 400)

        res_ok = self.client.post(
            "/api/auth/resend-verification",
            json={"email": "NonExistent-User@Example.COM "},
        )
        self.assertEqual(res_ok.status_code, 200)
        body = res_ok.json()
        self.assertEqual(body["status"], "SUCCESS")
        # Must not echo attacker email or leak existence
        self.assertNotIn("example.com", body["message"].lower())

    def test_resend_verification_rate_limited_to_5_per_minute_and_fails_closed_in_staging(self):
        isolated_ip = f"203.0.113.{int.from_bytes(os.urandom(1), 'big') % 200 + 20}"
        original_engine = rate_limiter._memory_engine
        rate_limiter._memory_engine = MemorySlidingWindowEngine()
        try:
            headers = {
                "X-Forwarded-For": isolated_ip,
                "X-Test-Rate-Limit": "1",
            }
            for i in range(5):
                res = self.client.post(
                    "/api/auth/resend-verification",
                    json={"email": f"probe{i}@example.com"},
                    headers=headers,
                )
                self.assertEqual(res.status_code, 200, f"Call {i + 1}/5 failed: {res.text}")

            # 6th call within 60s window must be blocked cleanly by AUTH rate limiter
            res_6 = self.client.post(
                "/api/auth/resend-verification",
                json={"email": "probe6@example.com"},
                headers=headers,
            )
            self.assertEqual(res_6.status_code, 429)

            # Fail closed with 503 if Redis outage occurs in staging
            with patch.object(settings, "ENVIRONMENT", "staging"), patch.object(
                rate_limiter, "_redis_client", new=None
            ), patch.object(rate_limiter, "_memory_engine", new=None):
                res_outage = self.client.post(
                    "/api/auth/resend-verification",
                    json={"email": "outage@example.com"},
                    headers=headers,
                )
                self.assertEqual(res_outage.status_code, 503)
        finally:
            rate_limiter._memory_engine = original_engine


if __name__ == "__main__":
    unittest.main()
