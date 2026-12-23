from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext
from app.modules.analytics.schemas import AnalyticsOverviewResponse
from app.modules.analytics.service import get_tenant_analytics_overview
from app.modules.identity.dependencies import get_db_session_factory, require_tenant_permission

analytics_router = APIRouter(prefix="/analytics", tags=["analytics"])


@analytics_router.get("/overview", response_model=AnalyticsOverviewResponse)
def get_analytics_overview(
    tenant_ctx: Annotated[VerifiedTenantContext, Depends(require_tenant_permission("payments.read"))],
    session_factory: Annotated[sessionmaker[Session], Depends(get_db_session_factory)],
) -> AnalyticsOverviewResponse:
    """Return authoritative tenant-scoped subscriber, subscription, and revenue analytics."""
    return get_tenant_analytics_overview(session_factory, tenant_ctx)
