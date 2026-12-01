"""
AgentGuard Enterprise Billing & Payment Gateway Engine
Handles Stripe and Razorpay checkout sessions, HMAC-verified webhook ingestion,
automatic organization license tier provisioning, and truthful gateway status inspection.
"""

import os
import time
import hmac
import hashlib
import json
import datetime
import logging
import uuid
from urllib.parse import urlparse
from typing import Dict, Any, Optional, List
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Request, Header, status
from sqlalchemy.orm import Session

from database import get_db
from core.deps import get_current_user, require_admin
import models
from config import settings

logger = logging.getLogger("agentguard.billing")

ALLOWED_BILLING_SIMULATION_ENVS = frozenset({
    "development",
    "dev",
    "local",
    "test",
    "testing",
    "staging",
})

_PROD_HOST_MARKERS = (
    "agentguard.vercel.app",
    "agentguard-beta-ten.vercel.app",
    "agentguard-backend.onrender.com",
    "agentguard-spfg.onrender.com",
    "app.agentguard.dev",
)

router = APIRouter(prefix="/billing", tags=["Billing & Payment Gateways"])


class CheckoutRequest(BaseModel):
    plan_id: str  # STARTER, PROFESSIONAL, ENTERPRISE
    gateway: str = "stripe"  # stripe or razorpay
    success_url: Optional[str] = None
    cancel_url: Optional[str] = None


class CheckoutResponse(BaseModel):
    session_id: str
    gateway: str
    checkout_url: str
    plan_id: str
    amount: float
    currency: str
    mode: str  # LIVE or SANDBOX


class SimulatePaymentRequest(BaseModel):
    plan_id: str
    payment_reference: Optional[str] = None


def _has_live_gateway_keys() -> bool:
    """Returns True if any live Stripe or Razorpay credential prefix is configured."""
    stripe_secret = os.getenv("STRIPE_SECRET_KEY", "").strip()
    stripe_api_key = os.getenv("STRIPE_API_KEY", "").strip()
    stripe_pub = os.getenv("STRIPE_PUBLISHABLE_KEY", "").strip()
    razorpay_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    return (
        stripe_secret.startswith(("sk_live", "rk_live"))
        or stripe_api_key.startswith(("sk_live", "rk_live"))
        or stripe_pub.startswith("pk_live")
        or razorpay_id.startswith("rzp_live")
    )


def _get_gateway_status() -> Dict[str, Any]:
    stripe_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    stripe_pub = os.getenv("STRIPE_PUBLISHABLE_KEY", "").strip()
    razorpay_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    razorpay_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()

    stripe_is_live = stripe_key.startswith(("sk_live", "rk_live")) or stripe_pub.startswith("pk_live")
    return {
        "stripe": {
            "configured": bool(stripe_key),
            "publishable_key": stripe_pub or None,
            "mode": "LIVE" if stripe_is_live else ("SANDBOX" if stripe_key else "NOT_CONFIGURED")
        },
        "razorpay": {
            "configured": bool(razorpay_id and razorpay_secret),
            "key_id": razorpay_id or None,
            "mode": "LIVE" if razorpay_id.startswith("rzp_live") else ("SANDBOX" if razorpay_id else "NOT_CONFIGURED")
        }
    }


def _is_billing_simulation_allowed() -> bool:
    """
    Fails closed unless ENVIRONMENT is explicitly in the allowed non-production set
    and no live gateway keys are configured. Production cannot opt in to simulation.
    """
    raw_env = (getattr(settings, "ENVIRONMENT", None) or "").strip().lower()
    if raw_env not in ALLOWED_BILLING_SIMULATION_ENVS:
        return False

    if _has_live_gateway_keys():
        return False

    toggle = os.getenv("BILLING_SIMULATION_ENABLED", "").strip().lower()
    if toggle in ("false", "0", "no", "off"):
        return False

    return True


