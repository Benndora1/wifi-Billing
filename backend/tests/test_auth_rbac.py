from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth import get_login_throttler
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    platform_admin_transaction,
)
from app.main import create_app
from app.modules.audit.models import AuditLog
from app.modules.identity.dependencies import get_db_session_factory
from app.modules.identity.models import (
    Permission,
    Role,
    RolePermission,
    TenantMembership,
    User,
    UserRole,
)
from app.modules.identity.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    REFRESH_COOKIE_NAME,
    hash_password,
    verify_password,
)
from app.modules.identity.throttling import LoginThrottler
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def auth_db_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for Milestone 3 auth tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def auth_session_factory(auth_db_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(auth_db_engine)


@pytest.fixture()
def auth_settings() -> Settings:
    base = get_settings()
    return Settings(
        app_name="WiFiFlow Auth Test API",
        app_env="test",
        database_url=base.database_url,
        redis_url="redis://127.0.0.1:1/0",  # Force deterministic in-memory throttler in tests
        app_secret_key="test-secret-key-at-least-32-bytes-long-012345",
        cookie_secure=False,
        login_max_attempts_per_window=3,
        login_window_seconds=300,
        account_lockout_minutes=15,
        auth_expose_dev_tokens=True,
    )


@pytest.fixture()
def client(
    auth_settings: Settings,
    auth_session_factory: sessionmaker[Session],
) -> TestClient:
    app = create_app(auth_settings)
    throttler = LoginThrottler(auth_settings)
    app.dependency_overrides[get_db_session_factory] = lambda: auth_session_factory
    app.dependency_overrides[get_login_throttler] = lambda: throttler
    return TestClient(app)


@pytest.fixture()
def rbac_fixture(
    auth_session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    """Seed tenants, roles, permissions, a multi-tenant user, and a platform admin."""
    suffix = uuid4().hex[:8]
    password = "StrongPassword123!"
    created_emails: list[str] = []

    with auth_session_factory() as session, session.begin():
        admin_user = User(
            email=f"m3-admin-{suffix}@example.com",
            full_name="M3 Platform Admin",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=True,
        )
        staff_user = User(
            email=f"m3-staff-{suffix}@example.com",
            full_name="M3 Multi-Tenant Staff",
            password_hash=hash_password(password),
            is_active=True,
            is_platform_admin=False,
        )
        session.add_all([admin_user, staff_user])
        session.flush()
        admin_id = admin_user.id
        staff_id = staff_user.id
        created_emails.extend([admin_user.email, staff_user.email])

    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason=f"m3_test_seed_{suffix}",
    )
    with platform_admin_transaction(auth_session_factory, admin_ctx, record_audit=False) as session:
        tenant_a = Tenant(name=f"Alpha ISP {suffix}", slug=f"m3-alpha-{suffix}")
        tenant_b = Tenant(name=f"Beta ISP {suffix}", slug=f"m3-beta-{suffix}")
        tenant_c = Tenant(name=f"Gamma ISP {suffix}", slug=f"m3-gamma-{suffix}")
        session.add_all([tenant_a, tenant_b, tenant_c])
        session.flush()

        perm_invite = session.scalar(select(Permission).where(Permission.code == "members.invite"))
        if perm_invite is None:
            perm_invite = Permission(code="members.invite", description="Invite tenant staff")
            session.add(perm_invite)
        perm_read = session.scalar(select(Permission).where(Permission.code == "members.read"))
        if perm_read is None:
            perm_read = Permission(code="members.read", description="Read tenant staff")
            session.add(perm_read)
        session.flush()

        role_owner = Role(
            tenant_id=None,
            code=f"m3_owner_{suffix}",
            name="M3 Owner",
            is_system=True,
        )
        role_viewer = Role(
            tenant_id=None,
            code=f"m3_viewer_{suffix}",
            name="M3 Viewer",
            is_system=True,
        )
        session.add_all([role_owner, role_viewer])
        session.flush()

        session.add_all(
            [
                RolePermission(role_id=role_owner.id, permission_id=perm_invite.id),
                RolePermission(role_id=role_owner.id, permission_id=perm_read.id),
                RolePermission(role_id=role_viewer.id, permission_id=perm_read.id),
            ]
        )

        # staff_user is Owner in Tenant A, Viewer in Tenant B, and NOT a member of Tenant C.
        mem_a = TenantMembership(tenant_id=tenant_a.id, user_id=staff_id, status="ACTIVE")
        mem_b = TenantMembership(tenant_id=tenant_b.id, user_id=staff_id, status="ACTIVE")
        session.add_all([mem_a, mem_b])
        session.flush()

        session.add_all(
            [
                UserRole(tenant_id=tenant_a.id, membership_id=mem_a.id, role_id=role_owner.id),
                UserRole(tenant_id=tenant_b.id, membership_id=mem_b.id, role_id=role_viewer.id),
            ]
        )

        data: dict[str, object] = {
            "suffix": suffix,
            "password": password,
            "admin_id": admin_id,
            "admin_email": f"m3-admin-{suffix}@example.com",
            "staff_id": staff_id,
            "staff_email": f"m3-staff-{suffix}@example.com",
            "tenant_a": tenant_a.id,
            "tenant_b": tenant_b.id,
            "tenant_c": tenant_c.id,
            "role_owner_code": role_owner.code,
            "role_viewer_code": role_viewer.code,
            "role_owner_id": role_owner.id,
            "role_viewer_id": role_viewer.id,
            "extra_emails": created_emails,
        }

    yield data

    cleanup_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason=f"m3_test_cleanup_{suffix}",
    )
    with platform_admin_transaction(
        auth_session_factory, cleanup_ctx, record_audit=False
    ) as session:
        tids = [data["tenant_a"], data["tenant_b"], data["tenant_c"]]
        all_user_ids = list(
            session.scalars(
                select(User.id).where(User.email.in_(data["extra_emails"]))  # type: ignore[arg-type]
            ).all()
        )
        session.execute(
            text(
                "DELETE FROM audit.audit_logs "
                "WHERE tenant_id = ANY(:tids) OR actor_user_id = ANY(:uids)"
            ),
            {"tids": tids, "uids": all_user_ids},
        )
        session.execute(
            text("DELETE FROM public.tenant_invitations WHERE tenant_id = ANY(:tids)"),
            {"tids": tids},
        )
        session.execute(
            text("DELETE FROM public.user_roles WHERE tenant_id = ANY(:tids)"),
            {"tids": tids},
        )
        session.execute(
            text("DELETE FROM public.tenant_memberships WHERE tenant_id = ANY(:tids)"),
            {"tids": tids},
        )
        session.execute(
            text("DELETE FROM public.roles WHERE id = ANY(:rids)"),
            {"rids": [data["role_owner_id"], data["role_viewer_id"]]},
        )
        session.execute(
            text("DELETE FROM public.tenants WHERE id = ANY(:tids)"),
            {"tids": tids},
        )
        session.execute(
            text("DELETE FROM public.users WHERE id = ANY(:uids)"),
            {"uids": all_user_ids},
        )


