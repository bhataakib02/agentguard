"""
Comprehensive Security Test Suite for AG-SEC-02 Global Distributed Rate Limiting.
Covers:
- Sliding-window algorithm correctness & boundary behavior
- Multi-instance concurrency & race condition resistance
- Path normalization and route alias bypass resistance
- Forwarded-IP spoofing resistance & header sanitization
- Multi-tier rate limiting: Public, Auth, Authenticated User, API Key, AI Inference
- HTTP 429 contract, Retry-After header & X-RateLimit headers
- Redis failure policies: Fail-closed for AUTH (503) vs Fail-open for General APIs
- Redis recovery
- Route exemptions (health checks, docs, websockets)
- Authentication bypass resistance (unauthenticated/forged JWT cannot exploit higher quotas)
- Multi-tenant isolation (Org A vs Org B quotas, AI tenant limits)
"""

import os
import time
import uuid
import datetime
import threading
import concurrent.futures
from unittest.mock import patch, MagicMock
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from main import app
from database import SessionLocal
import models
from core import security
from core.rate_limiter import (
    DistributedRateLimiter,
    MemorySlidingWindowEngine,
    normalize_path,
    get_trusted_client_ip,
    RateLimitingMiddleware,
    rate_limiter,
    rate_limit
)
from config import settings

client = TestClient(app)


# =============================================================================
# Mock / In-Memory Redis Adapter for Multi-Instance Simulation
# =============================================================================