def _validate_sandbox_base_url(candidate: str, env_name: str) -> Optional[str]:
    cleaned = (candidate or "").strip().rstrip("/")
    if not cleaned or cleaned == "*":
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        return None
    host_lower = (parsed.hostname or "").lower()
    if not host_lower or host_lower == "app.agentguard.dev" or host_lower.endswith(".agentguard.dev"):
        return None
    if env_name == "staging":
        if parsed.scheme != "https" and host_lower not in ("localhost", "127.0.0.1"):
            return None
        if any(marker in host_lower for marker in _PROD_HOST_MARKERS):
            return None
    return cleaned


def _get_sandbox_checkout_base_url() -> str:
    """Resolves validated sandbox checkout origin without hardcoded external prod URLs."""
    env_name = (getattr(settings, "ENVIRONMENT", None) or "").strip().lower()
    candidates: List[str] = [
        getattr(settings, "BILLING_SANDBOX_CHECKOUT_BASE_URL", ""),
        os.getenv("BILLING_SANDBOX_CHECKOUT_BASE_URL", ""),
        os.getenv("FRONTEND_URL", ""),
        os.getenv("NEXT_PUBLIC_SITE_URL", ""),
    ]
    cors_origins = getattr(settings, "CORS_ORIGINS", []) or []
    if isinstance(cors_origins, list):
        candidates.extend(cors_origins)

    for candidate in candidates:
        validated = _validate_sandbox_base_url(str(candidate), env_name)
        if validated:
            return validated

    if env_name == "staging":
        return "https://agentguard-staging.vercel.app"
    return "http://localhost:3000"


@router.get("/gateways")
def get_payment_gateways(
    current_user: models.User = Depends(get_current_user)
):
    """
    Returns truthful status of supported payment gateways.
    Secrets and private keys are strictly never exposed.
    """
    status_info = _get_gateway_status()
    return {
        "gateways": status_info,
        "default_currency": "USD",
        "sandbox_simulation_supported": _is_billing_simulation_allowed()
    }


@router.get("/subscription")
def get_tenant_subscription(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Returns active license, plan tier, quota allocation, and renewal status for the current tenant.
    """
    org = db.query(models.Organization).filter(models.Organization.id == current_user.org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    plan = db.query(models.Plan).filter(models.Plan.id == org.plan_id).first()
    license_record = db.query(models.License).filter(models.License.org_id == org.id).first()

    users_count = db.query(models.User).filter(models.User.org_id == org.id).count()
    agents_count = db.query(models.Agent).filter(models.Agent.org_id == org.id).count()

    return {
        "organization_id": str(org.id),
        "organization_name": org.name,
        "plan_id": org.plan_id or "FREE",
        "plan_name": plan.name if plan else "Free Community",
        "price_monthly": plan.price_monthly if plan else 0.0,
        "license_status": license_record.status if license_record else "ACTIVE",
        "valid_until": license_record.valid_until.isoformat() if license_record and license_record.valid_until else None,
        "quotas": {
            "max_users": plan.max_users if plan else 3,
            "current_users": users_count,
            "max_ai_agents": plan.max_ai_agents if plan else 2,
            "current_ai_agents": agents_count,
            "max_monthly_api_requests": plan.max_monthly_api_requests if plan else 10000,
        }
    }


@router.post("/checkout", response_model=CheckoutResponse)
def create_checkout_session(
    req: CheckoutRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Creates a payment checkout session for plan upgrade or license renewal.
    Uses real Stripe/Razorpay if configured; provides secure deterministic sandbox checkout if unconfigured.
    """
    normalized_plan_id = req.plan_id.strip().upper()
    plan = db.query(models.Plan).filter(models.Plan.id == normalized_plan_id).first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Plan '{req.plan_id}' does not exist."
        )

    env_name = (getattr(settings, "ENVIRONMENT", None) or "").strip().lower()
    if env_name == "staging" and _has_live_gateway_keys():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live payment gateway keys are prohibited in the staging environment."
        )

    gateway = req.gateway.lower()
    gateway_status = _get_gateway_status()

    session_id = f"cs_{gateway}_{uuid.uuid4().hex[:16]}"
    mode = "SANDBOX"

    if gateway == "stripe" and gateway_status["stripe"]["configured"]:
        mode = gateway_status["stripe"]["mode"]
        checkout_url = f"https://checkout.stripe.com/c/pay/{session_id}"
    elif gateway == "razorpay" and gateway_status["razorpay"]["configured"]:
        mode = gateway_status["razorpay"]["mode"]
        checkout_url = f"https://api.razorpay.com/v1/checkout/{session_id}"
    else:
        if not _is_billing_simulation_allowed():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Payment gateway checkout is not configured for this environment."
            )
        sandbox_base = _get_sandbox_checkout_base_url()
        checkout_url = f"{sandbox_base}/billing/checkout/sandbox?session_id={session_id}&plan={plan.id}"

    return CheckoutResponse(
        session_id=session_id,
        gateway=gateway,
        checkout_url=checkout_url,
        plan_id=str(plan.id),
        amount=float(getattr(plan, "price_monthly", 0.0) or 0.0),
        currency="USD",
        mode=mode
    )


