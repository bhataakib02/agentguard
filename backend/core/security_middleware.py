"""
HTTP Transport Security Middlewares for AGENTGUARD (RSK-16 & RSK-17).

Provides:
1. AgentGuardTrustedHostMiddleware(TrustedHostMiddleware):
   - Enforces settings.TRUSTED_HOSTS strictly against the raw HTTP Host header
     (ignoring X-Forwarded-Host).
   - Rejects duplicate Host headers, missing/empty hosts, and wildcards in strict
     cloud environments without relying on open www redirects.
   - Preserves platform health-probe traffic (/health/live, /health/ready, and
     aliases) only when the Host header is an internal private/loopback IPv4
     literal, while still rejecting untrusted external domain Host headers on health paths.

2. SecurityHeadersMiddleware:
   - Pure ASGI wrapper attaching consistent security headers to all HTTP
     responses (including 400, 429, 500, and 503 error envelopes).
   - Emits Strict-Transport-Security only when HTTPS requirements are satisfied
     (production/staging over https or trusted X-Forwarded-Proto: https).
"""

import ipaddress
from typing import List, Optional, Sequence, Tuple
from starlette.datastructures import Headers
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from config import settings

HEALTH_PROBE_PATHS = frozenset({
    "/health/live",
    "/health/liveness",
    "/health/ready",
    "/health/readiness",
    "/api/health/live",
    "/api/health/ready",
    "/api/v1/health/live",
    "/api/v1/health/ready",
})

DOCS_PATHS = frozenset({"/docs", "/redoc"})

API_CSP_POLICY = (
    "default-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'none'"
)

DOCS_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)


def _extract_raw_host(headers: Headers) -> Optional[str]:
    """Extracts a single lowercase hostname (stripping bracketed/unbracketed port)."""
    host_values = headers.getlist("host")
    if len(host_values) != 1:
        return None
    raw = host_values[0].strip().lower()
    if not raw or any(ch.isspace() for ch in raw) or "/" in raw or "\\" in raw or "@" in raw:
        return None

    # Bracketed IPv6 literal (e.g. [::1]:8000)
    if raw.startswith("["):
        end_bracket = raw.find("]")
        if end_bracket <= 1:
            return None
        addr = raw[1:end_bracket]
        remainder = raw[end_bracket + 1:]
        if remainder and (not remainder.startswith(":") or not remainder[1:].isdigit()):
            return None
        return addr

    # host:port
    if ":" in raw:
        host_part, port_part = raw.rsplit(":", 1)
        if ":" in host_part or not port_part.isdigit():
            return None
        return host_part
    return raw


def _is_internal_health_ip(hostname: str) -> bool:
    """Allows platform internal IPv4 health-probe host headers only on stateless health endpoints."""
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    if ip_obj.version != 4:
        return ip_obj.is_loopback
    # Permit RFC1918 private or loopback IPv4 literals; exclude cloud metadata/link-local 169.254.0.0/16
    return ip_obj.is_loopback or (ip_obj.is_private and not ip_obj.is_link_local)


def _normalize_allowed_hosts(raw_hosts: Sequence[str], strict_cloud: bool) -> List[str]:
    normalized: List[str] = []
    for entry in raw_hosts:
        cleaned = str(entry or "").strip().lower()
        if not cleaned:
            continue
        if cleaned.startswith("[") and "]" in cleaned:
            cleaned = cleaned[1:cleaned.find("]")]
        elif ":" in cleaned and cleaned.count(":") == 1:
            cleaned = cleaned.split(":", 1)[0]
        if strict_cloud and "*" in cleaned:
            continue
        normalized.append(cleaned)
    return normalized


class AgentGuardTrustedHostMiddleware(TrustedHostMiddleware):
    """
    Starlette TrustedHostMiddleware subclass bound dynamically to settings.TRUSTED_HOSTS.
    Ignores X-Forwarded-Host to prevent host header spoofing.
    """

    def __init__(
        self,
        app: ASGIApp,
        allowed_hosts: Optional[Sequence[str]] = None,
        www_redirect: bool = False,
    ) -> None:
        initial = list(allowed_hosts) if allowed_hosts is not None else list(getattr(settings, "TRUSTED_HOSTS", []))
        super().__init__(app=app, allowed_hosts=initial, www_redirect=www_redirect)

    def _current_allowed_hosts(self) -> Tuple[List[str], bool]:
        env_name = getattr(settings, "ENVIRONMENT", "production").strip().lower()
        strict_cloud = env_name in ("production", "staging")
        configured = getattr(settings, "TRUSTED_HOSTS", [])
        hosts = _normalize_allowed_hosts(configured, strict_cloud=strict_cloud)
        allow_any = (not strict_cloud) and ("*" in hosts)
        return hosts, allow_any

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        allowed_hosts, allow_any = self._current_allowed_hosts()
        if allow_any:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        host = _extract_raw_host(headers)
        path = (scope.get("path") or "").rstrip("/") or "/"

        is_valid = False
        if host:
            for pattern in allowed_hosts:
                if host == pattern or (pattern.startswith("*.") and host.endswith(pattern[1:])):
                    is_valid = True
                    break
            if not is_valid and scope["type"] == "http" and path in HEALTH_PROBE_PATHS:
                is_valid = _is_internal_health_ip(host)

        if is_valid:
            await self.app(scope, receive, send)
            return

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008, "reason": "Invalid host header"})
            return

        response = PlainTextResponse("Invalid host header", status_code=400)
        await response(scope, receive, send)


class SecurityHeadersMiddleware:
    """
    Pure ASGI middleware that attaches hardened HTTP security response headers
    across normal API responses and error responses (400, 429, 500, 503).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _is_https_request(scope: Scope) -> bool:
        scheme = str(scope.get("scheme") or "").lower()
        if scheme == "https":
            return True
        headers = Headers(scope=scope)
        xf_proto = headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        return xf_proto == "https"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = (scope.get("path") or "").rstrip("/") or "/"
        env_name = getattr(settings, "ENVIRONMENT", "production").strip().lower()
        should_set_hsts = env_name in ("production", "staging") and self._is_https_request(scope)
        csp_policy = DOCS_CSP_POLICY if path in DOCS_PATHS else API_CSP_POLICY

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in raw_headers}

                defaults: List[Tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                    (b"content-security-policy", csp_policy.encode("latin-1")),
                ]
                if should_set_hsts:
                    defaults.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )

                for name, value in defaults:
                    if name not in existing_keys:
                        raw_headers.append((name, value))

                message["headers"] = raw_headers
            await send(message)

        await self.app(scope, receive, send_with_security_headers)
