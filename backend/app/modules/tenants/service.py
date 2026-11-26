from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import (
    VerifiedPlatformAdminContext,
    VerifiedTenantContext,
    platform_admin_transaction,
    tenant_scoped_transaction,
)
from app.modules.audit.models import AuditLog
from app.modules.identity.models import Role, TenantMembership, User, UserRole
from app.modules.identity.security import hash_password
from app.modules.identity.service import AuthError, ConflictError
from app.modules.tenants.models import (
    SaasPlan,
    Tenant,
    TenantSettings,
    TenantSubscription,
)


def create_saas_plan(
    session_factory: sessionmaker[Session],
    *,
    admin_ctx: VerifiedPlatformAdminContext,
    code: str,
    name: str,
    description: str | None,
    monthly_price: Decimal,
    currency_code: str,
    max_routers: int,
    max_sites: int,
    max_active_subscribers: int,
    features_json: dict[str, Any],
) -> SaasPlan:
    normalized_code = code.strip().lower()
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        existing = session.scalar(select(SaasPlan).where(SaasPlan.code == normalized_code))
        if existing is not None:
            raise ConflictError(f"SaaS plan '{normalized_code}' already exists.")

        plan = SaasPlan(
            code=normalized_code,
            name=name.strip(),
            description=description,
            monthly_price=monthly_price,
            currency_code=currency_code,
            max_routers=max_routers,
            max_sites=max_sites,
            max_active_subscribers=max_active_subscribers,
            features_json=features_json,
            is_active=True,
        )
        session.add(plan)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=None,
                actor_user_id=admin_ctx.actor_user_id,
                action="platform.saas_plan_created",
                resource_type="saas_plan",
                resource_id=str(plan.id),
                request_id=admin_ctx.request_id,
                metadata_json={"code": plan.code, "monthly_price": str(plan.monthly_price)},
            )
        )
        return plan


def list_saas_plans(
    session_factory: sessionmaker[Session],
    *,
    admin_ctx: VerifiedPlatformAdminContext,
) -> list[SaasPlan]:
    with platform_admin_transaction(session_factory, admin_ctx, record_audit=False) as session:
        return list(session.scalars(select(SaasPlan).order_by(SaasPlan.monthly_price.asc())).all())


