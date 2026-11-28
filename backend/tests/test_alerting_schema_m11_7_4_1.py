"""Milestone 11.7.4.1 tests: alert_channels & incident_notifications schema, RLS, RBAC & AAD."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.encryption import (
    CredentialEncryptionError,
    build_alert_channel_aad,
    decrypt_secret,
    encrypt_secret,
)
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformWorkerContext,
    VerifiedTenantContext,
    platform_worker_transaction,
    tenant_scoped_transaction,
)
from app.modules.monitoring.models import AlertChannel, IncidentNotification, OperationalIncident
from app.modules.tenants.models import Tenant


@pytest.fixture(scope="module")
def m11_7_4_1_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=6, max_overflow=6)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable for M11.7.4.1 tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def m11_7_4_1_session_factory(m11_7_4_1_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(m11_7_4_1_engine)


def _create_tenant(session_factory: sessionmaker[Session], prefix: str) -> UUID:
    suffix = uuid4().hex[:8]
    with session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        t = Tenant(name=f"{prefix}-{suffix}", slug=f"{prefix}-{suffix}", status="ACTIVE")
        session.add(t)
        session.flush()
        return t.id


def test_m11_7_4_1_channel_bound_aad_encryption_and_tamper_rejection() -> None:
    """Verify AES-256-GCM AAD binds channel_id, scope, tenant/platform, purpose, and version."""
    settings = get_settings()
    ch_id = uuid4()
    tid = uuid4()
    other_tid = uuid4()

    aad_tenant = build_alert_channel_aad(
        channel_id=ch_id,
        scope="TENANT",
        tenant_id=tid,
        secret_purpose="WEBHOOK_HMAC_SECRET",
        key_version=1,
    )
    enc = encrypt_secret(
        "whsec_super_secret_value_0123456789",
        encoded_key=settings.credential_encryption_key,
        key_version=1,
        aad=aad_tenant,
    )
    assert (
        decrypt_secret(
            ciphertext=enc.ciphertext,
            nonce=enc.nonce,
            encoded_key=settings.credential_encryption_key,
            aad=aad_tenant,
        )
        == "whsec_super_secret_value_0123456789"
    )

    # Every AAD dimension must fail decryption if tampered.
    tampered_aads = [
        build_alert_channel_aad(
            channel_id=uuid4(),
            scope="TENANT",
            tenant_id=tid,
            secret_purpose="WEBHOOK_HMAC_SECRET",
            key_version=1,
        ),
        build_alert_channel_aad(
            channel_id=ch_id,
            scope="TENANT",
            tenant_id=other_tid,
            secret_purpose="WEBHOOK_HMAC_SECRET",
            key_version=1,
        ),
        build_alert_channel_aad(
            channel_id=ch_id,
            scope="PLATFORM",
            tenant_id=None,
            secret_purpose="WEBHOOK_HMAC_SECRET",
            key_version=1,
        ),
        build_alert_channel_aad(
            channel_id=ch_id,
            scope="TENANT",
            tenant_id=tid,
            secret_purpose="SMTP_PASSWORD",
            key_version=1,
        ),
        build_alert_channel_aad(
            channel_id=ch_id,
            scope="TENANT",
            tenant_id=tid,
            secret_purpose="WEBHOOK_HMAC_SECRET",
            key_version=2,
        ),
    ]
    for bad_aad in tampered_aads:
        with pytest.raises(CredentialEncryptionError):
            decrypt_secret(
                ciphertext=enc.ciphertext,
                nonce=enc.nonce,
                encoded_key=settings.credential_encryption_key,
                aad=bad_aad,
            )

    # Invalid scope/tenant combinations rejected at AAD construction.
    with pytest.raises(CredentialEncryptionError):
        build_alert_channel_aad(
            channel_id=ch_id,
            scope="PLATFORM",
            tenant_id=tid,
            secret_purpose="WEBHOOK_HMAC_SECRET",
            key_version=1,
        )
    with pytest.raises(CredentialEncryptionError):
        build_alert_channel_aad(
            channel_id=ch_id,
            scope="TENANT",
            tenant_id=None,
            secret_purpose="WEBHOOK_HMAC_SECRET",
            key_version=1,
        )


def test_m11_7_4_1_rbac_force_rls_dual_scope_and_composite_fk_integrity(
    m11_7_4_1_session_factory: sessionmaker[Session],
) -> None:
    """Verify ops.alerts.manage RBAC (isp_owner only), FORCE RLS, composite FKs & idempotency."""
    tid_a = _create_tenant(m11_7_4_1_session_factory, "m11741-a")
    tid_b = _create_tenant(m11_7_4_1_session_factory, "m11741-b")
    ctx_a = VerifiedTenantContext(tenant_id=tid_a, user_id=UUID(int=0), membership_id=UUID(int=0))
    ctx_b = VerifiedTenantContext(tenant_id=tid_b, user_id=UUID(int=0), membership_id=UUID(int=0))
    wctx = VerifiedPlatformWorkerContext(
        worker_name="m11741-worker", task_name="deliver_platform_notifications"
    )

    # 1. Verify FORCE RLS enabled on both tables and ops.alerts.manage granted ONLY to isp_owner.
    with m11_7_4_1_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        rls_rows = [
            (str(r[0]), bool(r[1]), bool(r[2]))
            for r in session.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity "
                    "FROM pg_class "
                    "WHERE relname IN ('alert_channels', 'incident_notifications') "
                    "ORDER BY relname"
                )
            ).fetchall()
        ]
        assert rls_rows == [
            ("alert_channels", True, True),
            ("incident_notifications", True, True),
        ]

        role_codes = [
            row[0]
            for row in session.execute(
                text(
                    "SELECT r.code "
                    "FROM public.role_permissions rp "
                    "JOIN public.roles r ON r.id = rp.role_id "
                    "JOIN public.permissions p ON p.id = rp.permission_id "
                    "WHERE p.code = 'ops.alerts.manage' "
                    "ORDER BY r.code"
                )
            ).fetchall()
        ]
        assert role_codes == ["isp_owner"]

    # 2. Seed TENANT A incident + 2 channels and PLATFORM incident + 1 channel.
    with tenant_scoped_transaction(m11_7_4_1_session_factory, ctx_a) as session:
        inc_a = OperationalIncident(
            scope="TENANT",
            tenant_id=tid_a,
            dedup_key=f"alert-test-a-{uuid4().hex[:8]}",
            source_subsystem="QUEUE",
            category="outbox_processing_delayed",
            resource_type="outbox_event",
            resource_id=str(uuid4()),
            severity="MEDIUM",
            status="OPEN",
            title="Delayed outbox",
            summary="Delayed outbox event.",
        )
        ch_a1 = AlertChannel(
            scope="TENANT",
            tenant_id=tid_a,
            name="NOC Inbox",
            channel_type="IN_APP",
            min_severity="LOW",
        )
        ch_a2 = AlertChannel(
            scope="TENANT",
            tenant_id=tid_a,
            name="Ops Webhook",
            channel_type="WEBHOOK",
            min_severity="MEDIUM",
            config_json={"url": "https://hooks.example.test/alerts"},
        )
        session.add_all([inc_a, ch_a1, ch_a2])
        session.flush()
        inc_a_id, ch_a1_id, ch_a2_id = inc_a.id, ch_a1.id, ch_a2.id

        # Same idempotency_key succeeds across TWO different channels (per-channel uniqueness).
        idem_key = f"incident:{inc_a_id}:event:{uuid4()}"
        n1 = IncidentNotification(
            scope="TENANT",
            tenant_id=tid_a,
            incident_id=inc_a_id,
            channel_id=ch_a1_id,
            event_type="DETECTED",
            idempotency_key=idem_key,
            status="PENDING",
            payload_json={"title": "Delayed outbox"},
        )
        n2 = IncidentNotification(
            scope="TENANT",
            tenant_id=tid_a,
            incident_id=inc_a_id,
            channel_id=ch_a2_id,
            event_type="DETECTED",
            idempotency_key=idem_key,
            status="PENDING",
            payload_json={"title": "Delayed outbox"},
        )
        session.add_all([n1, n2])
        session.flush()
        n1_id = n1.id

        # Duplicate (scope, owner_scope_key, channel_id, idempotency_key) MUST fail with 23505.
        with pytest.raises(IntegrityError), session.begin_nested():
            session.add(
                IncidentNotification(
                    scope="TENANT",
                    tenant_id=tid_a,
                    incident_id=inc_a_id,
                    channel_id=ch_a1_id,
                    event_type="DETECTED",
                    idempotency_key=idem_key,
                    status="PENDING",
                    payload_json={},
                )
            )
            session.flush()

        # No DELETE policy on incident_notifications: DELETE affects 0 rows under tenant RLS.
        session.execute(
            text("DELETE FROM public.incident_notifications WHERE id = :nid"),
            {"nid": n1_id},
        )
        assert (
            session.scalar(
                select(IncidentNotification.id).where(IncidentNotification.id == n1_id)
            )
            == n1_id
        )

    with platform_worker_transaction(m11_7_4_1_session_factory, wctx) as session:
        # Platform worker MUST see zero TENANT channels or notifications!
        assert (
            session.scalars(
                select(AlertChannel).where(AlertChannel.id.in_([ch_a1_id, ch_a2_id]))
            ).all()
            == []
        )
        assert (
            session.scalars(
                select(IncidentNotification).where(IncidentNotification.id == n1_id)
            ).all()
            == []
        )

        inc_p = OperationalIncident(
            scope="PLATFORM",
            tenant_id=None,
            dedup_key=f"alert-test-p-{uuid4().hex[:8]}",
            source_subsystem="HEALTH",
            category="dependency_health",
            resource_type="dependency",
            resource_id="redis",
            severity="CRITICAL",
            status="OPEN",
            title="Redis down",
            summary="Redis unavailable.",
        )
        ch_p = AlertChannel(
            scope="PLATFORM",
            tenant_id=None,
            name=f"Platform Inbox {uuid4().hex[:6]}",
            channel_type="IN_APP",
            min_severity="HIGH",
        )
        session.add_all([inc_p, ch_p])
        session.flush()
        inc_p_id, ch_p_id = inc_p.id, ch_p.id

        np = IncidentNotification(
            scope="PLATFORM",
            tenant_id=None,
            incident_id=inc_p_id,
            channel_id=ch_p_id,
            event_type="DETECTED",
            idempotency_key=f"incident:{inc_p_id}:event:{uuid4()}",
            status="PENDING",
            payload_json={"title": "Redis down"},
        )
        session.add(np)
        session.flush()

    # 3. Cross-tenant isolation: Tenant B sees zero Tenant A or PLATFORM rows.
    with tenant_scoped_transaction(m11_7_4_1_session_factory, ctx_b) as session:
        assert session.scalars(select(AlertChannel)).all() == []
        assert session.scalars(select(IncidentNotification)).all() == []

    # 4. Composite FK prevents linking a TENANT notification to a PLATFORM incident or channel.
    with m11_7_4_1_session_factory() as session, session.begin():
        session.execute(text("SELECT set_config('app.platform_admin_mode', 'true', true)"))
        with pytest.raises(IntegrityError), session.begin_nested():
            session.add(
                IncidentNotification(
                    scope="TENANT",
                    tenant_id=tid_a,
                    incident_id=inc_p_id,  # PLATFORM incident!
                    channel_id=ch_a1_id,
                    event_type="DETECTED",
                    idempotency_key=f"bad-fk-{uuid4()}",
                    status="PENDING",
                    payload_json={},
                )
            )
            session.flush()
        with pytest.raises(IntegrityError), session.begin_nested():
            session.add(
                IncidentNotification(
                    scope="TENANT",
                    tenant_id=tid_a,
                    incident_id=inc_a_id,
                    channel_id=ch_p_id,  # PLATFORM channel!
                    event_type="DETECTED",
                    idempotency_key=f"bad-fk2-{uuid4()}",
                    status="PENDING",
                    payload_json={},
                )
            )
            session.flush()