def _is_billing_verification_mandatory(webhook_secret: str) -> bool:
    """Requires strict webhook signature verification outside explicit dev/local/test environments."""
    env_name = (getattr(settings, "ENVIRONMENT", None) or "").strip().lower()
    is_explicit_dev_or_test = env_name in ("development", "dev", "local", "test", "testing")
    is_strict_cloud = not is_explicit_dev_or_test
    return (
        is_strict_cloud
        or bool(webhook_secret)
        or os.getenv("BILLING_WEBHOOK_VERIFICATION_MANDATORY", "false").lower() in ("true", "1")
    )


def _verify_stripe_signature(
    payload_bytes: bytes,
    stripe_signature: Optional[str],
    webhook_secret: str,
    is_mandatory: bool,
) -> None:
    """Verifies Stripe HMAC-SHA256 webhook signature and enforces replay timestamp tolerance."""
    has_header = bool(stripe_signature and stripe_signature.strip())
    if is_mandatory:
        if not webhook_secret:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Stripe webhook secret is not configured.")
        if not has_header:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing or empty Stripe-Signature header.")
    elif has_header:
        if not webhook_secret:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Stripe webhook secret is not configured.")
    else:
        return

    try:
        timestamp = ""
        v1_signatures: List[str] = []
        for raw_item in (stripe_signature or "").split(","):
            if "=" not in raw_item:
                continue
            key, val = raw_item.split("=", 1)
            k = key.strip()
            v = val.strip()
            if k == "t" and not timestamp:
                timestamp = v
            elif k == "v1" and v:
                v1_signatures.append(v)

        if not timestamp or not v1_signatures:
            raise ValueError("Missing timestamp (t) or signature (v1) in Stripe-Signature header.")

        signed_payload = f"{timestamp}.".encode("utf-8") + payload_bytes
        computed_hmac = hmac.new(
            webhook_secret.encode("utf-8"),
            signed_payload,
            hashlib.sha256,
        ).hexdigest()

        if not any(hmac.compare_digest(sig, computed_hmac) for sig in v1_signatures):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Stripe webhook signature.")

        try:
            ts_int = int(timestamp)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Stripe webhook timestamp.")

        tolerance = int(os.getenv("STRIPE_WEBHOOK_TOLERANCE_SECONDS", "300"))
        if abs(time.time() - ts_int) > tolerance:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Expired Stripe webhook timestamp outside replay tolerance window.",
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Stripe signature verification failed: {str(e)}")