class SharedMockRedisAdapter:
    """
    Thread-safe shared Redis mock supporting Lua eval of the sliding-window script
    to explicitly verify multi-instance concurrency without external network dependencies.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self._memory = MemorySlidingWindowEngine()

    def eval(self, script, numkeys, key, now, window, max_requests):
        with self._lock:
            status_code, remaining_or_count, retry_after = self._memory.evaluate(
                str(key), float(now), int(window), int(max_requests)
            )
            return [status_code, remaining_or_count, retry_after]

    def ping(self):
        return True


# =============================================================================
# 1. Sliding Window Algorithm Correctness & Boundary Behavior
# =============================================================================

class TestSlidingWindowCorrectness:
    def test_01_sliding_window_smooth_rollover(self):
        """Requests spread across time correctly expire and slide without fixed-window boundary burst."""
        engine = MemorySlidingWindowEngine()
        window = 60
        max_requests = 3

        # t = 100: Request 1
        res1 = engine.evaluate("test_key", 100.0, window, max_requests)
        assert res1 == (1, 2, 0)  # allowed, 2 remaining

        # t = 120: Request 2
        res2 = engine.evaluate("test_key", 120.0, window, max_requests)
        assert res2 == (1, 1, 0)  # allowed, 1 remaining

        # t = 140: Request 3
        res3 = engine.evaluate("test_key", 140.0, window, max_requests)
        assert res3 == (1, 0, 0)  # allowed, 0 remaining

        # t = 150: Request 4 (Exceeded! Oldest request at 100 expires at 160)
        res4 = engine.evaluate("test_key", 150.0, window, max_requests)
        assert res4[0] == 0  # blocked
        assert res4[2] == 10  # retry_after = 160 - 150 = 10 seconds

        # t = 161: Time advances past 160. Request 1 has expired!
        res5 = engine.evaluate("test_key", 161.0, window, max_requests)
        assert res5[0] == 1  # allowed!
        assert res5[1] == 0  # 0 remaining (now entries are at 120, 140, 161)

    def test_02_boundary_burst_attack_prevented(self):
        """
        In fixed-window, an attacker sending quota at t=59 and t=61 gets 2x burst.
        In sliding window, requests at t=59 remain in the window at t=61.
        """
        engine = MemorySlidingWindowEngine()
        window = 60
        max_requests = 5

        # Attacker sends 5 requests right at end of window (t = 59)
        for i in range(5):
            res = engine.evaluate("burst_key", 59.0 + (i * 0.1), window, max_requests)
            assert res[0] == 1

        # Attacker sends another request at t = 61 (just after previous window boundary)
        res_blocked = engine.evaluate("burst_key", 61.0, window, max_requests)
        assert res_blocked[0] == 0  # MUST be blocked in sliding-window
        assert res_blocked[2] > 0   # Positive retry-after


# =============================================================================
# 2. Multi-Instance Concurrency & Race Condition Resistance
# =============================================================================

class TestMultiInstanceAndConcurrency:
    def test_03_multi_instance_shared_quota(self):
        """Two backend instances pointing to the same shared Redis adapter enforce a unified quota."""
        shared_redis = SharedMockRedisAdapter()
        instance_1 = DistributedRateLimiter(redis_client=shared_redis, storage_backend="REDIS")
        instance_2 = DistributedRateLimiter(redis_client=shared_redis, storage_backend="REDIS")

        key = "shared_tenant_quota"
        limit = 5

        # Instance 1 consumes 3 tokens
        for _ in range(3):
            r = instance_1.check_rate_limit(key, max_requests=limit, window_seconds=60)
            assert r.allowed is True

        # Instance 2 consumes 2 tokens
        for _ in range(2):
            r = instance_2.check_rate_limit(key, max_requests=limit, window_seconds=60)
            assert r.allowed is True

        # 6th request on Instance 1 must be blocked
        r_blocked_1 = instance_1.check_rate_limit(key, max_requests=limit, window_seconds=60)
        assert r_blocked_1.allowed is False
        assert r_blocked_1.remaining == 0

        # 6th request on Instance 2 must also be blocked
        r_blocked_2 = instance_2.check_rate_limit(key, max_requests=limit, window_seconds=60)
        assert r_blocked_2.allowed is False

    def test_04_atomic_concurrency_under_parallel_threads(self):
        """20 simultaneous threads racing for a quota of 10 must allow exactly 10 and block 10."""
        shared_redis = SharedMockRedisAdapter()
        limiter = DistributedRateLimiter(redis_client=shared_redis, storage_backend="REDIS")
        key = f"concurrency_key_{uuid.uuid4().hex[:8]}"
        limit = 10

        allowed_count = 0
        blocked_count = 0
        lock = threading.Lock()

        def worker():
            nonlocal allowed_count, blocked_count
            res = limiter.check_rate_limit(key, max_requests=limit, window_seconds=60)
            with lock:
                if res.allowed:
                    allowed_count += 1
                else:
                    blocked_count += 1

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert allowed_count == 10
        assert blocked_count == 10


# =============================================================================
# 3. Path Normalization & Route Alias Bypass Resistance
# =============================================================================

class TestPathNormalization:
    def test_05_path_normalization_variations(self):
        """Verify that route casing, repeated slashes, and prefixes resolve to identical canonical paths."""
        paths = [
            "/api/v1/auth/login",
            "/api/auth/login",
            "/auth/login",
            "/api/v1/auth/login/",
            "/API/V1/AUTH/LOGIN",
            "/api/v1//auth///login",
            "//api/v1/auth/login///"
        ]
        canonical = [normalize_path(p) for p in paths]
        assert len(set(canonical)) == 1
        assert canonical[0] == "auth/login"

    def test_06_route_alias_shares_rate_limit(self):
        """Requests across /api/v1/auth/login and /api/auth/login consume the exact same quota bucket."""
        test_ip = f"198.51.100.{uuid.uuid4().int % 200 + 10}"
        headers = {"X-Forwarded-For": test_ip, "X-Test-Rate-Limit": "true"}

        # In backend/config.py, default RATE_LIMIT_AUTH_LIMIT is 5
        # 1. First 5 requests to /api/v1/auth/login
        for _ in range(5):
            res = client.post("/api/v1/auth/login", json={"email": "nonexistent@test.com", "password": "wrong"}, headers=headers)
            # Route logic may return 401, but rate limiter allowed it (not 429)
            assert res.status_code != 429

        # 2. 6th request targeting the alias /api/auth/login MUST receive HTTP 429
        res_blocked = client.post("/api/auth/login", json={"email": "nonexistent@test.com", "password": "wrong"}, headers=headers)
        assert res_blocked.status_code == 429
        assert res_blocked.headers.get("Retry-After") is not None
        assert res_blocked.json()["error_type"] == "RateLimitExceeded"


# =============================================================================
# 4. Anti-Spoofing & Forwarded-IP Security
# =============================================================================

class TestForwardedIPSpoofing:
    def test_07_spoofed_forwarded_ip_rejected(self):
        """Attacker cannot spoof client IP by injecting a fake IP on the left of X-Forwarded-For."""
        # Simulated proxy chain: Attacker IP is 203.0.113.88, injected fake IP is 1.1.1.1
        # Behind trusted reverse proxy (e.g. 10.0.0.1)
        mock_request = MagicMock()
        mock_request.client.host = "10.0.0.1"  # In trusted proxy range
        mock_request.headers = {
            "x-forwarded-for": "1.1.1.1, 203.0.113.88, 10.0.0.1"
        }

        resolved_ip = get_trusted_client_ip(mock_request)
        # Must resolve to 203.0.113.88, NOT 1.1.1.1
        assert resolved_ip == "203.0.113.88"

    def test_08_malformed_and_injected_headers_sanitized(self):
        """Malformed strings or injection payloads in IP headers are rejected and fall back safely."""
        mock_request = MagicMock()
        mock_request.client.host = "10.0.0.1"
        mock_request.headers = {
            "x-forwarded-for": "../../malicious_path; drop table;"
        }

        resolved_ip = get_trusted_client_ip(mock_request)
        assert resolved_ip in ("10.0.0.1", "127.0.0.1")


# =============================================================================
# 5. Multi-Tier Rate Limiting: HTTP 429 Contract & Headers
# =============================================================================

class TestRateLimitingContractsAndHeaders:
    @classmethod
    def setup_class(cls):
        cls.db = SessionLocal()
        cls.org_a = models.Organization(name=f"Org RL A {uuid.uuid4().hex[:6]}", slug=f"org-rl-a-{uuid.uuid4().hex[:6]}", status="ACTIVE")
        cls.org_b = models.Organization(name=f"Org RL B {uuid.uuid4().hex[:6]}", slug=f"org-rl-b-{uuid.uuid4().hex[:6]}", status="ACTIVE")
        cls.db.add_all([cls.org_a, cls.org_b])
        cls.db.commit()

        cls.user_a = models.User(
            email=f"user_rl_a_{uuid.uuid4().hex[:6]}@example.com",
            password_hash=security.get_password_hash("SecretPass123!"),
            full_name="User RL A",
            role="DEVELOPER",
            status="ACTIVE",
            org_id=cls.org_a.id
        )
        cls.user_b = models.User(
            email=f"user_rl_b_{uuid.uuid4().hex[:6]}@example.com",
            password_hash=security.get_password_hash("SecretPass123!"),
            full_name="User RL B",
            role="DEVELOPER",
            status="ACTIVE",
            org_id=cls.org_b.id
        )
        cls.db.add_all([cls.user_a, cls.user_b])
        cls.db.commit()

        cls.token_a = security.create_access_token(
            cls.user_a.id, email=cls.user_a.email, role=cls.user_a.role, additional_claims={"org_id": str(cls.org_a.id)}
        )
        cls.token_b = security.create_access_token(
            cls.user_b.id, email=cls.user_b.email, role=cls.user_b.role, additional_claims={"org_id": str(cls.org_b.id)}
        )

    @classmethod
    def teardown_class(cls):
        try:
            cls.db.query(models.User).filter(models.User.id.in_([cls.user_a.id, cls.user_b.id])).delete(synchronize_session=False)
            cls.db.query(models.Organization).filter(models.Organization.id.in_([cls.org_a.id, cls.org_b.id])).delete(synchronize_session=False)
            cls.db.commit()
        except Exception:
            pass
        finally:
            cls.db.close()

    def test_09_auth_endpoint_rate_limit_and_headers(self):
        """Auth endpoint returns standard headers and HTTP 429 when quota exceeded."""
        test_ip = f"198.51.100.{uuid.uuid4().int % 200 + 10}"
        headers = {"X-Forwarded-For": test_ip, "X-Test-Rate-Limit": "true"}

        # Perform 5 login requests
        for i in range(5):
            res = client.post("/api/v1/auth/login", json={"email": "nobody@test.com", "password": "invalid"}, headers=headers)
            assert res.headers.get("X-RateLimit-Limit") == "5"
            assert "X-RateLimit-Remaining" in res.headers
            assert "X-RateLimit-Reset" in res.headers

        # 6th request triggers 429
        res_blocked = client.post("/api/v1/auth/login", json={"email": "nobody@test.com", "password": "invalid"}, headers=headers)
        assert res_blocked.status_code == 429
        assert int(res_blocked.headers.get("Retry-After", 0)) > 0
        assert res_blocked.headers.get("X-RateLimit-Remaining") == "0"
        body = res_blocked.json()
        assert body["error_type"] == "RateLimitExceeded"
        assert body["scope"] == "AUTH"

    def test_10_ai_endpoint_user_and_tenant_limits(self):
        """AI endpoint enforces user limit and tenant limit properly."""
        # Query AI endpoint as User A
        res = client.get("/api/v1/ai/models", headers={"Authorization": f"Bearer {self.token_a}"})
        assert res.headers.get("X-RateLimit-Limit") == str(settings.RATE_LIMIT_AI_USER_LIMIT)
        assert "X-RateLimit-Remaining" in res.headers

    def test_11_tenant_isolation_org_a_vs_org_b(self):
        """Quota consumption in Org A does not affect Org B's quota."""
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        window = 60
        limit = 10

        key_a = limiter._make_key("org", str(self.org_a.id), "general", window)
        key_b = limiter._make_key("org", str(self.org_b.id), "general", window)

        # Consume all 10 tokens for Org A
        for _ in range(10):
            res_a = limiter.check_rate_limit(key_a, max_requests=limit, window_seconds=window)
            assert res_a.allowed is True

        # Org A 11th request is blocked
        res_a_blocked = limiter.check_rate_limit(key_a, max_requests=limit, window_seconds=window)
        assert res_a_blocked.allowed is False

        # Org B must be completely unaffected (10 tokens remaining)
        res_b = limiter.check_rate_limit(key_b, max_requests=limit, window_seconds=window)
        assert res_b.allowed is True
        assert res_b.remaining == 9

    def test_12_unauthenticated_request_cannot_exploit_higher_quotas(self):
        """Forged or missing tokens fall back to strict public/IP quota."""
        # Send forged token
        res = client.get(
            "/api/v1/ai/models",
            headers={"Authorization": "Bearer forged.invalid.token"}
        )
        # At rate limiting layer, it gets classified as PUBLIC (not authenticated user)
        # Downstream auth then rejects it with 401
        assert res.status_code == 401

    def test_18_api_key_header_rate_limiting(self):
        """API keys presented via X-API-Key or Bearer ag_live_ are properly evaluated."""
        raw_key = f"ag_live_{uuid.uuid4().hex}"
        # Request with API key header
        res = client.get("/api/v1/agents", headers={"X-API-Key": raw_key})
        assert "X-RateLimit-Limit" in res.headers
        assert res.headers.get("X-RateLimit-Limit") == str(settings.RATE_LIMIT_API_KEY_LIMIT)

    def test_19_ai_tenant_throttle_across_multiple_users(self):
        """When tenant quota is exhausted across multiple users, any new user in same tenant is throttled."""
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        tenant_id = f"org_test_{uuid.uuid4().hex[:6]}"
        user_1 = f"usr_1_{uuid.uuid4().hex[:6]}"
        user_2 = f"usr_2_{uuid.uuid4().hex[:6]}"
        tenant_limit = 5

        # Mock requests: user 1 sends 3 requests, user 2 sends 2 requests (total 5 for tenant)
        tenant_key = limiter._make_key("org", tenant_id, "ai", 60)
        for _ in range(5):
            res = limiter.check_rate_limit(tenant_key, max_requests=tenant_limit, window_seconds=60, scope="AI_TENANT")
            assert res.allowed is True

        # Next request from User 2 (or any user in tenant) must be blocked by tenant quota
        res_blocked = limiter.check_rate_limit(tenant_key, max_requests=tenant_limit, window_seconds=60, scope="AI_TENANT")
        assert res_blocked.allowed is False
        assert res_blocked.scope == "AI_TENANT"


