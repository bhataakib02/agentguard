import sys
import os
import uuid
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from main import app
from database import SessionLocal
import models

client = TestClient(app)


@pytest.fixture
def isolated_iam_registrations():
    """Tracks registrations created within a single test and deletes only test-owned rows."""
    created_emails = []
    created_user_ids = []
    created_org_ids = []

    def register_user(*, org_name: str, full_name: str, email_prefix: str, password: str = "Password123!", role: str | None = None):
        suffix = uuid.uuid4().hex[:8]
        email = f"{email_prefix}_{suffix}@enterprise.ai"
        payload = {
            "org_name": f"{org_name} {suffix}",
            "full_name": full_name,
            "email": email,
            "password": password,
        }
        if role is not None:
            payload["role"] = role
        res = client.post("/api/auth/register", json=payload)
        created_emails.append(email)
        if res.status_code == 200:
            body = res.json()
            if body.get("user_id"):
                created_user_ids.append(body["user_id"])
            if body.get("org_id"):
                created_org_ids.append(body["org_id"])
        return res, email

    yield register_user

    db = SessionLocal()
    try:
        # Resolve any user/org IDs by email in case a registration partially committed
        if created_emails:
            users = db.query(models.User).filter(models.User.email.in_(created_emails)).all()
            for u in users:
                if str(u.id) not in created_user_ids:
                    created_user_ids.append(str(u.id))
                if u.org_id and str(u.org_id) not in created_org_ids:
                    created_org_ids.append(str(u.org_id))

        if created_user_ids:
            db.query(models.Session).filter(models.Session.user_id.in_(created_user_ids)).delete(synchronize_session=False)
            db.query(models.AuditLog).filter(models.AuditLog.actor_id.in_(created_user_ids)).delete(synchronize_session=False)
            db.query(models.User).filter(models.User.id.in_(created_user_ids)).delete(synchronize_session=False)

        if created_org_ids:
            db.query(models.AuditLog).filter(models.AuditLog.org_id.in_(created_org_ids)).delete(synchronize_session=False)
            db.query(models.License).filter(models.License.org_id.in_(created_org_ids)).delete(synchronize_session=False)
            db.query(models.Organization).filter(models.Organization.id.in_(created_org_ids)).delete(synchronize_session=False)

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def test_01_public_registration_forces_user_role(isolated_iam_registrations):
    res, _ = isolated_iam_registrations(
        org_name="Direct Test Org",
        full_name="Bob Test User",
        email_prefix="bob_direct_test",
        role="SUPER_ADMIN",  # Privilege escalation attempt
    )
    assert res.status_code == 200, f"Registration failed: {res.text}"
    data = res.json()
    assert data["role"] == "USER", f"Expected forced role USER, got {data['role']}"


def test_02_super_admin_assignment_protection(isolated_iam_registrations):
    admin_resp, _ = isolated_iam_registrations(
        org_name="Org Security",
        full_name="Admin Tester",
        email_prefix="admin_security",
    )
    assert admin_resp.status_code == 200, f"Admin registration failed: {admin_resp.text}"
    admin_token = admin_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {admin_token}"}

    target_resp, _ = isolated_iam_registrations(
        org_name="Org Security",
        full_name="Target Tester",
        email_prefix="target_security",
    )
    assert target_resp.status_code == 200, f"Target registration failed: {target_resp.text}"
    target_id = target_resp.json()["user_id"]

    # Non-SUPER_ADMIN attempting to assign SUPER_ADMIN -> MUST fail with 403 Forbidden
    res = client.patch(
        f"/api/admin/users/{target_id}/role",
        json={"role": "SUPER_ADMIN"},
        headers=headers,
    )
    assert res.status_code == 403, f"Expected 403 Forbidden, got {res.status_code}: {res.text}"


def test_03_self_role_modification_protection(isolated_iam_registrations):
    user_resp, _ = isolated_iam_registrations(
        org_name="Self Org",
        full_name="Self Tester",
        email_prefix="self_tester",
    )
    assert user_resp.status_code == 200, f"User registration failed: {user_resp.text}"
    user_data = user_resp.json()
    user_id = user_data["user_id"]
    token = user_data["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    res = client.patch(
        f"/api/admin/users/{user_id}/role",
        json={"role": "ADMIN"},
        headers=headers,
    )
    assert res.status_code == 403, f"Expected 403 Forbidden for self modification, got {res.status_code}"


def test_04_organization_isolation(isolated_iam_registrations):
    user_a_resp, _ = isolated_iam_registrations(
        org_name="Org Alpha Direct",
        full_name="User Alpha",
        email_prefix="user_alpha_direct",
    )
    assert user_a_resp.status_code == 200, f"Org A registration failed: {user_a_resp.text}"
    token_a = user_a_resp.json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}

    user_b_resp, _ = isolated_iam_registrations(
        org_name="Org Beta Direct",
        full_name="User Beta",
        email_prefix="user_beta_direct",
    )
    assert user_b_resp.status_code == 200, f"Org B registration failed: {user_b_resp.text}"
    target_b_id = user_b_resp.json()["user_id"]

    res = client.patch(
        f"/api/admin/users/{target_b_id}/role",
        json={"role": "ANALYST"},
        headers=headers_a,
    )
    assert res.status_code == 403, f"Expected 403 Forbidden for cross-org access, got {res.status_code}"