def test_argon2id_hashing_and_verification() -> None:
    hashed = hash_password("MySecurePass123!")
    assert hashed.startswith("$argon2id$")
    assert verify_password("MySecurePass123!", hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False


def test_registration_email_verification_and_password_reset(
    client: TestClient,
    rbac_fixture: dict[str, object],
) -> None:
    suffix = str(rbac_fixture["suffix"])
    email = f"new-user-{suffix}@example.com"
    extra_emails = rbac_fixture["extra_emails"]
    assert isinstance(extra_emails, list)
    extra_emails.append(email)

    # 1. Register
    reg_res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "New Operator", "password": "Password123!"},
    )
    assert reg_res.status_code == 201
    reg_body = reg_res.json()
    assert reg_body["email_verified"] is False
    verify_token = reg_body["dev_verification_token"]
    assert verify_token is not None

    # 2. Verify email
    ver_res = client.post("/api/v1/auth/verify-email", json={"token": verify_token})
    assert ver_res.status_code == 200

    # Reusing single-use verify token must fail
    replay_ver = client.post("/api/v1/auth/verify-email", json={"token": verify_token})
    assert replay_ver.status_code == 400

    # 3. Login via Bearer and verify session works
    tok_res = client.post(
        "/api/v1/auth/token",
        json={"email": email, "password": "Password123!"},
    )
    assert tok_res.status_code == 200
    old_access = tok_res.json()["access_token"]
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"}).status_code
        == 200
    )

    # 4. Request & confirm password reset -> must revoke all existing sessions
    req_reset = client.post("/api/v1/auth/password-reset/request", json={"email": email})
    assert req_reset.status_code == 200
    reset_token = req_reset.json()["dev_reset_token"]
    assert reset_token is not None

    conf_reset = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": reset_token, "new_password": "NewPassword456!"},
    )
    assert conf_reset.status_code == 200

    # Old access token is immediately rejected because password reset revoked all sessions!
    revoked_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"})
    assert revoked_me.status_code == 401

    # New password works
    new_login = client.post(
        "/api/v1/auth/token",
        json={"email": email, "password": "NewPassword456!"},
    )
    assert new_login.status_code == 200


