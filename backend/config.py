import os
import re
from dotenv import load_dotenv

# Load environment variables from .env if present
env_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(env_path):
    load_dotenv(env_path)

_PROD_SUPABASE_REF = "xjragvyzlailmtfwjfnm"
_PROD_SUPABASE_URL = "https://xjragvyzlailmtfwjfnm.supabase.co"
_PROD_SUPABASE_PUBLISHABLE_KEY = "sb_publishable_ShxAT_hZy_0hMbhdceiw0A_7zB8Xjmq"
_PROD_FRONTEND_ORIGINS = (
    "https://agentguard.vercel.app",
    "https://agentguard-beta-ten.vercel.app",
)
_PROD_HOSTNAMES = (
    "agentguard.vercel.app",
    "agentguard-beta-ten.vercel.app",
    "agentguard-backend.onrender.com",
    "agentguard-spfg.onrender.com",
)
_STAGING_REGEX_FORBIDDEN_SAMPLES = (
    "https://evil-attacker.vercel.app",
    "https://agentguard.vercel.app",
    "https://agentguard-beta-ten.vercel.app",
    "https://attacker.example.com",
    "http://localhost:3000",
)


class Settings:
    PROJECT_NAME: str = "AGENTGUARD"
    TAGLINE: str = "Runtime Control Plane for Autonomous AI"
    API_V1_STR: str = "/api"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    def __init__(self):
        self.reload()

    def reload(self):
        # Environment configuration
        self.ENVIRONMENT = os.getenv("ENVIRONMENT", "production").lower()
        is_prod = self.ENVIRONMENT == "production"
        is_staging = self.ENVIRONMENT == "staging"
        is_strict_cloud = is_prod or is_staging

        # Git Commit Identification (Injected by Render as RENDER_GIT_COMMIT, or fallback)
        self.COMMIT_SHA = (
            os.getenv("RENDER_GIT_COMMIT", "").strip()
            or os.getenv("GIT_COMMIT_SHA", "").strip()
            or "ae95d84"
        )

        raw_secret = os.getenv("SECRET_KEY", "").strip()
        insecure_placeholders = {
            "",
            "change-this-to-a-secure-random-32-byte-hex-key",
            "agentguard-super-secret-production-key-2026",
            "agentguard-default-signing-key",
            "agentguard-dev-stable-signing-key-2026-secure",
            "agentguard-default-key-for-dev",
        }

        if is_strict_cloud:
            if not raw_secret or raw_secret in insecure_placeholders or len(raw_secret) < 32:
                raise RuntimeError(
                    f"[AgentGuard Security Error] {self.ENVIRONMENT.capitalize()} environment requires a strong, securely provisioned SECRET_KEY (minimum 32 characters). "
                    f"Ephemeral key generation or insecure default keys in {self.ENVIRONMENT} are strictly prohibited."
                )
            self.SECRET_KEY = raw_secret
        else:
            # In development/testing, use a stable deterministic key if not set
            if not raw_secret or raw_secret in insecure_placeholders:
                self.SECRET_KEY = "agentguard-dev-stable-signing-key-2026-secure"
            else:
                self.SECRET_KEY = raw_secret

        # Local password authentication policy:
        # In production, local-login fallback is strictly disabled unless explicitly enabled via environment variable
        self.ALLOW_LOCAL_LOGIN = os.getenv(
            "ALLOW_LOCAL_LOGIN",
            "False" if is_prod else "True"
        ).lower() in ("true", "1")

        # CORS configuration
        cors_origins_env = os.getenv("CORS_ORIGINS", "")
        if cors_origins_env:
            self.CORS_ORIGINS = [origin.strip() for origin in cors_origins_env.split(",") if origin.strip()]
        elif is_prod:
            self.CORS_ORIGINS = [
                "https://agentguard.vercel.app",
                "https://agentguard-beta-ten.vercel.app",
            ]
        elif is_staging:
            self.CORS_ORIGINS = [
                "https://agentguard-staging.vercel.app",
            ]
        else:
            self.CORS_ORIGINS = [
                "http://localhost:3000",
                "http://127.0.0.1:3000",
                "http://localhost:8000",
                "http://127.0.0.1:8000",
                "https://agentguard.vercel.app",
                "https://agentguard-beta-ten.vercel.app",
            ]

        raw_cors_regex = os.getenv("CORS_ORIGIN_REGEX", "").strip()
        self.CORS_ORIGIN_REGEX = raw_cors_regex if raw_cors_regex else (
            None if is_strict_cloud else r"^https://([a-zA-Z0-9_-]+\.)?vercel\.app$"
        )

        # Trusted Hosts Configuration
        trusted_hosts_env = os.getenv("TRUSTED_HOSTS", "")
        if trusted_hosts_env:
            self.TRUSTED_HOSTS = [h.strip().lower() for h in trusted_hosts_env.split(",") if h.strip()]
        elif is_prod:
            self.TRUSTED_HOSTS = [
                "localhost",
                "127.0.0.1",
                "testserver",
                "agentguard.vercel.app",
                "agentguard-beta-ten.vercel.app",
                "agentguard-backend.onrender.com",
                "agentguard-spfg.onrender.com",
            ]
        elif is_staging:
            self.TRUSTED_HOSTS = [
                "agentguard-staging-backend.onrender.com",
                "localhost",
                "127.0.0.1",
                "testserver",
            ]
        else:
            self.TRUSTED_HOSTS = [
                "localhost",
                "127.0.0.1",
                "::1",
                "testserver",
            ]

        if is_staging and (not self.TRUSTED_HOSTS or any("*" in h for h in self.TRUSTED_HOSTS)):
            raise RuntimeError(
                "[AgentGuard Staging Isolation Error] Staging TRUSTED_HOSTS cannot be empty or contain wildcard '*'."
            )

        if is_prod:
            if not self.TRUSTED_HOSTS or any("*" in h for h in self.TRUSTED_HOSTS):
                raise RuntimeError(
                    "[AgentGuard Production Security Error] Production TRUSTED_HOSTS cannot be empty or contain wildcard '*'."
                )
            for host in self.TRUSTED_HOSTS:
                if "staging" in host.lower():
                    raise RuntimeError(
                        f"[AgentGuard Production Isolation Error] Production TRUSTED_HOSTS cannot include staging host '{host}'."
                    )

        if is_staging:
            if not self.CORS_ORIGINS or "*" in self.CORS_ORIGINS:
                raise RuntimeError(
                    "[AgentGuard Staging Isolation Error] Staging CORS_ORIGINS cannot be empty or contain wildcard '*'."
                )
            for origin in self.CORS_ORIGINS:
                origin_lower = origin.lower().rstrip("/")
                if any(prod_host in origin_lower for prod_host in _PROD_HOSTNAMES):
                    raise RuntimeError(
                        f"[AgentGuard Staging Isolation Error] Staging CORS_ORIGINS cannot include production origin '{origin}'."
                    )

            if self.CORS_ORIGIN_REGEX:
                try:
                    compiled_regex = re.compile(self.CORS_ORIGIN_REGEX)
                except re.error as exc:
                    raise RuntimeError(
                        f"[AgentGuard Staging Isolation Error] Invalid CORS_ORIGIN_REGEX in staging: {exc}"
                    )
                for forbidden_sample in _STAGING_REGEX_FORBIDDEN_SAMPLES:
                    if compiled_regex.fullmatch(forbidden_sample):
                        raise RuntimeError(
                            "[AgentGuard Staging Isolation Error] Overly permissive CORS_ORIGIN_REGEX in staging: "
                            f"pattern admits prohibited origin '{forbidden_sample}'."
                        )

            for host in self.TRUSTED_HOSTS:
                host_lower = host.lower().strip()
                if any(prod_host in host_lower for prod_host in _PROD_HOSTNAMES):
                    raise RuntimeError(
                        f"[AgentGuard Staging Isolation Error] Staging TRUSTED_HOSTS cannot include production host '{host}'."
                    )

        # Sandbox Billing Checkout URL (never falls back to hardcoded external domain in production)
        self.BILLING_SANDBOX_CHECKOUT_BASE_URL = (
            os.getenv("BILLING_SANDBOX_CHECKOUT_BASE_URL", "").strip()
            or os.getenv("FRONTEND_URL", "").strip()
            or os.getenv("NEXT_PUBLIC_SITE_URL", "").strip()
        ).rstrip("/")

        # Database Connection Pool Settings
        self.DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "10"))
        self.DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "20"))
        self.DB_POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", "30"))

        # Database Initialization / Migration Strategy
        # In production/staging, do not run automated DDL schema migrations during web startup
        self.AUTO_BOOTSTRAP_DB = os.getenv(
            "AUTO_BOOTSTRAP_DB",
            "False" if is_strict_cloud else "True"
        ).lower() in ("true", "1")

        # Supabase PostgreSQL Configuration
        raw_sb_url = os.getenv("SUPABASE_URL", "").strip()
        raw_sb_pub_key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
        raw_sb_jwt_secret = os.getenv("SUPABASE_JWT_SECRET", "").strip()

        if is_staging:
            if not raw_sb_url or not raw_sb_url.startswith("https://") or _PROD_SUPABASE_REF in raw_sb_url.lower():
                raise RuntimeError(
                    "[AgentGuard Staging Isolation Error] Staging requires an explicit non-production SUPABASE_URL. "
                    "Silent fallback to the production Supabase project is strictly prohibited."
                )
            if (
                not raw_sb_pub_key
                or raw_sb_pub_key == _PROD_SUPABASE_PUBLISHABLE_KEY
                or raw_sb_pub_key.startswith("your-")
            ):
                raise RuntimeError(
                    "[AgentGuard Staging Isolation Error] Staging requires an explicit non-production SUPABASE_PUBLISHABLE_KEY."
                )
            if not raw_sb_jwt_secret or len(raw_sb_jwt_secret) < 16:
                raise RuntimeError(
                    "[AgentGuard Staging Isolation Error] Staging requires an explicit SUPABASE_JWT_SECRET (>= 16 characters)."
                )
            self.SUPABASE_URL = raw_sb_url
            self.SUPABASE_PUBLISHABLE_KEY = raw_sb_pub_key
            self.SUPABASE_JWT_SECRET = raw_sb_jwt_secret
        else:
            self.SUPABASE_URL = raw_sb_url or _PROD_SUPABASE_URL
            self.SUPABASE_PUBLISHABLE_KEY = raw_sb_pub_key or _PROD_SUPABASE_PUBLISHABLE_KEY
            self.SUPABASE_JWT_SECRET = raw_sb_jwt_secret

        # DATABASE_URL for Supabase PostgreSQL
        raw_db_url = os.getenv("DATABASE_URL", "").strip()

        if raw_db_url.startswith("postgres://"):
            normalized_db_url = raw_db_url.replace("postgres://", "postgresql://", 1)
        elif raw_db_url.startswith("postgresql://"):
            normalized_db_url = raw_db_url
        else:
            normalized_db_url = ""

        if is_staging:
            if not normalized_db_url:
                raise RuntimeError(
                    "[AgentGuard Staging Isolation Error] Staging requires a valid PostgreSQL DATABASE_URL. "
                    "Silent fallback to SQLite in staging is strictly prohibited."
                )
            if _PROD_SUPABASE_REF in normalized_db_url.lower():
                raise RuntimeError(
                    "[AgentGuard Staging Isolation Error] Staging DATABASE_URL cannot target the production Supabase database."
                )
            self.DATABASE_URL = normalized_db_url
        elif normalized_db_url:
            self.DATABASE_URL = normalized_db_url
        elif is_prod:
            raise RuntimeError(
                "[AgentGuard Configuration Error] Production environment requires a valid PostgreSQL DATABASE_URL. "
                "Silent fallback to SQLite in production is strictly prohibited."
            )
        else:
            # Explicit SQLite fallback allowed only for development/testing
            self.DATABASE_URL = raw_db_url or f"sqlite:///{os.path.join(os.path.dirname(__file__), 'agentguard.db')}"

        # -------------------------------------------------------------------------
        # PHASE 6D: Production Infrastructure Configuration
        # -------------------------------------------------------------------------
        # Redis & Celery Message Broker
        self.REDIS_URL = os.getenv("REDIS_URL", "").strip()
        self.CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "").strip() or self.REDIS_URL or "redis://localhost:6379/0"
        self.CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "").strip() or self.REDIS_URL or "redis://localhost:6379/0"
        raw_eager = os.getenv("CELERY_TASK_ALWAYS_EAGER", "").strip().lower()
        if raw_eager:
            self.CELERY_TASK_ALWAYS_EAGER = raw_eager in ("true", "1")
        else:
            self.CELERY_TASK_ALWAYS_EAGER = not bool(self.REDIS_URL)

        # -------------------------------------------------------------------------
        # AG-SEC-02: Global Distributed Rate Limiting Configuration
        # -------------------------------------------------------------------------
        self.RATE_LIMIT_ENABLED = os.getenv("RATE_LIMIT_ENABLED", "True").lower() in ("true", "1")
        self.RATE_LIMIT_REDIS_URL = os.getenv("RATE_LIMIT_REDIS_URL", "").strip() or self.REDIS_URL
        self.RATE_LIMIT_PUBLIC_LIMIT = int(os.getenv("RATE_LIMIT_PUBLIC_LIMIT", "60"))
        self.RATE_LIMIT_AUTH_LIMIT = int(os.getenv("RATE_LIMIT_AUTH_LIMIT", "5"))
        self.RATE_LIMIT_MACHINE_AUTH_LIMIT = int(os.getenv("RATE_LIMIT_MACHINE_AUTH_LIMIT", "30"))
        self.RATE_LIMIT_API_KEY_LIMIT = int(os.getenv("RATE_LIMIT_API_KEY_LIMIT", "1200"))
        self.RATE_LIMIT_AI_USER_LIMIT = int(os.getenv("RATE_LIMIT_AI_USER_LIMIT", "20"))
        self.RATE_LIMIT_AI_TENANT_LIMIT = int(os.getenv("RATE_LIMIT_AI_TENANT_LIMIT", "100"))
        self.RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
        self.RATE_LIMIT_STORAGE_BACKEND = os.getenv("RATE_LIMIT_STORAGE_BACKEND", "AUTO").upper().strip()  # AUTO, REDIS, MEMORY
        self.RATE_LIMIT_TRUSTED_PROXIES = os.getenv(
            "RATE_LIMIT_TRUSTED_PROXIES",
            "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
        )
        self.RATE_LIMIT_TRUST_CLOUDFLARE_HEADERS = os.getenv(
            "RATE_LIMIT_TRUST_CLOUDFLARE_HEADERS",
            "False"
        ).lower() in ("true", "1")

        # Email / Brevo / Resend / SMTP Delivery
        self.EMAIL_PROVIDER = os.getenv("EMAIL_PROVIDER", "NONE").upper()  # NONE, BREVO, RESEND, SMTP, MOCK
        self.BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()
        self.BREVO_FROM_EMAIL = os.getenv("BREVO_FROM_EMAIL", "").strip()
        self.BREVO_FROM_NAME = os.getenv("BREVO_FROM_NAME", "AGENTGUARD").strip() or "AGENTGUARD"
        self.RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
        self.RESEND_FROM_EMAIL = os.getenv("RESEND_FROM_EMAIL", "AgentGuard <onboarding@resend.dev>").strip()
        self.SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
        self.SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
        self.SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip()
        self.SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "").strip()
        self.SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "True").lower() in ("true", "1")
        self.SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", "noreply@agentguard.com").strip()

        # Object / Report Storage
        self.OBJECT_STORAGE_PROVIDER = os.getenv("OBJECT_STORAGE_PROVIDER", "LOCAL").upper()  # LOCAL, S3
        self.S3_ENDPOINT = os.getenv("S3_ENDPOINT", "").strip()
        self.S3_BUCKET = os.getenv("S3_BUCKET", "").strip()
        self.S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "").strip()
        self.S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "").strip()
        self.S3_REGION = os.getenv("S3_REGION", "us-east-1").strip()

        # Data Governance & Retention
        self.AUDIT_LOG_RETENTION_DAYS = int(os.getenv("AUDIT_LOG_RETENTION_DAYS", "365"))
        self.TELEMETRY_RETENTION_DAYS = int(os.getenv("TELEMETRY_RETENTION_DAYS", "90"))
        self.EXPIRED_SESSION_RETENTION_DAYS = int(os.getenv("EXPIRED_SESSION_RETENTION_DAYS", "7"))

        # LLM Provider Configuration for AI Assistant & Intelligence
        self.LLM_PROVIDER = os.getenv("LLM_PROVIDER", "AUTO").upper()  # AUTO, OPENAI, ANTHROPIC, GEMINI, NONE
        self.OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
        self.OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
        self.ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
        self.ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022").strip()
        self.GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
        self.GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash").strip()

        # -------------------------------------------------------------------------
        # SIEM Log Streaming & Asynchronous Forwarder Pipeline Configuration
        # -------------------------------------------------------------------------
        self.SIEM_FORWARDER_URL = os.getenv("SIEM_FORWARDER_URL", "").strip()
        self.SIEM_AUTH_TOKEN = os.getenv("SIEM_AUTH_TOKEN", "").strip()
        self.SIEM_PROVIDER = os.getenv("SIEM_PROVIDER", "GENERIC_HTTP").upper().strip()  # GENERIC_HTTP, SPLUNK_HEC, DATADOG
        self.SIEM_FORMAT = os.getenv("SIEM_FORMAT", "JSONL").upper().strip()  # JSONL, CEF
        self.SIEM_BATCH_SIZE = int(os.getenv("SIEM_BATCH_SIZE", "100"))
        self.SIEM_TIMEOUT_SECONDS = int(os.getenv("SIEM_TIMEOUT_SECONDS", "10"))
        self.SIEM_MAX_RETRIES = int(os.getenv("SIEM_MAX_RETRIES", "3"))

        # Dedicated SIEM Provider Specific Credentials & URLs
        self.SPLUNK_HEC_URL = os.getenv("SPLUNK_HEC_URL", "").strip()
        self.SPLUNK_HEC_TOKEN = os.getenv("SPLUNK_HEC_TOKEN", "").strip()
        # -------------------------------------------------------------------------
        # External Isolated Sandbox Execution Provider Configuration
        # -------------------------------------------------------------------------
        self.SANDBOX_PROVIDER = os.getenv("SANDBOX_PROVIDER", "NOT_CONFIGURED").upper().strip()  # NOT_CONFIGURED, REMOTE_WORKER, GVISOR, FIRECRACKER, MOCK_TEST_WORKER
        self.SANDBOX_ENDPOINT_URL = os.getenv("SANDBOX_ENDPOINT_URL", "").strip()
        self.SANDBOX_API_KEY = os.getenv("SANDBOX_API_KEY", "").strip()
        self.SANDBOX_DEFAULT_TIMEOUT_SECONDS = int(os.getenv("SANDBOX_DEFAULT_TIMEOUT_SECONDS", "30"))
        self.SANDBOX_MAX_MEMORY_MB = int(os.getenv("SANDBOX_MAX_MEMORY_MB", "512"))
        self.SANDBOX_MAX_CPU_CORES = float(os.getenv("SANDBOX_MAX_CPU_CORES", "1.0"))
        self.SANDBOX_MAX_PROCESSES = int(os.getenv("SANDBOX_MAX_PROCESSES", "32"))
        self.SANDBOX_MAX_OUTPUT_SIZE_BYTES = int(os.getenv("SANDBOX_MAX_OUTPUT_SIZE_BYTES", "65536"))  # 64 KB
        self.SANDBOX_ALLOW_NETWORK = os.getenv("SANDBOX_ALLOW_NETWORK", "False").lower() in ("true", "1")
        self.SANDBOX_ARTIFACT_RETENTION_HOURS = int(os.getenv("SANDBOX_ARTIFACT_RETENTION_HOURS", "24"))

settings = Settings()