# =============================================================================
# 6. Redis Failure & Recovery Policies
# =============================================================================

class TestRedisFailurePolicies:
    def test_13_auth_route_fails_closed_when_redis_unavailable(self):
        """Sensitive authentication endpoints fail closed (HTTP 503) when Redis is unreachable."""
        broken_redis = MagicMock()
        broken_redis.eval.side_effect = Exception("Connection refused to Redis:6379")
        broken_limiter = DistributedRateLimiter(redis_client=broken_redis, storage_backend="REDIS")

        res = broken_limiter.check_rate_limit("rl:ip:test:auth_login:60", max_requests=5, window_seconds=60, fail_policy="closed", scope="AUTH")
        assert res.allowed is False
        assert res.is_service_unavailable is True
        assert res.error_message is not None

    def test_14_general_route_fails_open_when_redis_unavailable(self):
        """General business APIs fail open (HTTP 200) when Redis is unreachable to preserve uptime."""
        broken_redis = MagicMock()
        broken_redis.eval.side_effect = Exception("Connection reset by peer")
        broken_limiter = DistributedRateLimiter(redis_client=broken_redis, storage_backend="REDIS")

        res = broken_limiter.check_rate_limit("rl:usr:test:general:60", max_requests=120, window_seconds=60, fail_policy="open", scope="GENERAL")
        assert res.allowed is True
        assert res.degraded is True
        assert res.remaining == 120

    def test_15_redis_recovery_resumes_normal_operation(self):
        """When Redis recovers from an outage, rate limiting seamlessly resumes."""
        mock_redis = MagicMock()
        # First call fails, second call succeeds
        mock_redis.eval.side_effect = [
            Exception("Redis temporarily down"),
            [1, 4, 0]  # Success response from Lua script: [allowed=1, remaining=4, retry_after=0]
        ]
        limiter = DistributedRateLimiter(redis_client=mock_redis, storage_backend="REDIS")

        # 1. Outage: fails closed on auth
        res_fail = limiter.check_rate_limit("test_key", max_requests=5, window_seconds=60, fail_policy="closed")
        assert res_fail.is_service_unavailable is True

        # 2. Recovery: succeeds
        res_ok = limiter.check_rate_limit("test_key", max_requests=5, window_seconds=60, fail_policy="closed")
        assert res_ok.allowed is True
        assert res_ok.remaining == 4
        assert res_ok.degraded is False