def _latest_subscription_tuple(
    session: Session,
    tenant_id: UUID,
) -> tuple[TenantSubscription, SaasPlan] | None:
    row = session.execute(
        select(TenantSubscription, SaasPlan)
        .join(SaasPlan, SaasPlan.id == TenantSubscription.saas_plan_id)
        .where(TenantSubscription.tenant_id == tenant_id)
        .order_by(TenantSubscription.created_at.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    return row[0], row[1]


def onboard_tenant(
    session_factory: sessionmaker[Session],
    *,
    admin_ctx: VerifiedPlatformAdminContext,
    name: str,
    slug: str,
    country_code: str,
    currency_code: str,
    timezone: str,
    saas_plan_code: str,
    subscription_status: str,
    owner_email: str,
    owner_full_name: str | None = None,
    owner_password: str | None = None,
    support_email: str | None = None,
    support_phone_e164: str | None = None,
) -> tuple[Tenant, TenantSettings, TenantSubscription, SaasPlan]:
    normalized_slug = slug.strip().lower()
    normalized_email = owner_email.strip().lower()

    with platform_admin_transaction(session_factory, admin_ctx) as session:
        if session.scalar(select(Tenant).where(Tenant.slug == normalized_slug)) is not None:
            raise ConflictError(f"Tenant slug '{normalized_slug}' is already in use.")

        plan = session.scalar(
            select(SaasPlan).where(
                SaasPlan.code == saas_plan_code.strip().lower(),
                SaasPlan.is_active.is_(True),
            )
        )
        if plan is None:
            raise AuthError(f"Active SaaS plan '{saas_plan_code}' not found.", status_code=404)

        owner_role = session.scalar(
            select(Role).where(Role.tenant_id.is_(None), Role.code == "isp_owner")
        )
        if owner_role is None:
            raise AuthError("System role 'isp_owner' is not seeded.", status_code=500)

        owner_user = session.scalar(select(User).where(User.email == normalized_email))
        if owner_user is None:
            if not owner_full_name or not owner_password:
                raise AuthError(
                    "Owner user does not exist; provide owner_full_name and owner_password.",
                    status_code=400,
                )
            owner_user = User(
                email=normalized_email,
                full_name=owner_full_name.strip(),
                password_hash=hash_password(owner_password),
                is_active=True,
                is_platform_admin=False,
                email_verified_at=datetime.now(UTC),
            )
            session.add(owner_user)
            session.flush()

        tenant = Tenant(
            name=name.strip(),
            slug=normalized_slug,
            country_code=country_code,
            currency_code=currency_code,
            timezone=timezone.strip(),
            status="ACTIVE",
        )
        session.add(tenant)
        session.flush()

        settings = TenantSettings(
            tenant_id=tenant.id,
            brand_name=tenant.name,
            support_email=support_email or normalized_email,
            support_phone_e164=support_phone_e164,
            primary_color="#0284C7",
        )
        subscription = TenantSubscription(
            tenant_id=tenant.id,
            saas_plan_id=plan.id,
            status=subscription_status,
            starts_at=datetime.now(UTC),
        )
        membership = TenantMembership(
            tenant_id=tenant.id,
            user_id=owner_user.id,
            status="ACTIVE",
        )
        session.add_all([settings, subscription, membership])
        session.flush()

        session.add(
            UserRole(
                tenant_id=tenant.id,
                membership_id=membership.id,
                role_id=owner_role.id,
            )
        )
        session.add(
            AuditLog(
                tenant_id=tenant.id,
                actor_user_id=admin_ctx.actor_user_id,
                action="platform.tenant_onboarded",
                resource_type="tenant",
                resource_id=str(tenant.id),
                request_id=admin_ctx.request_id,
                metadata_json={
                    "slug": tenant.slug,
                    "saas_plan_code": plan.code,
                    "owner_email": normalized_email,
                },
            )
        )
        return tenant, settings, subscription, plan


def list_all_tenants(
    session_factory: sessionmaker[Session],
    *,
    admin_ctx: VerifiedPlatformAdminContext,
) -> list[tuple[Tenant, tuple[TenantSubscription, SaasPlan] | None]]:
    with platform_admin_transaction(session_factory, admin_ctx, record_audit=False) as session:
        tenants = list(session.scalars(select(Tenant).order_by(Tenant.created_at.desc())).all())
        return [(t, _latest_subscription_tuple(session, t.id)) for t in tenants]


def update_tenant_status(
    session_factory: sessionmaker[Session],
    *,
    admin_ctx: VerifiedPlatformAdminContext,
    tenant_id: UUID,
    new_status: str,
) -> tuple[Tenant, tuple[TenantSubscription, SaasPlan] | None]:
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        if tenant is None:
            raise AuthError("Tenant not found.", status_code=404)

        previous_status = tenant.status
        tenant.status = new_status
        session.add(
            AuditLog(
                tenant_id=tenant.id,
                actor_user_id=admin_ctx.actor_user_id,
                action="platform.tenant_status_updated",
                resource_type="tenant",
                resource_id=str(tenant.id),
                request_id=admin_ctx.request_id,
                metadata_json={
                    "previous_status": previous_status,
                    "new_status": new_status,
                    "reason": admin_ctx.reason,
                },
            )
        )
        return tenant, _latest_subscription_tuple(session, tenant.id)


def update_tenant_subscription(
    session_factory: sessionmaker[Session],
    *,
    admin_ctx: VerifiedPlatformAdminContext,
    tenant_id: UUID,
    saas_plan_code: str,
    new_status: str,
) -> tuple[TenantSubscription, SaasPlan]:
    with platform_admin_transaction(session_factory, admin_ctx) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id))
        if tenant is None:
            raise AuthError("Tenant not found.", status_code=404)

        plan = session.scalar(
            select(SaasPlan).where(SaasPlan.code == saas_plan_code.strip().lower())
        )
        if plan is None:
            raise AuthError(f"SaaS plan '{saas_plan_code}' not found.", status_code=404)

        latest = session.scalar(
            select(TenantSubscription)
            .where(TenantSubscription.tenant_id == tenant_id)
            .order_by(TenantSubscription.created_at.desc())
            .with_for_update()
        )
        if latest is None:
            latest = TenantSubscription(
                tenant_id=tenant_id,
                saas_plan_id=plan.id,
                status=new_status,
                starts_at=datetime.now(UTC),
            )
            session.add(latest)
            session.flush()
        else:
            latest.saas_plan_id = plan.id
            latest.status = new_status

        session.add(
            AuditLog(
                tenant_id=tenant.id,
                actor_user_id=admin_ctx.actor_user_id,
                action="platform.tenant_subscription_updated",
                resource_type="tenant_subscription",
                resource_id=str(latest.id),
                request_id=admin_ctx.request_id,
                metadata_json={
                    "saas_plan_code": plan.code,
                    "status": new_status,
                    "reason": admin_ctx.reason,
                },
            )
        )
        return latest, plan


def get_current_tenant_workspace(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> tuple[Tenant, TenantSettings, tuple[TenantSubscription, SaasPlan] | None]:
    """Fetch current tenant profile, settings, and SaaS subscription inside RLS transaction."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_ctx.tenant_id))
        if tenant is None:
            raise AuthError("Tenant not found.", status_code=404)

        settings = session.scalar(
            select(TenantSettings).where(TenantSettings.tenant_id == tenant_ctx.tenant_id)
        )
        if settings is None:
            settings = TenantSettings(tenant_id=tenant.id, brand_name=tenant.name)
            session.add(settings)
            session.flush()

        sub = _latest_subscription_tuple(session, tenant.id)
        return tenant, settings, sub


def update_current_tenant_settings(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    updates: dict[str, Any],
    request_id: str | None = None,
) -> TenantSettings:
    """Update non-secret tenant settings inside a tenant-scoped RLS transaction."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        settings = session.scalar(
            select(TenantSettings)
            .where(TenantSettings.tenant_id == tenant_ctx.tenant_id)
            .with_for_update()
        )
        if settings is None:
            settings = TenantSettings(tenant_id=tenant_ctx.tenant_id)
            session.add(settings)
            session.flush()

        changed_fields: list[str] = []
        for field_name, value in updates.items():
            setattr(settings, field_name, value)
            changed_fields.append(field_name)

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="tenant.settings_updated",
                resource_type="tenant_settings",
                resource_id=str(settings.id),
                request_id=request_id,
                metadata_json={"changed_fields": sorted(changed_fields)},
            )
        )
        return settings
