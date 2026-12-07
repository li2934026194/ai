from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.auth_rbac import ActorContext
from app.modules.m2_m3_bi.schemas import (
    AdAdjustReq,
    AdCreateReq,
    BiAskReq,
    CompetitorCreateReq,
    CompetitorUpdateReq,
    DesignerLayoutSaveReq,
)
from .services.campaign_service import CampaignMonitoringService
from .services.dashboard_service import DashboardService
from .services.insights_service import AnalyticsInsightsService


class M2M3BiService:
    """Stable façade preserving the module service API while composing focused services."""

    def __init__(self) -> None:
        self.dashboard_service = DashboardService()
        self.campaign_service = CampaignMonitoringService()
        self.insights_service = AnalyticsInsightsService(
            self.dashboard_service, self.campaign_service
        )

    async def get_home_workbench(self, session: AsyncSession, org_id: str) -> dict:
        return await self.dashboard_service.get_home_workbench(session, org_id)

    async def get_m2_overview(
        self,
        session: AsyncSession,
        org_id: str,
        include_mock: bool = False,
        shop_id: str | None = None,
        actor: ActorContext | None = None,
    ) -> dict:
        return await self.dashboard_service.get_m2_overview(session, org_id, include_mock, shop_id, actor)

    async def list_ads(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.campaign_service.list_ads(session, org_id)

    async def create_ad(
        self, session: AsyncSession, org_id: str, req: AdCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.campaign_service.create_ad(session, org_id, req, actor, trace_id)

    async def adjust_ad(
        self, session: AsyncSession, org_id: str, campaign_id: str, req: AdAdjustReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.campaign_service.adjust_ad(session, org_id, campaign_id, req, actor, trace_id)

    async def list_competitors(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.campaign_service.list_competitors(session, org_id)

    async def create_competitor(
        self, session: AsyncSession, org_id: str, req: CompetitorCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.campaign_service.create_competitor(session, org_id, req, actor, trace_id)

    async def update_competitor(
        self,
        session: AsyncSession,
        org_id: str,
        watch_id: str,
        req: CompetitorUpdateReq,
        actor: ActorContext,
        trace_id: str,
    ) -> dict:
        return await self.campaign_service.update_competitor(session, org_id, watch_id, req, actor, trace_id)

    async def ask_bi_assistant(
        self, session: AsyncSession, org_id: str, req: BiAskReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.insights_service.ask_bi_assistant(session, org_id, req, actor, trace_id)

    async def get_designer_layout(self, session: AsyncSession, org_id: str) -> dict:
        return await self.insights_service.get_designer_layout(session, org_id)

    async def save_designer_draft(
        self, session: AsyncSession, org_id: str, req: DesignerLayoutSaveReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.insights_service.save_designer_draft(session, org_id, req, actor, trace_id)

    async def publish_designer_layout(
        self, session: AsyncSession, org_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.insights_service.publish_designer_layout(session, org_id, actor, trace_id)

    async def query_designer_cards(self, session: AsyncSession, org_id: str, actor: ActorContext) -> dict:
        return await self.insights_service.query_designer_cards(session, org_id, actor)