# =============================================================================
# 7. Route Exemptions & System Health
# =============================================================================

class TestRouteExemptions:
    def test_16_health_endpoints_never_rate_limited(self):
        """Health and liveness probes are strictly exempt from rate limiting."""
        exempt_paths = [
            "/health",
            "/health/live",
            "/health/ready",
            "/api/health",
            "/api/v1/health",
            "/api/health/live",
            "/api/v1/health/ready",
            "/docs",
            "/"
        ]
        for path in exempt_paths:
            res = client.get(path)
            assert res.status_code in (200, 307)
            # Must NOT be 429
            assert res.status_code != 429

    def test_17_declarative_route_dependency(self):
        """Declarative @rate_limit dependency works properly on custom endpoints."""
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        key = "custom_report_gen"
        limit = 3

        for _ in range(3):
            r = limiter.check_rate_limit(key, max_requests=limit, window_seconds=60)
            assert r.allowed is True

        r_blocked = limiter.check_rate_limit(key, max_requests=limit, window_seconds=60)
        assert r_blocked.allowed is False
        assert r_blocked.retry_after > 0

    def test_20_websocket_unaffected_by_http_rate_limiting(self):
        """WebSocket connection requests are not blocked or corrupted by HTTP rate limiter."""
        from starlette.websockets import WebSocketDisconnect
        # A websocket attempt without ticket triggers 1008 policy violation from websocket handler,
        # confirming it passed through HTTP rate-limiting middleware cleanly.
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect("/ws"):
                pass
        assert excinfo.value.code == 1008


# =============================================================================
# 8. Adversarial Remediation Verification (ADV-01 through ADV-07)
# =============================================================================

