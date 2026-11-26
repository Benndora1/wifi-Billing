from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.audit.models import AuditLog
from app.modules.identity.service import ConflictError
from app.modules.network.models import NetworkSite


def create_network_site(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    name: str,
    code: str,
    location_description: str | None = None,
    timezone: str | None = None,
    request_id: str | None = None,
) -> NetworkSite:
    normalized_code = code.strip().lower()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        existing = session.scalar(
            select(NetworkSite).where(
                NetworkSite.tenant_id == tenant_ctx.tenant_id,
                NetworkSite.code == normalized_code,
            )
        )
        if existing is not None:
            raise ConflictError(f"Network site code '{normalized_code}' already exists.")

        site = NetworkSite(
            tenant_id=tenant_ctx.tenant_id,
            name=name.strip(),
            code=normalized_code,
            location_description=location_description,
            timezone=timezone,
            status="ACTIVE",
        )
        session.add(site)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="network.site_created",
                resource_type="network_site",
                resource_id=str(site.id),
                request_id=request_id,
                metadata_json={"code": site.code, "name": site.name},
            )
        )
        return site


def list_network_sites(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[NetworkSite]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(NetworkSite).order_by(NetworkSite.name.asc())
            ).all()
        )
