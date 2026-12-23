"""M19.2-B tests: FreeRADIUS Alpine wiring, custom tenant-safe queries.conf SQL,
radacct -> network_sessions accounting bridge, and NOSUPERUSER NOBYPASSRLS runtime roles.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.celery_app import celery_app, create_celery_app
from app.core.config import Settings, get_settings
from app.db.bootstrap_roles import apply_runtime_roles
from app.db.session import create_db_engine, create_session_factory
from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.modules.customers.models import Customer, NetworkAccount
from app.modules.identity.models import User
from app.modules.network.models import NetworkSession, NetworkSite, Router, UsageAggregate
from app.modules.radius.models import RadAcct, RadCheck, RadiusNas, RadReply
from app.modules.radius.service import sync_radacct_to_network_sessions
from app.modules.tenants.models import Tenant

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# B1 & B2: Static container & Compose configuration verification
# ---------------------------------------------------------------------------


def test_b1_backend_dockerfile_installs_radclient() -> None:
    dockerfile = (REPO_ROOT / "infrastructure" / "docker" / "backend.Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "freeradius-utils" in dockerfile
    assert "rm -rf /var/lib/apt/lists/*" in dockerfile


def test_b2_docker_compose_uses_alpine_raddb_paths_and_runtime_roles() -> None:
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert ":/etc/freeradius/" not in compose
    assert "/etc/raddb/mods-enabled/sql:ro" in compose
    assert "/etc/raddb/sites-enabled/default:ro" in compose
    assert "/etc/raddb/mods-config/sql/main/postgresql/queries.conf:ro" in compose
    assert "ADMIN_DATABASE_URL: postgresql+psycopg://" in compose
    assert "POSTGRES_APP_USER:-wiflow_app" in compose
    assert "POSTGRES_WORKER_USER:-wiflow_worker" in compose
    assert "python -m app.db.bootstrap_roles" in compose


def test_b4_celery_radacct_bridge_task_registered_and_opt_in_only() -> None:
    assert "wiflow.sync_radacct_sessions" in celery_app.tasks

    default_app = create_celery_app(Settings(_env_file=None))
    assert default_app.conf.beat_schedule == {}

    enabled_app = create_celery_app(
        Settings(
            _env_file=None,
            celery_beat_enabled=True,
            celery_schedule_m19_radacct_bridge_enabled=True,
        )
    )
    assert "sync-radacct-sessions" in enabled_app.conf.beat_schedule
    assert enabled_app.conf.beat_schedule["sync-radacct-sessions"]["task"] == (
        "wiflow.sync_radacct_sessions"
    )


# ---------------------------------------------------------------------------
# PostgreSQL-backed fixtures for B3, B4, B5
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def db_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_db_engine(settings.database_url, pool_size=2, max_overflow=0)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment guard
        engine.dispose()
        pytest.skip(f"PostgreSQL not available for M19.2-B integration tests: {exc}")
    yield engine
    engine.dispose()


@pytest.fixture()
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(db_engine)


@pytest.fixture()
def two_tenant_radius_env(
    session_factory: sessionmaker[Session],
) -> Iterator[dict[str, object]]:
    """Seed two isolated tenants with NAS routers, customers, and shared username."""
    suffix = uuid4().hex[:8]
    o1 = 1 + (int(suffix[0:2], 16) % 250)
    o2 = 1 + (int(suffix[2:4], 16) % 250)
    o3 = 1 + (int(suffix[4:6], 16) % 250)
    o4 = 1 + (int(suffix[6:8], 16) % 250)
    nas_ip_a = f"10.192.{o1}.{o2}"
    nas_ip_b = f"10.193.{o3}.{o4}"
    shared_username = f"hotspot_{suffix}"

    with session_factory() as session, session.begin():
        admin_user = User(
            email=f"m192b-admin-{suffix}@example.com",
            full_name="M19.2-B Admin",
            password_hash="placeholder",
            is_active=True,
            is_platform_admin=True,
        )
        session.add(admin_user)
        session.flush()
        admin_user_id = admin_user.id

    admin_ctx = VerifiedPlatformAdminContext(
        actor_user_id=admin_user_id,
        reason=f"m192b_seed_{suffix}",
        request_id=f"req-m192b-{suffix}",
    )

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        tenant_a = Tenant(name=f"M192B Alpha {suffix}", slug=f"m192b-alpha-{suffix}")
        tenant_b = Tenant(name=f"M192B Beta {suffix}", slug=f"m192b-beta-{suffix}")
        session.add_all([tenant_a, tenant_b])
        session.flush()

        site_a = NetworkSite(tenant_id=tenant_a.id, name=f"Site A {suffix}", code=f"SA-{suffix}")
        site_b = NetworkSite(tenant_id=tenant_b.id, name=f"Site B {suffix}", code=f"SB-{suffix}")
        session.add_all([site_a, site_b])
        session.flush()

        router_a = Router(
            tenant_id=tenant_a.id,
            site_id=site_a.id,
            name=f"Router A {suffix}",
            nas_identifier=f"nas-a-{suffix}",
            management_host=nas_ip_a,
            nas_ip_address=nas_ip_a,
            coa_port=3799,
            vendor="MIKROTIK",
            status="ONLINE",
        )
        router_b = Router(
            tenant_id=tenant_b.id,
            site_id=site_b.id,
            name=f"Router B {suffix}",
            nas_identifier=f"nas-b-{suffix}",
            management_host=nas_ip_b,
            nas_ip_address=nas_ip_b,
            coa_port=3799,
            vendor="MIKROTIK",
            status="ONLINE",
        )
        session.add_all([router_a, router_b])
        session.flush()

        nas_a = RadiusNas(
            nasname=nas_ip_a,
            shortname=f"na-{suffix[:6]}",
            secret="secret-alpha-123",
            tenant_id=tenant_a.id,
            router_id=router_a.id,
        )
        nas_b = RadiusNas(
            nasname=nas_ip_b,
            shortname=f"nb-{suffix[:6]}",
            secret="secret-beta-456",
            tenant_id=tenant_b.id,
            router_id=router_b.id,
        )
        session.add_all([nas_a, nas_b])

        cust_a = Customer(
            tenant_id=tenant_a.id,
            customer_code=f"CA-{suffix}",
            full_name="Alpha Sub",
            primary_phone_e164=f"+254700{suffix[:6]}",
        )
        cust_b = Customer(
            tenant_id=tenant_b.id,
            customer_code=f"CB-{suffix}",
            full_name="Beta Sub",
            primary_phone_e164=f"+254711{suffix[:6]}",
        )
        session.add_all([cust_a, cust_b])
        session.flush()

        acct_a = NetworkAccount(
            tenant_id=tenant_a.id,
            customer_id=cust_a.id,
            username=shared_username,
            account_type="HOTSPOT",
            status="ACTIVE",
        )
        acct_b = NetworkAccount(
            tenant_id=tenant_b.id,
            customer_id=cust_b.id,
            username=f"beta_{suffix}",
            account_type="HOTSPOT",
            status="ACTIVE",
        )
        session.add_all([acct_a, acct_b])
        session.flush()

        session.add_all(
            [
                RadCheck(
                    username=shared_username,
                    attribute="Cleartext-Password",
                    op=":=",
                    value="alpha-only-pass",
                    tenant_id=tenant_a.id,
                    network_account_id=acct_a.id,
                ),
                RadCheck(
                    username=shared_username,
                    attribute="Cleartext-Password",
                    op=":=",
                    value="beta-only-pass",
                    tenant_id=tenant_b.id,
                    network_account_id=None,
                ),
                RadReply(
                    username=shared_username,
                    attribute="Mikrotik-Rate-Limit",
                    op="=",
                    value="5000k/10000k",
                    tenant_id=tenant_a.id,
                    network_account_id=acct_a.id,
                ),
                RadReply(
                    username=shared_username,
                    attribute="Mikrotik-Rate-Limit",
                    op="=",
                    value="1000k/2000k",
                    tenant_id=tenant_b.id,
                    network_account_id=None,
                ),
            ]
        )
        session.flush()

        data: dict[str, object] = {
            "suffix": suffix,
            "tenant_a_id": tenant_a.id,
            "tenant_b_id": tenant_b.id,
            "router_a_id": router_a.id,
            "router_b_id": router_b.id,
            "acct_a_id": acct_a.id,
            "acct_b_id": acct_b.id,
            "nas_ip_a": nas_ip_a,
            "nas_ip_b": nas_ip_b,
            "shared_username": shared_username,
            "admin_ctx": admin_ctx,
        }

    yield data


# ---------------------------------------------------------------------------
# B3: Custom FreeRADIUS queries.conf schema compatibility & tenant isolation
# ---------------------------------------------------------------------------


def test_b3_custom_queries_conf_sql_compatibility_and_tenant_isolation(
    session_factory: sessionmaker[Session],
    two_tenant_radius_env: dict[str, object],
) -> None:
    queries_conf = (
        REPO_ROOT
        / "infrastructure"
        / "freeradius"
        / "mods-config"
        / "sql"
        / "main"
        / "postgresql"
        / "queries.conf"
    ).read_text(encoding="utf-8")

    # Verify queries.conf never references stock columns absent from WiFlow's schema
    assert "radpostauth" not in queries_conf or " pass," not in queries_conf
    assert "connectinfo_start" not in queries_conf
    assert "acctinterval" not in queries_conf
    assert "INNER JOIN ${client_table} n ON n.tenant_id = rc.tenant_id" in queries_conf
    assert "INNER JOIN ${client_table} n ON n.tenant_id = rr.tenant_id" in queries_conf
    assert "IS NOT DISTINCT FROM EXCLUDED.tenant_id" in queries_conf

    nas_ip_a = str(two_tenant_radius_env["nas_ip_a"])
    nas_ip_b = str(two_tenant_radius_env["nas_ip_b"])
    shared_username = str(two_tenant_radius_env["shared_username"])
    tenant_a_id = two_tenant_radius_env["tenant_a_id"]
    tenant_b_id = two_tenant_radius_env["tenant_b_id"]
    admin_ctx = two_tenant_radius_env["admin_ctx"]
    assert isinstance(admin_ctx, VerifiedPlatformAdminContext)

    # Execute under a cross-tenant-visible session (mirroring `wiflow_radius` visibility on
    # `radius.*`) to prove the SQL JOIN itself enforces strict per-NAS tenant isolation.
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        # 1. Execute exact authorize_check_query SQL for Tenant A's NAS
        check_rows_a = session.execute(
            text(
                """
                SELECT rc.id, rc.username, rc.attribute, rc.value, rc.op
                FROM radius.radcheck rc
                INNER JOIN radius.nas n ON n.tenant_id = rc.tenant_id
                WHERE rc.username = :username
                  AND n.nasname = :nas_ip
                ORDER BY rc.id
                """
            ),
            {"username": shared_username, "nas_ip": nas_ip_a},
        ).fetchall()
        assert len(check_rows_a) == 1
        assert check_rows_a[0].value == "alpha-only-pass"

        # 2. Execute exact authorize_reply_query SQL for Tenant B's NAS
        reply_rows_b = session.execute(
            text(
                """
                SELECT rr.id, rr.username, rr.attribute, rr.value, rr.op
                FROM radius.radreply rr
                INNER JOIN radius.nas n ON n.tenant_id = rr.tenant_id
                WHERE rr.username = :username
                  AND n.nasname = :nas_ip
                ORDER BY rr.id
                """
            ),
            {"username": shared_username, "nas_ip": nas_ip_b},
        ).fetchall()
        assert len(reply_rows_b) == 1
        assert reply_rows_b[0].value == "1000k/2000k"

        # 3. Execute exact post-auth INSERT matching queries.conf (no `pass` column)
        session.execute(
            text(
                """
                INSERT INTO radius.radpostauth
                    (username, reply, authdate, nas_identifier, tenant_id)
                VALUES (
                    :username,
                    'Access-Accept',
                    NOW(),
                    :nas_id,
                    (SELECT tenant_id FROM radius.nas WHERE nasname = :nas_ip LIMIT 1)
                )
                """
            ),
            {"username": shared_username, "nas_id": nas_ip_a, "nas_ip": nas_ip_a},
        )
        postauth_tid = session.execute(
            text(
                "SELECT tenant_id FROM radius.radpostauth "
                "WHERE username = :username AND nas_identifier = :nas_ip "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"username": shared_username, "nas_ip": nas_ip_a},
        ).scalar_one()
        assert postauth_tid == tenant_a_id
        assert postauth_tid != tenant_b_id


# ---------------------------------------------------------------------------
# B4: radacct -> network_sessions accounting bridge tests
# ---------------------------------------------------------------------------


def test_b4_radacct_bridge_lifecycle_idempotency_and_out_of_order(
    session_factory: sessionmaker[Session],
    two_tenant_radius_env: dict[str, object],
) -> None:
    suffix = str(two_tenant_radius_env["suffix"])
    tenant_a_id = two_tenant_radius_env["tenant_a_id"]
    acct_a_id = two_tenant_radius_env["acct_a_id"]
    nas_ip_a = str(two_tenant_radius_env["nas_ip_a"])
    shared_username = str(two_tenant_radius_env["shared_username"])
    admin_ctx = two_tenant_radius_env["admin_ctx"]
    assert isinstance(tenant_a_id, UUID)
    assert isinstance(acct_a_id, UUID)
    assert isinstance(admin_ctx, VerifiedPlatformAdminContext)

    t0 = datetime.now(UTC).replace(microsecond=0)
    unique_id = f"uniq-bridge-{suffix}"
    sess_id = f"sess-{suffix}"

    # 1. Simulate FreeRADIUS writing an Acct-Start into radius.radacct (tenant_id=None)
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        session.add(
            RadAcct(
                acctsessionid=sess_id,
                acctuniqueid=unique_id,
                username=shared_username,
                nasipaddress=nas_ip_a,
                acctstarttime=t0,
                acctupdatetime=t0,
                acctstoptime=None,
                acctsessiontime=0,
                acctinputoctets=0,
                acctoutputoctets=0,
                callingstationid="AA:BB:CC:DD:EE:01",
                framedipaddress="10.50.0.10",
                tenant_id=None,  # Must be resolved strictly from trusted radius.nas!
            )
        )

    res1 = sync_radacct_to_network_sessions(session_factory)
    assert res1["created"] >= 1

    # Duplicate run with no changes must be a complete no-op
    res_dup = sync_radacct_to_network_sessions(session_factory)
    assert res_dup["created"] == 0
    assert res_dup["updated"] == 0

    # 2. Simulate Interim-Update in radius.radacct
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        ra = session.scalar(select(RadAcct).where(RadAcct.acctuniqueid == unique_id))
        assert ra is not None
        assert ra.tenant_id == tenant_a_id  # Backfilled from radius.nas
        ra.acctupdatetime = t0 + timedelta(minutes=5)
        ra.acctsessiontime = 300
        ra.acctinputoctets = 1_000_000
        ra.acctoutputoctets = 5_000_000

    res2 = sync_radacct_to_network_sessions(session_factory)
    assert res2["updated"] >= 1
    assert res2["closed"] == 0

    # 3. Simulate Stop in radius.radacct
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        ra = session.scalar(select(RadAcct).where(RadAcct.acctuniqueid == unique_id))
        assert ra is not None
        ra.acctstoptime = t0 + timedelta(minutes=10)
        ra.acctupdatetime = t0 + timedelta(minutes=10)
        ra.acctsessiontime = 600
        ra.acctinputoctets = 2_500_000
        ra.acctoutputoctets = 12_000_000
        ra.acctterminatecause = "User-Request"

    res3 = sync_radacct_to_network_sessions(session_factory)
    assert res3["updated"] >= 1
    assert res3["closed"] >= 1

    # 4. Simulate out-of-order delayed Interim-Update with LOWER counters after Stop
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        ra = session.scalar(select(RadAcct).where(RadAcct.acctuniqueid == unique_id))
        assert ra is not None
        ra.acctupdatetime = t0 + timedelta(minutes=11)
        ra.acctsessiontime = 450  # Stale lower value
        ra.acctinputoctets = 1_500_000
        ra.acctoutputoctets = 6_000_000

    sync_radacct_to_network_sessions(session_factory)

    # Verify final NetworkSession and UsageAggregate have exact non-double-counted totals
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        ns = session.scalar(
            select(NetworkSession).where(
                NetworkSession.tenant_id == tenant_a_id,
                NetworkSession.acct_unique_id == unique_id,
            )
        )
        assert ns is not None
        assert ns.status == "CLOSED"  # Never reopened!
        assert ns.input_octets == 2_500_000
        assert ns.output_octets == 12_000_000
        assert ns.session_duration_seconds == 600
        assert ns.termination_cause == "User-Request"

        agg = session.scalar(
            select(UsageAggregate).where(
                UsageAggregate.tenant_id == tenant_a_id,
                UsageAggregate.network_account_id == acct_a_id,
                UsageAggregate.period_date == t0.date(),
            )
        )
        assert agg is not None
        assert agg.session_count == 1
        assert agg.total_input_octets == 2_500_000
        assert agg.total_output_octets == 12_000_000
        assert agg.total_session_seconds == 600


def test_b4_radacct_bridge_rejects_spoofed_tenant_and_unknown_nas(
    session_factory: sessionmaker[Session],
    two_tenant_radius_env: dict[str, object],
) -> None:
    suffix = str(two_tenant_radius_env["suffix"])
    tenant_b_id = two_tenant_radius_env["tenant_b_id"]
    nas_ip_a = str(two_tenant_radius_env["nas_ip_a"])
    shared_username = str(two_tenant_radius_env["shared_username"])
    admin_ctx = two_tenant_radius_env["admin_ctx"]
    assert isinstance(tenant_b_id, UUID)
    assert isinstance(admin_ctx, VerifiedPlatformAdminContext)

    spoofed_uid = f"spoof-{suffix}"
    unknown_uid = f"unknown-{suffix}"

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        # Row from Tenant A's NAS claiming Tenant B's tenant_id -> MUST be rejected
        session.add(
            RadAcct(
                acctsessionid=f"s-spoof-{suffix}",
                acctuniqueid=spoofed_uid,
                username=shared_username,
                nasipaddress=nas_ip_a,
                acctstarttime=datetime.now(UTC),
                tenant_id=tenant_b_id,
            )
        )
        # Row from an unregistered NAS IP -> MUST be skipped
        session.add(
            RadAcct(
                acctsessionid=f"s-unk-{suffix}",
                acctuniqueid=unknown_uid,
                username=shared_username,
                nasipaddress="198.51.100.250",
                acctstarttime=datetime.now(UTC),
                tenant_id=None,
            )
        )

    res = sync_radacct_to_network_sessions(session_factory)
    assert res["skipped_tenant_mismatch"] >= 1
    assert res["skipped_unknown_nas"] >= 1

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        assert (
            session.scalar(
                select(NetworkSession).where(NetworkSession.acct_unique_id == spoofed_uid)
            )
            is None
        )
        assert (
            session.scalar(
                select(NetworkSession).where(NetworkSession.acct_unique_id == unknown_uid)
            )
            is None
        )


def test_b4_radacct_bridge_no_head_of_line_starvation_and_stop_before_start(
    session_factory: sessionmaker[Session],
    two_tenant_radius_env: dict[str, object],
) -> None:
    """Unknown-NAS rows never starve legitimate rows, and Stop-before-Start stays CLOSED."""
    suffix = str(two_tenant_radius_env["suffix"])
    tenant_a_id = two_tenant_radius_env["tenant_a_id"]
    acct_a_id = two_tenant_radius_env["acct_a_id"]
    nas_ip_a = str(two_tenant_radius_env["nas_ip_a"])
    shared_username = str(two_tenant_radius_env["shared_username"])
    admin_ctx = two_tenant_radius_env["admin_ctx"]
    assert isinstance(tenant_a_id, UUID)
    assert isinstance(acct_a_id, UUID)
    assert isinstance(admin_ctx, VerifiedPlatformAdminContext)

    t0 = datetime.now(UTC).replace(microsecond=0)
    legit_uid = f"sbs-legit-{suffix}"

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        # Seed 3 unknown-NAS rows BEFORE the legitimate row (exceeding batch_size=2)
        for idx in range(3):
            session.add(
                RadAcct(
                    acctsessionid=f"unk-{idx}-{suffix}",
                    acctuniqueid=f"unk-hol-{idx}-{suffix}",
                    username=shared_username,
                    nasipaddress="198.51.100.251",
                    acctstarttime=t0,
                    tenant_id=None,
                )
            )
        session.flush()
        # Seed a Stop-before-Start legitimate row (acctstarttime=None, acctstoptime=t0)
        session.add(
            RadAcct(
                acctsessionid=f"sbs-{suffix}",
                acctuniqueid=legit_uid,
                username=shared_username,
                nasipaddress=nas_ip_a,
                acctstarttime=None,
                acctstoptime=t0,
                acctsessiontime=120,
                acctinputoctets=500_000,
                acctoutputoctets=1_500_000,
                acctterminatecause="Idle-Timeout",
                tenant_id=None,
            )
        )

    # Even with batch_size=2 (< 3 unknown-NAS rows), legitimate row MUST NOT be starved
    res = sync_radacct_to_network_sessions(session_factory, batch_size=2)
    assert res["created"] >= 1
    assert res["closed"] >= 1
    assert res["skipped_unknown_nas"] >= 3

    # Late Start timestamp arrives after Stop -> backfills started_at without reopening CLOSED
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        ra = session.scalar(select(RadAcct).where(RadAcct.acctuniqueid == legit_uid))
        assert ra is not None
        ra.acctstarttime = t0 - timedelta(seconds=120)

    sync_radacct_to_network_sessions(session_factory, batch_size=2)

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        ns = session.scalar(
            select(NetworkSession).where(
                NetworkSession.tenant_id == tenant_a_id,
                NetworkSession.acct_unique_id == legit_uid,
            )
        )
        assert ns is not None
        assert ns.status == "CLOSED"
        assert ns.started_at == t0 - timedelta(seconds=120)
        assert ns.stopped_at == t0
        assert ns.input_octets == 500_000
        assert ns.output_octets == 1_500_000


# ---------------------------------------------------------------------------
# B5: Runtime NOSUPERUSER NOBYPASSRLS role separation & FORCE RLS enforcement
# ---------------------------------------------------------------------------


def test_b5_runtime_roles_enforce_force_rls_and_least_privilege(
    db_engine: Engine,
    two_tenant_radius_env: dict[str, object],
) -> None:
    tenant_a_id = two_tenant_radius_env["tenant_a_id"]
    tenant_b_id = two_tenant_radius_env["tenant_b_id"]
    router_a_id = two_tenant_radius_env["router_a_id"]
    router_b_id = two_tenant_radius_env["router_b_id"]
    assert isinstance(tenant_a_id, UUID)
    assert isinstance(tenant_b_id, UUID)

    # Verify init-runtime-roles.sql enforces NOSUPERUSER NOBYPASSRLS for all runtime roles
    init_sql = (REPO_ROOT / "infrastructure" / "postgres" / "init-runtime-roles.sql").read_text(
        encoding="utf-8"
    )
    for role_name in ("wiflow_app", "wiflow_worker", "wiflow_radius"):
        assert role_name in init_sql
    assert init_sql.count("NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS") >= 6
    assert (
        "REVOKE SELECT ON public.scheduler_tenant_queue FROM wiflow_app, wiflow_worker"
        in init_sql
    )

    with db_engine.connect() as conn:
        role_row = conn.execute(
            text(
                "SELECT rolname, rolsuper, rolcreaterole, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
    can_create_roles = bool(role_row.rolsuper or role_row.rolcreaterole)

    if can_create_roles:
        # Admin/superuser DB connection: provision & verify dedicated NOSUPERUSER NOBYPASSRLS roles
        status = apply_runtime_roles(
            db_engine,
            app_password="change_me_app_runtime_password",
            worker_password="change_me_worker_runtime_password",
            radius_password="change_me_radius_sql_password",
        )
        for role_name in ("wiflow_app", "wiflow_worker", "wiflow_radius"):
            assert status[role_name]["rolsuper"] is False
            assert status[role_name]["rolbypassrls"] is False

        base_url = make_url(get_settings().database_url)
        app_url = base_url.set(username="wiflow_app", password="change_me_app_runtime_password")
        radius_url = base_url.set(
            username="wiflow_radius", password="change_me_radius_sql_password"
        )
        runtime_engine = create_db_engine(
            app_url.render_as_string(hide_password=False), pool_size=1
        )
        dispose_runtime = True
    else:
        # Already running as a NOSUPERUSER NOBYPASSRLS runtime role (e.g., local test DB)
        assert role_row.rolsuper is False
        assert role_row.rolbypassrls is False
        runtime_engine = db_engine
        dispose_runtime = False
        radius_url = None

    try:
        runtime_sf = create_session_factory(runtime_engine)

        # Unscoped query under NOSUPERUSER NOBYPASSRLS MUST return 0 routers (FORCE RLS active)
        with runtime_sf() as session, session.begin():
            unscoped_rows = list(session.scalars(select(Router.id)).all())
            assert unscoped_rows == []

        # Tenant A context MUST see Router A and NEVER Router B
        ctx_a = VerifiedTenantContext(
            tenant_id=tenant_a_id,
            user_id=UUID(int=0),
            membership_id=UUID(int=0),
        )
        with tenant_scoped_transaction(runtime_sf, ctx_a) as session:
            visible_ids = set(session.scalars(select(Router.id)).all())
            assert router_a_id in visible_ids
            assert router_b_id not in visible_ids
    finally:
        if dispose_runtime:
            runtime_engine.dispose()

    if radius_url is not None:
        radius_engine = create_db_engine(
            radius_url.render_as_string(hide_password=False), pool_size=1
        )
        try:
            with radius_engine.connect() as conn:
                nas_count = conn.execute(text("SELECT COUNT(*) FROM radius.nas")).scalar_one()
                assert nas_count >= 2

                with pytest.raises(ProgrammingError):
                    conn.execute(text("SELECT COUNT(*) FROM public.users"))
        finally:
            radius_engine.dispose()