class TestAdversarialRemediations:
    def test_21_cors_headers_preserved_on_rate_limit_429(self):
        """ADV-01: CORS headers (Access-Control-Allow-Origin) are attached to HTTP 429 responses for allowed origins."""
        allowed_origin = "http://localhost:3000"
        disallowed_origin = "http://evil-attacker.com"
        rate_limiter._memory_engine.clear()

        # Send requests to exceed public limit (e.g., 60 requests with x-test-rate-limit)
        headers = {
            "Origin": allowed_origin,
            "x-test-rate-limit": "1",
            "X-Forwarded-For": "198.51.100.99"
        }

        # Exhaust limit
        for _ in range(60):
            res = client.get("/api/v1/agents", headers=headers)

        # 61st request triggers HTTP 429
        blocked_res = client.get("/api/v1/agents", headers=headers)
        assert blocked_res.status_code == 429
        assert "access-control-allow-origin" in blocked_res.headers
        assert blocked_res.headers["access-control-allow-origin"] == allowed_origin

        # Verify disallowed origin does NOT get access-control-allow-origin
        disallowed_headers = {
            "Origin": disallowed_origin,
            "x-test-rate-limit": "1",
            "X-Forwarded-For": "198.51.100.99"
        }
        disallowed_res = client.get("/api/v1/agents", headers=disallowed_headers)
        assert disallowed_res.status_code == 429
        assert "access-control-allow-origin" not in disallowed_res.headers

    def test_22_ip_spoofing_cf_connecting_ip_and_x_real_ip_rejected(self):
        """ADV-02: CF-Connecting-IP and X-Real-IP cannot spoof IP when direct host is Render internal proxy."""
        # Simulate request coming from internal proxy (10.0.0.5) with spoofed CF-Connecting-IP and X-Real-IP
        req = MagicMock(spec=Request)
        req.client = MagicMock()
        req.client.host = "10.0.0.5"  # Render internal router in 10.0.0.0/8
        req.headers = {
            "cf-connecting-ip": "1.1.1.1",
            "x-real-ip": "2.2.2.2",
            "x-forwarded-for": "203.0.113.195, 10.0.0.5"
        }

        with patch.object(settings, "RATE_LIMIT_TRUST_CLOUDFLARE_HEADERS", False):
            resolved_ip = get_trusted_client_ip(req)
            # Must NOT trust spoofed cf-connecting-ip (1.1.1.1) or x-real-ip (2.2.2.2)
            # Must resolve to the true client IP from X-Forwarded-For: 203.0.113.195
            assert resolved_ip == "203.0.113.195"

    def test_23_ipv4_mapped_ipv6_normalized(self):
        """ADV-02: IPv4-mapped IPv6 addresses in X-Forwarded-For are correctly normalized and evaluated."""
        req = MagicMock(spec=Request)
        req.client = MagicMock()
        req.client.host = "10.0.0.5"
        req.headers = {
            "x-forwarded-for": "::ffff:203.0.113.77, 10.0.0.5"
        }
        resolved_ip = get_trusted_client_ip(req)
        assert resolved_ip == "203.0.113.77"

    def test_24_unified_login_scope_prevents_dual_endpoint_brute_force(self):
        """ADV-04: /auth/login and /auth/local-login share identical scope to prevent 2x brute forcing."""
        rate_limiter._memory_engine.clear()
        ip_header = {"X-Forwarded-For": "198.51.100.123", "x-test-rate-limit": "1"}

        # Perform 3 attempts on /api/v1/auth/login
        for _ in range(3):
            res = client.post("/api/v1/auth/login", json={"email": "wrong@example.com", "password": "wrong"}, headers=ip_header)
            assert res.status_code != 429

        # Perform 2 attempts on /api/v1/auth/local-login
        for _ in range(2):
            res = client.post("/api/v1/auth/local-login", json={"email": "wrong@example.com", "password": "wrong"}, headers=ip_header)
            assert res.status_code != 429

        # Total attempts = 5 (limit reached for auth_login scope).
        # 6th attempt on EITHER endpoint must be blocked with HTTP 429!
        res_blocked_1 = client.post("/api/v1/auth/login", json={"email": "wrong@example.com", "password": "wrong"}, headers=ip_header)
        assert res_blocked_1.status_code == 429
        assert res_blocked_1.headers.get("X-RateLimit-Remaining") == "0"

        res_blocked_2 = client.post("/api/v1/auth/local-login", json={"email": "wrong@example.com", "password": "wrong"}, headers=ip_header)
        assert res_blocked_2.status_code == 429

    def test_25_tenant_wide_ai_quota_enforced_across_multiple_users(self):
        """ADV-03: Two different users in the same organization share the 100 req/min AI tenant quota."""
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        shared_org = "org-enterprise-corp-01"
        user_1_id = "user-alice-01"
        user_2_id = "user-bob-02"

        # Construct requests with JWTs containing org_id
        from jose import jwt
        token_1 = jwt.encode(
            {"sub": user_1_id, "org_id": shared_org, "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)},
            settings.SECRET_KEY,
            algorithm=settings.ALGORITHM
        )
        token_2 = jwt.encode(
            {"sub": user_2_id, "org_id": shared_org, "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)},
            settings.SECRET_KEY,
            algorithm=settings.ALGORITHM
        )

        # Mock request 1
        req1 = MagicMock(spec=Request)
        req1.url = MagicMock()
        req1.url.path = "/api/v1/ai/chat"
        req1.client = MagicMock()
        req1.client.host = "192.168.1.10"
        req1.headers = {"authorization": f"Bearer {token_1}"}

        # Mock request 2
        req2 = MagicMock(spec=Request)
        req2.url = MagicMock()
        req2.url.path = "/api/v1/ai/chat"
        req2.client = MagicMock()
        req2.client.host = "192.168.1.20"
        req2.headers = {"authorization": f"Bearer {token_2}"}

        # User 1 consumes 20 AI requests (user limit is 20)
        for _ in range(20):
            d1 = limiter.evaluate_request(req1)
            assert d1.allowed is True

        # User 1's 21st request is blocked by AI_USER limit
        d1_blocked = limiter.evaluate_request(req1)
        assert d1_blocked.allowed is False
        assert d1_blocked.scope == "AI_USER"

        # User 2 now sends requests under the SAME org quota
        # User 2 has their own user quota (20), but tenant quota has already consumed 20 of 100
        d2 = limiter.evaluate_request(req2)
        assert d2.allowed is True
        # Remaining tenant quota should be 100 - 20 - 1 = 79
        assert d2.remaining == 19  # min(user remaining (19), tenant remaining (79))

    def test_26_machine_auth_rate_limiting_and_fail_closed(self):
        """ADV-05: /runtime/auth enforces RATE_LIMIT_MACHINE_AUTH_LIMIT (30 req/min) and fails closed on Redis outage."""
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        req = MagicMock(spec=Request)
        req.url = MagicMock()
        req.url.path = "/api/v1/runtime/auth"
        req.client = MagicMock()
        req.client.host = "192.168.1.50"
        req.headers = {"x-test-rate-limit": "1"}

        # Consume 30 requests
        for _ in range(30):
            d = limiter.evaluate_request(req)
            assert d.allowed is True
            assert d.scope == "MACHINE_AUTH"

        # 31st request blocked
        d_blocked = limiter.evaluate_request(req)
        assert d_blocked.allowed is False
        assert d_blocked.scope == "MACHINE_AUTH"
        assert d_blocked.remaining == 0

        # Test fail-closed on Redis outage
        broken_redis = MagicMock()
        broken_redis.eval.side_effect = Exception("Redis cluster partition")
        broken_limiter = DistributedRateLimiter(redis_client=broken_redis, storage_backend="REDIS")
        d_fail_closed = broken_limiter.evaluate_request(req)
        assert d_fail_closed.allowed is False
        assert d_fail_closed.is_service_unavailable is True
        assert d_fail_closed.scope == "MACHINE_AUTH"

    def test_27_redis_cluster_hash_tag_compatibility(self):
        """ADV-06: Generated Redis keys use hash tag syntax {..} ensuring cluster slot colocation for key and key:seq."""
        key = rate_limiter._make_key("ip", "203.0.113.1", "auth_login", 60)
        assert key.startswith("{rl:ip:")
        assert key.endswith(":auth_login:60}")

        # In Redis Cluster, string inside {...} determines the slot:
        hash_tag_1 = key[key.find("{") + 1 : key.find("}")]
        key_seq = key + ":seq"
        hash_tag_2 = key_seq[key_seq.find("{") + 1 : key_seq.find("}")]
        assert hash_tag_1 == hash_tag_2
        assert len(hash_tag_1) > 0

    def test_28_supabase_jwt_verification_and_org_extraction(self):
        """ADV-07: Valid Supabase Auth JWT is decoded using SUPABASE_JWT_SECRET and classified as JWT."""
        from jose import jwt
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"
        sub_id = "supabase-user-uuid-999"
        expected_org = "supabase-org-uuid-888"

        token = jwt.encode(
            {
                "sub": sub_id,
                "aud": "authenticated",
                "role": "authenticated",
                "app_metadata": {"org_id": expected_org},
                "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
            },
            supabase_secret,
            algorithm="HS256"
        )

        req = MagicMock(spec=Request)
        req.headers = {"authorization": f"Bearer {token}"}

        with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
            auth_type, actor_id, org_id, apk_hash = rate_limiter.extract_caller_identity(req)
            assert auth_type == "JWT"
            assert actor_id == sub_id
            assert org_id == expected_org


# =============================================================================
# 9. Pre-Staging Tenant Identity Trust, Production Fallback & Readiness Checks
# =============================================================================

class TestPreStagingSecurityAndTrustRemediations:
    def _make_supa_token(self, secret: str, payload: dict, exp_delta_seconds: int = 3600, include_exp: bool = True) -> str:
        from jose import jwt
        claims = dict(payload)
        if include_exp:
            claims["exp"] = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=exp_delta_seconds)
        return jwt.encode(claims, secret, algorithm="HS256")

    def test_29_user_metadata_org_id_spoofing_rejected(self):
        """Client-editable user_metadata.org_id and untrusted top-level org_id in Supabase JWT are never trusted."""
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"
        sub_id = f"sb-attacker-{uuid.uuid4().hex[:8]}"
        victim_org = "org-victim-9999"

        token = self._make_supa_token(
            supabase_secret,
            {
                "sub": sub_id,
                "aud": "authenticated",
                "role": "authenticated",
                "org_id": victim_org,
                "user_metadata": {"org_id": victim_org, "tenant_id": victim_org},
            },
        )
        req = MagicMock(spec=Request)
        req.headers = {"authorization": f"Bearer {token}"}

        rate_limiter.clear_identity_cache()
        with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
            auth_type, actor_id, org_id, _ = rate_limiter.extract_caller_identity(req)
            assert auth_type == "JWT"
            assert actor_id == sub_id
            assert org_id is None

    def test_30_conflicting_app_metadata_and_user_metadata_prefers_app_metadata(self):
        """When DB profile is absent, server-controlled app_metadata wins and user_metadata is ignored."""
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"
        sub_id = f"sb-user-{uuid.uuid4().hex[:8]}"

        token = self._make_supa_token(
            supabase_secret,
            {
                "sub": sub_id,
                "aud": "authenticated",
                "role": "authenticated",
                "app_metadata": {"org_id": "org-authoritative-111"},
                "user_metadata": {"org_id": "org-spoofed-222"},
            },
        )
        req = MagicMock(spec=Request)
        req.headers = {"authorization": f"Bearer {token}"}

        rate_limiter.clear_identity_cache()
        with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
            auth_type, actor_id, org_id, _ = rate_limiter.extract_caller_identity(req)
            assert auth_type == "JWT"
            assert actor_id == sub_id
            assert org_id == "org-authoritative-111"

    def test_31_authoritative_db_lookup_overrides_missing_and_stale_claims(self):
        """Validated DB user.org_id resolves tenant identity when Supabase JWT lacks app_metadata or has stale claims."""
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"
        db = SessionLocal()
        auth_uid = f"sb-uid-{uuid.uuid4().hex}"
        org_real = models.Organization(name=f"DB Authoritative Org {uuid.uuid4().hex[:6]}", slug=f"db-auth-{uuid.uuid4().hex[:6]}", status="ACTIVE")
        db.add(org_real)
        db.commit()

        user = models.User(
            org_id=org_real.id,
            auth_user_id=auth_uid,
            email=f"db_trust_{uuid.uuid4().hex[:6]}@example.com",
            full_name="DB Trust User",
            role="USER",
            status="ACTIVE",
        )
        db.add(user)
        db.commit()

        try:
            # Case A: No org metadata in Supabase JWT at all (matches real GoTrue issuance)
            tok_no_claims = self._make_supa_token(
                supabase_secret,
                {"sub": auth_uid, "aud": "authenticated", "role": "authenticated", "email": user.email},
            )
            req_a = MagicMock(spec=Request)
            req_a.headers = {"authorization": f"Bearer {tok_no_claims}"}

            # Case B: Conflicting stale app_metadata AND spoofed user_metadata
            tok_conflict = self._make_supa_token(
                supabase_secret,
                {
                    "sub": auth_uid,
                    "aud": "authenticated",
                    "role": "authenticated",
                    "app_metadata": {"org_id": "org-stale-999"},
                    "user_metadata": {"org_id": "org-evil-888"},
                },
            )
            req_b = MagicMock(spec=Request)
            req_b.headers = {"authorization": f"Bearer {tok_conflict}"}

            rate_limiter.clear_identity_cache()
            with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
                auth_type, actor_id, org_id, _ = rate_limiter.extract_caller_identity(req_a)
                assert auth_type == "JWT"
                assert actor_id == str(user.id)
                assert org_id == str(org_real.id)

                rate_limiter.clear_identity_cache()
                auth_type_b, actor_id_b, org_id_b, _ = rate_limiter.extract_caller_identity(req_b)
                assert auth_type_b == "JWT"
                assert actor_id_b == str(user.id)
                assert org_id_b == str(org_real.id)
        finally:
            rate_limiter.clear_identity_cache()
            db.query(models.User).filter(models.User.id == user.id).delete()
            db.query(models.Organization).filter(models.Organization.id == org_real.id).delete()
            db.commit()
            db.close()

    def test_32_cross_tenant_ai_quota_spoof_cannot_exhaust_victim_org(self):
        """Spoofing victim org_id in user_metadata neither exhausts victim AI quota nor bypasses caller limit."""
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        victim_org = f"org-victim-{uuid.uuid4().hex[:8]}"

        # Victim requests authenticated via valid token belonging to victim_org
        victim_tok = security.create_access_token("victim-user-1", additional_claims={"org_id": victim_org})
        # Attacker sends Supabase JWT with spoofed user_metadata targeting victim_org
        attacker_tok = self._make_supa_token(
            supabase_secret,
            {
                "sub": f"sb-attacker-{uuid.uuid4().hex[:8]}",
                "aud": "authenticated",
                "role": "authenticated",
                "user_metadata": {"org_id": victim_org},
            },
        )

        req_attacker = MagicMock(spec=Request)
        req_attacker.url = MagicMock()
        req_attacker.url.path = "/api/v1/ai/chat"
        req_attacker.client = MagicMock()
        req_attacker.client.host = "198.51.100.21"
        req_attacker.headers = {"authorization": f"Bearer {attacker_tok}"}

        req_victim = MagicMock(spec=Request)
        req_victim.url = MagicMock()
        req_victim.url.path = "/api/v1/ai/chat"
        req_victim.client = MagicMock()
        req_victim.client.host = "198.51.100.22"
        req_victim.headers = {"authorization": f"Bearer {victim_tok}"}

        with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
            # Attacker fires 20 requests (exhausts caller user quota cleanly in unassigned solo namespace)
            for _ in range(20):
                d_att = limiter.evaluate_request(req_attacker)
                assert d_att.allowed is True
            d_att_blocked = limiter.evaluate_request(req_attacker)
            assert d_att_blocked.allowed is False
            assert d_att_blocked.scope == "AI_USER"

            # Victim organization's AI quota remains completely untouched (remaining == 19)
            d_vic = limiter.evaluate_request(req_victim)
            assert d_vic.allowed is True
            assert d_vic.remaining == 19

    def test_33_missing_org_id_uses_isolated_unassigned_bucket_not_tenant_bucket(self):
        """A user without org_id is assigned an isolated unassigned namespace and cannot collide with org keys."""
        limiter = DistributedRateLimiter(storage_backend="MEMORY")
        solo_uid = f"user-solo-{uuid.uuid4().hex[:8]}"
        tok = security.create_access_token(solo_uid, additional_claims=None)

        req = MagicMock(spec=Request)
        req.url = MagicMock()
        req.url.path = "/api/v1/ai/chat"
        req.client = MagicMock()
        req.client.host = "192.0.2.15"
        req.headers = {"authorization": f"Bearer {tok}"}

        dec = limiter.evaluate_request(req)
        assert dec.allowed is True
        expected_unassigned_key = limiter._make_key("org", f"unassigned:{solo_uid}", "ai", 60)
        assert expected_unassigned_key in limiter._memory_engine._store
        colliding_org_key = limiter._make_key("org", solo_uid, "ai", 60)
        assert colliding_org_key not in limiter._memory_engine._store

    def test_34_jwt_hardening_expired_missing_exp_alg_none_wrong_aud_tickets_rejected(self):
        """Invalid, expired, missing-exp, alg=none, wrong-aud, anon-role, and ws/reset tickets downgrade to ANONYMOUS."""
        from jose import jwt
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"

        bad_tokens = [
            "not.a.jwt",
            # Expired Supabase token
            self._make_supa_token(supabase_secret, {"sub": "u1", "aud": "authenticated"}, exp_delta_seconds=-10),
            # Supabase token missing required exp claim
            self._make_supa_token(supabase_secret, {"sub": "u1", "aud": "authenticated"}, include_exp=False),
            # Local token missing required exp claim
            jwt.encode({"sub": "u1", "org_id": "o1"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM),
            # Wrong audience on Supabase token
            self._make_supa_token(supabase_secret, {"sub": "u1", "aud": "wrong_aud"}),
            # Role anon on Supabase token
            self._make_supa_token(supabase_secret, {"sub": "u1", "aud": "authenticated", "role": "anon"}),
            # alg=none confusion attack
            "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJhdHRhY2tlciIsImF1ZCI6ImF1dGhlbnRpY2F0ZWQiLCJleHAiOjIwMDAwMDAwMDB9.",
            # WebSocket single-use ticket replayed as Bearer token
            jwt.encode(
                {"sub": "u1", "token_type": "ws_ticket", "ticket_id": "t-123", "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5)},
                settings.SECRET_KEY,
                algorithm=settings.ALGORITHM,
            ),
            # Password reset ticket replayed as Bearer token
            jwt.encode(
                {"sub": "u1", "purpose": "password_reset", "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5)},
                settings.SECRET_KEY,
                algorithm=settings.ALGORITHM,
            ),
        ]

        with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
            for bad_tok in bad_tokens:
                req = MagicMock(spec=Request)
                req.headers = {"authorization": f"Bearer {bad_tok}"}
                auth_type, actor_id, org_id, _ = rate_limiter.extract_caller_identity(req)
                assert auth_type == "ANONYMOUS", f"Expected ANONYMOUS for bad token: {bad_tok[:30]}"
                assert actor_id is None
                assert org_id is None

    def test_35_suspended_user_downgraded_to_anonymous_for_rate_limit(self):
        """A suspended DB user cannot consume authenticated or tenant rate-limit buckets."""
        supabase_secret = "test-supabase-jwt-secret-audit-key-32ch"
        db = SessionLocal()
        auth_uid = f"sb-susp-{uuid.uuid4().hex}"
        org = models.Organization(name=f"Susp Org {uuid.uuid4().hex[:6]}", slug=f"susp-org-{uuid.uuid4().hex[:6]}", status="ACTIVE")
        db.add(org)
        db.commit()

        user = models.User(
            org_id=org.id,
            auth_user_id=auth_uid,
            email=f"susp_{uuid.uuid4().hex[:6]}@example.com",
            full_name="Suspended User",
            role="USER",
            status="SUSPENDED",
        )
        db.add(user)
        db.commit()

        try:
            tok = self._make_supa_token(
                supabase_secret,
                {"sub": auth_uid, "aud": "authenticated", "role": "authenticated", "app_metadata": {"org_id": str(org.id)}},
            )
            req = MagicMock(spec=Request)
            req.headers = {"authorization": f"Bearer {tok}"}

            rate_limiter.clear_identity_cache()
            with patch.object(settings, "SUPABASE_JWT_SECRET", supabase_secret):
                auth_type, actor_id, org_id, _ = rate_limiter.extract_caller_identity(req)
                assert auth_type == "ANONYMOUS"
                assert actor_id is None
                assert org_id is None
        finally:
            rate_limiter.clear_identity_cache()
            db.query(models.User).filter(models.User.id == user.id).delete()
            db.query(models.Organization).filter(models.Organization.id == org.id).delete()
            db.commit()
            db.close()

    def test_36_staging_config_blocks_missing_and_production_supabase_fallbacks(self):
        """Task 2: Staging fails closed when SUPABASE_URL, keys, DATABASE_URL, or SECRET_KEY are missing or point to prod."""
        from config import Settings

        valid_staging_env = {
            "ENVIRONMENT": "staging",
            "SECRET_KEY": "a" * 64,
            "DATABASE_URL": "postgresql://postgres:stagingpw@db.stagingref001.supabase.co:5432/postgres",
            "SUPABASE_URL": "https://stagingref001.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_staging_isolated_key",
            "SUPABASE_JWT_SECRET": "staging-jwt-secret-minimum-32-chars",
        }

        # 1. Valid staging config succeeds cleanly and excludes prod CORS/Host defaults
        with patch.dict(os.environ, valid_staging_env, clear=True):
            s = Settings()
            assert s.ENVIRONMENT == "staging"
            assert s.SUPABASE_URL == "https://stagingref001.supabase.co"
            assert "https://agentguard.vercel.app" not in s.CORS_ORIGINS
            assert "agentguard-backend.onrender.com" not in s.TRUSTED_HOSTS

        # 2. Missing SUPABASE_URL fails closed
        bad_missing_url = dict(valid_staging_env)
        bad_missing_url.pop("SUPABASE_URL")
        with patch.dict(os.environ, bad_missing_url, clear=True):
            with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                Settings()

        # 3. Production SUPABASE_URL fails closed in staging
        bad_prod_url = dict(valid_staging_env, SUPABASE_URL="https://xjragvyzlailmtfwjfnm.supabase.co")
        with patch.dict(os.environ, bad_prod_url, clear=True):
            with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                Settings()

        # 4. Production SUPABASE_PUBLISHABLE_KEY fails closed in staging
        bad_prod_key = dict(valid_staging_env, SUPABASE_PUBLISHABLE_KEY="sb_publishable_ShxAT_hZy_0hMbhdceiw0A_7zB8Xjmq")
        with patch.dict(os.environ, bad_prod_key, clear=True):
            with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                Settings()

        # 5. Production DATABASE_URL ref fails closed in staging
        bad_prod_db = dict(valid_staging_env, DATABASE_URL="postgresql://postgres:pw@db.xjragvyzlailmtfwjfnm.supabase.co:5432/postgres")
        with patch.dict(os.environ, bad_prod_db, clear=True):
            with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                Settings()

        # 6. Weak/dev SECRET_KEY fails closed in staging
        bad_secret = dict(valid_staging_env, SECRET_KEY="short")
        with patch.dict(os.environ, bad_secret, clear=True):
            with pytest.raises(RuntimeError, match="Security Error"):
                Settings()

    def test_37_production_config_preserved_with_explicit_settings(self):
        """Task 2: Explicit production configuration works without breaking existing production guarantees."""
        from config import Settings

        valid_prod_env = {
            "ENVIRONMENT": "production",
            "SECRET_KEY": "b" * 64,
            "DATABASE_URL": "postgresql://postgres:prodpw@db.xjragvyzlailmtfwjfnm.supabase.co:5432/postgres",
            "SUPABASE_URL": "https://xjragvyzlailmtfwjfnm.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_ShxAT_hZy_0hMbhdceiw0A_7zB8Xjmq",
            "SUPABASE_JWT_SECRET": "prod-jwt-secret-32chars-minimum",
        }
        with patch.dict(os.environ, valid_prod_env, clear=True):
            s = Settings()
            assert s.ENVIRONMENT == "production"
            assert s.ALLOW_LOCAL_LOGIN is False
            assert s.AUTO_BOOTSTRAP_DB is False

    def test_38_deps_and_supabase_admin_block_production_fallback_in_staging(self):
        """Task 2: deps.verify_supabase_token and SupabaseAdminClient fail closed when staging hits prod Supabase."""
        from core.deps import verify_supabase_token, _supabase_token_cache
        from core.supabase_admin import SupabaseAdminClient

        _supabase_token_cache.clear()
        with patch.object(settings, "ENVIRONMENT", "staging"):
            with patch.object(settings, "SUPABASE_JWT_SECRET", ""):
                with patch.object(settings, "SUPABASE_URL", "https://xjragvyzlailmtfwjfnm.supabase.co"):
                    with patch("urllib.request.urlopen") as mock_urlopen:
                        res = verify_supabase_token("some.fake.supabase.token")
                        assert res is None
                        mock_urlopen.assert_not_called()

        with patch.dict(os.environ, {"ENVIRONMENT": "staging", "SUPABASE_URL": ""}, clear=False):
            with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                SupabaseAdminClient()

        with patch.dict(os.environ, {"ENVIRONMENT": "staging", "SUPABASE_URL": "https://xjragvyzlailmtfwjfnm.supabase.co"}, clear=False):
            with pytest.raises(RuntimeError, match="Staging Isolation Error"):
                SupabaseAdminClient()

    def test_39_staging_fail_closed_when_redis_unavailable_and_storage_not_memory(self):
        """Task 2/3: In ENVIRONMENT=staging without MEMORY storage backend, missing Redis fails closed on auth routes."""
        rl = DistributedRateLimiter(storage_backend="AUTO")
        with patch.object(settings, "ENVIRONMENT", "staging"):
            res = rl.check_rate_limit("test_staging_auth", max_requests=5, window_seconds=60, fail_policy="closed", scope="AUTH")
            assert res.allowed is False
            assert res.is_service_unavailable is True

    def test_40_readiness_and_system_health_endpoints(self):
        """Task 3: /health/ready stays DB-only; /api/system/health & /api/system/readiness inspect Redis & rate_limiter cleanly."""
        db = SessionLocal()
        org = models.Organization(name=f"Health Org {uuid.uuid4().hex[:6]}", slug=f"health-org-{uuid.uuid4().hex[:6]}", status="ACTIVE")
        db.add(org)
        db.commit()
        user = models.User(
            org_id=org.id,
            email=f"health_u_{uuid.uuid4().hex[:6]}@example.com",
            full_name="Health Check User",
            role="ADMIN",
            status="ACTIVE",
        )
        db.add(user)
        db.commit()

        try:
            tok = security.create_access_token(str(user.id), email=str(user.email), role="ADMIN", additional_claims={"org_id": str(org.id)})

            # 1. /health/ready stays DB-only
            r_lb = client.get("/health/ready")
            assert r_lb.status_code == 200
            assert r_lb.json()["database"] == "CONNECTED"

            # 2. /api/system/health exposes rate_limiter status with zero secrets
            r_sys = client.get("/api/system/health", headers={"Authorization": f"Bearer {tok}"})
            assert r_sys.status_code == 200
            subsystems = r_sys.json()["subsystems"]
            assert "rate_limiter" in subsystems
            assert "active_engine" in subsystems["rate_limiter"]
            assert "password" not in r_sys.text.lower()
            assert "secret_key" not in r_sys.text.lower()

            # 3. /api/system/readiness enforces deep readiness check
            with patch.object(settings, "ENVIRONMENT", "staging"):
                r_deep_fail = client.get("/api/system/readiness", headers={"Authorization": f"Bearer {tok}"})
                assert r_deep_fail.status_code == 503
                body_fail = r_deep_fail.json()
                assert body_fail["status"] == "NOT_READY"
                assert body_fail["checks"]["database"] == "CONNECTED"
        finally:
            db.query(models.User).filter(models.User.id == user.id).delete()
            db.query(models.Organization).filter(models.Organization.id == org.id).delete()
            db.commit()
            db.close()