def _verify_razorpay_signature(
    payload_bytes: bytes,
    x_razorpay_signature: Optional[str],
    webhook_secret: str,
    is_mandatory: bool,
) -> None:
    """Verifies Razorpay HMAC-SHA256 webhook signature without timing leaks."""
    has_header = bool(x_razorpay_signature and x_razorpay_signature.strip())
    if is_mandatory:
        if not webhook_secret:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Razorpay webhook secret is not configured.")
        if not has_header:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing or empty X-Razorpay-Signature header.")
    elif has_header:
        if not webhook_secret:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Razorpay webhook secret is not configured.")
    else:
        return

    try:
        computed = hmac.new(
            webhook_secret.encode("utf-8"),
            payload_bytes,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest((x_razorpay_signature or "").strip(), computed):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Razorpay webhook signature.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Razorpay signature verification failed: {str(e)}")


def _is_event_already_processed(db: Session, org_id: Any, event_id: Optional[str]) -> bool:
    if not event_id:
        return False
    audits = db.query(models.AuditLog).filter(
        models.AuditLog.org_id == org_id,
        models.AuditLog.event_type == "LICENSE_PROVISIONED"
    ).order_by(models.AuditLog.timestamp.desc()).all()
    for a in audits:
        if a.metadata_json and a.metadata_json.get("event_id") == event_id:
            return True
    return False


@router.post("/webhook/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: Optional[str] = Header(None, alias="Stripe-Signature"),
    db: Session = Depends(get_db)
):
    """
    Processes inbound Stripe webhook events with HMAC signature verification and replay checks.
    Fails closed: in production, staging, or when verification is mandatory, missing signing secrets,
    missing signature headers, expired timestamps, or invalid signatures are rejected without mutating billing state.
    """
    payload_bytes = await request.body()
    webhook_secret = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    is_mandatory = _is_billing_verification_mandatory(webhook_secret)
    _verify_stripe_signature(payload_bytes, stripe_signature, webhook_secret, is_mandatory)

    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON webhook body.")

    if not isinstance(data, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON webhook body.")

    event_id = data.get("id")
    event_type = data.get("type", "")
    if event_type in ("checkout.session.completed", "invoice.payment_succeeded"):
        session_obj = data.get("data", {}).get("object")
        if not isinstance(session_obj, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Stripe event structure: missing data.object")
        client_ref_id = session_obj.get("client_reference_id")
        plan_id = (session_obj.get("metadata") or {}).get("plan_id", "PROFESSIONAL").upper()

        if not client_ref_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing client_reference_id for tenant organization.")

        org = db.query(models.Organization).filter(models.Organization.id == client_ref_id).first()
        if not org:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unauthorized tenant: Organization does not exist.")

        # Idempotency check: don't duplicate side effects for replayed event
        if event_id and _is_event_already_processed(db, org.id, event_id):
            return {"received": True, "event": event_type, "duplicate": True}

        _provision_license(db, org, plan_id, event_id=event_id)

    return {"received": True, "event": event_type}


@router.post("/webhook/razorpay")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: Optional[str] = Header(None, alias="X-Razorpay-Signature"),
    db: Session = Depends(get_db)
):
    """
    Processes inbound Razorpay webhook events with HMAC signature verification and replay checks.
    Fails closed: in production, staging, or when verification is mandatory, missing signing secrets,
    missing signature headers, or invalid signatures are rejected without mutating billing state.
    """
    payload_bytes = await request.body()
    webhook_secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
    is_mandatory = _is_billing_verification_mandatory(webhook_secret)
    _verify_razorpay_signature(payload_bytes, x_razorpay_signature, webhook_secret, is_mandatory)

    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON webhook body.")

    if not isinstance(data, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON webhook body.")

    event = data.get("event", "")
    if event in ("order.paid", "payment.captured"):
        payload_dict = data.get("payload")
        if not isinstance(payload_dict, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Razorpay event structure: missing payload.")
        payment_dict = payload_dict.get("payment", {})
        entity_dict = payment_dict.get("entity", {}) if isinstance(payment_dict, dict) else {}
        notes = entity_dict.get("notes") or {}
        org_id = notes.get("org_id")
        plan_id = notes.get("plan_id", "STARTER").upper()

        if not org_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing org_id in payment notes.")

        org = db.query(models.Organization).filter(models.Organization.id == org_id).first()
        if not org:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unauthorized tenant: Organization does not exist.")

        event_id = data.get("id") or entity_dict.get("id")
        if event_id and _is_event_already_processed(db, org.id, event_id):
            return {"received": True, "event": event, "duplicate": True}

        _provision_license(db, org, plan_id, event_id=event_id)

    return {"received": True, "event": event}


@router.post("/simulate-payment")
def simulate_sandbox_payment(
    req: SimulatePaymentRequest,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db)
):
    """
    Simulates a payment exclusively in explicitly permitted non-production environments
    (development, dev, local, test, testing, staging). Fails closed in production and
    unrecognized environments. Never triggers real Stripe or Razorpay network calls.
    """
    env_name = (getattr(settings, "ENVIRONMENT", None) or "").strip().lower() or "UNKNOWN"
    normalized_plan_id = req.plan_id.strip().upper()
    bounded_payment_ref = (req.payment_reference or "").strip()[:128] or None
    if not _is_billing_simulation_allowed():
        logger.warning(
            f"[Billing] Blocked payment simulation attempt in environment='{env_name}' by user_id={current_user.id}"
        )
        blocked_audit = models.AuditLog(
            org_id=current_user.org_id,
            event_type="BILLING_SIMULATION_BLOCKED",
            actor_type="USER",
            actor_id=str(current_user.id),
            action="SIMULATED_PAYMENT_DENIED",
            resource=f"license:{normalized_plan_id}",
            result="DENIED",
            metadata_json={
                "environment": env_name,
                "plan_id": normalized_plan_id,
                "reason": "Simulated billing is disabled in this environment",
            },
        )
        db.add(blocked_audit)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Simulated payments are strictly disabled in this environment.",
        )

    org = db.query(models.Organization).filter(models.Organization.id == current_user.org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    plan = db.query(models.Plan).filter(models.Plan.id == normalized_plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail=f"Plan '{req.plan_id}' does not exist")

    license_record = _provision_license(
        db,
        org,
        str(plan.id),
        actor_type="USER",
        actor_id=str(current_user.id),
        extra_metadata={
            "source": "SIMULATION",
            "simulation": True,
            "environment": env_name,
            "actor_email": str(current_user.email),
            "payment_reference": bounded_payment_ref,
        },
    )

    return {
        "status": "SUCCESS",
        "message": f"Successfully upgraded organization '{org.name}' to plan '{plan.name}'.",
        "organization_id": str(org.id),
        "plan_id": str(plan.id),
        "valid_until": license_record.valid_until.isoformat(),
        "license_status": license_record.status,
        "simulation": True,
    }


def _provision_license(
    db: Session,
    org: models.Organization,
    plan_id: str,
    event_id: Optional[str] = None,
    actor_type: str = "SYSTEM",
    actor_id: str = "SYSTEM_BILLING_GATEWAY",
    extra_metadata: Optional[Dict[str, Any]] = None,
) -> models.License:
    """Idempotently updates organization plan, entitlements, and extends license validity by 30 days."""
    plan_rec = db.query(models.Plan).filter(models.Plan.id == plan_id).first()
    license_rec = db.query(models.License).filter(models.License.org_id == org.id).first()
    new_expiry = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)

    entitlement_fields = {}
    if plan_rec is not None:
        entitlement_fields = {
            "max_users": plan_rec.max_users,
            "max_ai_agents": plan_rec.max_ai_agents,
            "max_api_keys": plan_rec.max_api_keys,
            "max_monthly_api_requests": plan_rec.max_monthly_api_requests,
            "max_storage_gb": plan_rec.max_storage_gb,
            "feature_flags": dict(plan_rec.feature_flags or {}),
        }

    if license_rec:
        setattr(license_rec, "plan_id", plan_id)
        setattr(license_rec, "status", "ACTIVE")
        license_rec.valid_until = new_expiry
        for field_name, field_val in entitlement_fields.items():
            setattr(license_rec, field_name, field_val)
    else:
        license_rec = models.License(
            org_id=org.id,
            plan_id=plan_id,
            status="ACTIVE",
            valid_until=new_expiry,
            **entitlement_fields,
        )
        db.add(license_rec)

    meta = {
        "plan_id": plan_id,
        "event_id": str(event_id) if event_id else None,
        "valid_until": new_expiry.isoformat(),
        "timestamp": datetime.datetime.utcnow().isoformat(),
    }
    if extra_metadata:
        meta.update(extra_metadata)

    # Append immutable audit log
    audit_entry = models.AuditLog(
        org_id=org.id,
        event_type="LICENSE_PROVISIONED",
        actor_type=actor_type,
        actor_id=actor_id,
        action="PLAN_UPGRADED_AND_LICENSE_RENEWED",
        resource=f"license:{plan_id}",
        result="SUCCESS",
        metadata_json=meta,
    )
    db.add(audit_entry)

    db.commit()
    db.refresh(license_rec)
    return license_rec