def test_cookie_auth_csrf_protection_and_no_tokens_in_body(
    client: TestClient,
    rbac_fixture: dict[str, object],
) -> None:
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": rbac_fixture["staff_email"], "password": rbac_fixture["password"]},
    )
    assert login_res.status_code == 200
    body = login_res.json()
    # Browser login must NOT expose access/refresh tokens in JSON body.
    assert "access_token" not in body
    assert "refresh_token" not in body

    # HttpOnly cookies + CSRF cookie must be set.
    set_cookie_headers = login_res.headers.get_list("set-cookie")
    access_cookie_hdr = next(
        h for h in set_cookie_headers if h.startswith(f"{ACCESS_COOKIE_NAME}=")
    )
    refresh_cookie_hdr = next(
        h for h in set_cookie_headers if h.startswith(f"{REFRESH_COOKIE_NAME}=")
    )
    assert "httponly" in access_cookie_hdr.lower()
    assert "httponly" in refresh_cookie_hdr.lower()

    csrf_token = client.cookies.get(CSRF_COOKIE_NAME)
    assert csrf_token is not None

    # GET /me works with cookies (safe method, no CSRF header needed).
    assert client.get("/api/v1/auth/me").status_code == 200

    # POST /logout WITHOUT CSRF header must be blocked with 403!
    no_csrf_res = client.post("/api/v1/auth/logout")
    assert no_csrf_res.status_code == 403

    # POST /logout WITH valid CSRF header succeeds and revokes session immediately.
    ok_logout = client.post("/api/v1/auth/logout", headers={CSRF_HEADER_NAME: csrf_token})
    assert ok_logout.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_refresh_token_rotation_and_replay_detection_revokes_session_family(
    client: TestClient,
    auth_session_factory: sessionmaker[Session],
    rbac_fixture: dict[str, object],
) -> None:
    # 1. Login via Bearer to obtain R1 and A1
    login_res = client.post(
        "/api/v1/auth/token",
        json={"email": rbac_fixture["staff_email"], "password": rbac_fixture["password"]},
    )
    assert login_res.status_code == 200
    r1 = login_res.json()["refresh_token"]
    session_id = login_res.json()["session_id"]

    # 2. Rotate R1 -> R2, A2
    rot_res = client.post("/api/v1/auth/token/refresh", json={"refresh_token": r1})
    assert rot_res.status_code == 200
    r2 = rot_res.json()["refresh_token"]
    a2 = rot_res.json()["access_token"]
    assert r2 != r1

    # 3. Replay old R1 -> must detect reuse, return 401, and revoke entire session family!
    replay_res = client.post("/api/v1/auth/token/refresh", json={"refresh_token": r1})
    assert replay_res.status_code == 401
    assert replay_res.json()["detail"]["code"] == "REFRESH_TOKEN_REUSE_DETECTED"

    # 4. Both R2 and A2 must now be revoked immediately!
    assert (
        client.post("/api/v1/auth/token/refresh", json={"refresh_token": r2}).status_code == 401
    )
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {a2}"}).status_code == 401
    )

    # 5. Audit log must contain the reuse detection security event!
    admin_id = rbac_fixture["admin_id"]
    assert isinstance(admin_id, UUID)
    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_id,
        reason="verify_replay_audit_log",
    )
    with platform_admin_transaction(
        auth_session_factory, admin_ctx, record_audit=False
    ) as session:
        audit_row = session.scalar(
            select(AuditLog).where(
                AuditLog.action == "auth.refresh_token_reuse_detected",
                AuditLog.resource_id == session_id,
            )
        )
        assert audit_row is not None


