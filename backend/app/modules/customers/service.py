from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.audit.models import AuditLog
from app.modules.customers.models import Customer, CustomerContact, NetworkAccount
from app.modules.identity.service import AuthError, ConflictError
from app.modules.network.models import NetworkSite


def create_customer(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    full_name: str,
    customer_code: str | None = None,
    primary_phone_e164: str | None = None,
    email: str | None = None,
    customer_type: str = "REGISTERED",
    notes: str | None = None,
    request_id: str | None = None,
) -> Customer:
    normalized_code = customer_code.strip() if customer_code else None
    normalized_email = email.strip().lower() if email else None

    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        if normalized_code is not None:
            existing = session.scalar(
                select(Customer).where(
                    Customer.tenant_id == tenant_ctx.tenant_id,
                    Customer.customer_code == normalized_code,
                )
            )
            if existing is not None:
                raise ConflictError(f"Customer code '{normalized_code}' already exists.")

        customer = Customer(
            tenant_id=tenant_ctx.tenant_id,
            customer_code=normalized_code,
            full_name=full_name.strip(),
            primary_phone_e164=primary_phone_e164,
            email=normalized_email,
            customer_type=customer_type,
            status="ACTIVE",
            notes=notes,
        )
        session.add(customer)
        session.flush()

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="customer.created",
                resource_type="customer",
                resource_id=str(customer.id),
                request_id=request_id,
                metadata_json={"customer_type": customer.customer_type},
            )
        )
        return customer


def list_customers(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
) -> list[Customer]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(select(Customer).order_by(Customer.created_at.desc())).all()
        )


def add_customer_contact(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    customer_id: UUID,
    contact_type: str,
    value: str,
    is_primary: bool = False,
) -> CustomerContact:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        customer = session.scalar(select(Customer).where(Customer.id == customer_id))
        if customer is None:
            raise AuthError("Customer not found.", status_code=404)

        contact = CustomerContact(
            tenant_id=tenant_ctx.tenant_id,
            customer_id=customer.id,
            contact_type=contact_type,
            value=value.strip(),
            is_primary=is_primary,
        )
        session.add(contact)
        session.flush()
        return contact


def list_customer_contacts(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    customer_id: UUID,
) -> list[CustomerContact]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(CustomerContact)
                .where(CustomerContact.customer_id == customer_id)
                .order_by(CustomerContact.created_at.asc())
            ).all()
        )


def create_network_account(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    customer_id: UUID,
    account_type: str,
    username: str,
    site_id: UUID | None = None,
    request_id: str | None = None,
) -> NetworkAccount:
    normalized_username = username.strip().lower()
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        customer = session.scalar(select(Customer).where(Customer.id == customer_id))
        if customer is None:
            raise AuthError("Customer not found.", status_code=404)

        if site_id is not None:
            site = session.scalar(select(NetworkSite).where(NetworkSite.id == site_id))
            if site is None:
                raise AuthError("Network site not found in this tenant.", status_code=404)

        account = NetworkAccount(
            tenant_id=tenant_ctx.tenant_id,
            customer_id=customer.id,
            site_id=site_id,
            account_type=account_type,
            username=normalized_username,
            status="ACTIVE",
        )
        session.add(account)
        try:
            session.flush()
        except IntegrityError as exc:
            raise ConflictError(
                f"Network account username '{normalized_username}' is in use."
            ) from exc

        session.add(
            AuditLog(
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=tenant_ctx.user_id,
                action="network_account.created",
                resource_type="network_account",
                resource_id=str(account.id),
                request_id=request_id,
                metadata_json={
                    "customer_id": str(customer.id),
                    "account_type": account_type,
                    "username": normalized_username,
                },
            )
        )
        return account


def list_customer_network_accounts(
    session_factory: sessionmaker[Session],
    *,
    tenant_ctx: VerifiedTenantContext,
    customer_id: UUID,
) -> list[NetworkAccount]:
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        return list(
            session.scalars(
                select(NetworkAccount)
                .where(NetworkAccount.customer_id == customer_id)
                .order_by(NetworkAccount.created_at.asc())
            ).all()
        )