def test_login_throttling_blocks_excessive_attempts(
    client: TestClient,
    rbac_fixture: dict[str, object],
) -> None:
    email = str(rbac_fixture["staff_email"])
    # login_max_attempts_per_window = 3 in auth_settings
    for _ in range(3):
        res = client.post(
            "/api/v1/auth/token",
            json={"email": email, "password": "WrongPassword1!"},
        )
        assert res.status_code == 401

    throttled = client.post(
        "/api/v1/auth/token",
        json={"email": email, "password": "WrongPassword1!"},
    )
    assert throttled.status_code == 429


def test_tenant_switching_rbac_invitations_and_platform_admin_guards(
    client: TestClient,
    rbac_fixture: dict[str, object],
) -> None:
    # 1. Login as multi-tenant staff user (Owner in A, Viewer in B, NOT in C)
    tok_res = client.post(
        "/api/v1/auth/token",
        json={"email": rbac_fixture["staff_email"], "password": rbac_fixture["password"]},
    )
    assert tok_res.status_code == 200
    bearer = {"Authorization": f"Bearer {tok_res.json()['access_token']}"}

    # Regular user must be denied platform-admin endpoint
    assert client.get("/api/v1/platform/status", headers=bearer).status_code == 403

    # Attempting to switch to Tenant C (no membership) must return 403
    bad_switch = client.post(
        "/api/v1/auth/switch-tenant",
        headers=bearer,
        json={"tenant_id": str(rbac_fixture["tenant_c"])},
    )
    assert bad_switch.status_code == 403

    # Switch to Tenant B (Viewer only: has members.read, NOT members.invite)
    switch_b = client.post(
        "/api/v1/auth/switch-tenant",
        headers=bearer,
        json={"tenant_id": str(rbac_fixture["tenant_b"])},
    )
    assert switch_b.status_code == 200
    assert switch_b.json()["permissions"] == ["members.read"]

    # Creating an invitation in Tenant B must be blocked with 403 (missing members.invite)
    denied_invite = client.post(
        "/api/v1/auth/invitations",
        headers=bearer,
        json={
            "email": f"invitee-{rbac_fixture['suffix']}@example.com",
            "role_code": rbac_fixture["role_viewer_code"],
        },
    )
    assert denied_invite.status_code == 403

    # Switch to Tenant A (Owner: has members.invite + members.read)
    switch_a = client.post(
        "/api/v1/auth/switch-tenant",
        headers=bearer,
        json={"tenant_id": str(rbac_fixture["tenant_a"])},
    )
    assert switch_a.status_code == 200
    assert "members.invite" in switch_a.json()["permissions"]

    # Create invitation in Tenant A -> succeeds!
    invitee_email = f"invitee-{rbac_fixture['suffix']}@example.com"
    extra_emails = rbac_fixture["extra_emails"]
    assert isinstance(extra_emails, list)
    extra_emails.append(invitee_email)

    ok_invite = client.post(
        "/api/v1/auth/invitations",
        headers=bearer,
        json={"email": invitee_email, "role_code": rbac_fixture["role_viewer_code"]},
    )
    assert ok_invite.status_code == 201
    invite_token = ok_invite.json()["dev_invitation_token"]
    assert invite_token is not None

    # Accept invitation as brand-new user
    accept_res = client.post(
        "/api/v1/auth/invitations/accept",
        json={
            "token": invite_token,
            "full_name": "Invited Staff",
            "password": "InvitedPassword123!",
        },
    )
    assert accept_res.status_code == 200

    # Invitee logs in and automatically gets Tenant A active membership + members.read
    inv_login = client.post(
        "/api/v1/auth/token",
        json={"email": invitee_email, "password": "InvitedPassword123!"},
    )
    assert inv_login.status_code == 200
    inv_bearer = {"Authorization": f"Bearer {inv_login.json()['access_token']}"}
    perms_res = client.get("/api/v1/rbac/me/permissions", headers=inv_bearer)
    assert perms_res.status_code == 200
    assert perms_res.json()["tenant_id"] == str(rbac_fixture["tenant_a"])
    assert perms_res.json()["permissions"] == ["members.read"]

    # Platform admin can access /api/v1/platform/status
    admin_login = client.post(
        "/api/v1/auth/token",
        json={"email": rbac_fixture["admin_email"], "password": rbac_fixture["password"]},
    )
    assert admin_login.status_code == 200
    admin_bearer = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
    assert client.get("/api/v1/platform/status", headers=admin_bearer).status_code == 200
