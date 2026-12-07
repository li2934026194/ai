from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext
from .schemas import (
    ApplyCreateReq,
    ApplyRejectReq,
    PoCancelReq,
    PoReceiveReq,
    SalesHistoryCsvReq,
    SkuSupplyParamsReq,
    WeeklyReviewCreateReq,
    WhatIfSandboxReq,
)
from .services.forecast_service import ForecastAndInventoryService
from .services.operations_service import SupplyOperationsService
from .services.replenishment_service import ReplenishmentWorkflowService


class M5M6SupplyService:
    """Stable entry point that composes the forecast, workflow, and operations services."""

    def __init__(self) -> None:
        self.forecast_service = ForecastAndInventoryService()
        self.replenishment_service = ReplenishmentWorkflowService(self.forecast_service)
        self.operations_service = SupplyOperationsService(
            self.forecast_service, self.replenishment_service
        )

    async def _load_sku_context(self, session: AsyncSession, org_id: str, sku: str):
        return await self.forecast_service._load_sku_context(session, org_id, sku)

    async def get_forecast_and_suggestion(
        self,
        session: AsyncSession,
        org_id: str,
        sku: str,
        route_code: str | None = None,
        objective_mode: str | None = None,
    ) -> dict:
        return await self.forecast_service.get_forecast_and_suggestion(session, org_id, sku, route_code, objective_mode)

    async def run_whatif_sandbox(self, session: AsyncSession, org_id: str, req: WhatIfSandboxReq) -> dict:
        return await self.forecast_service.run_whatif_sandbox(session, org_id, req)

    async def list_applies(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.replenishment_service.list_applies(session, org_id)

    async def create_apply(
        self, session: AsyncSession, org_id: str, req: ApplyCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.replenishment_service.create_apply(session, org_id, req, actor, trace_id)

    async def submit_apply_flow(
        self, session: AsyncSession, org_id: str, apply_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.replenishment_service.submit_apply_flow(session, org_id, apply_id, actor, trace_id)

    async def approve_apply_flow(
        self, session: AsyncSession, org_id: str, apply_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.replenishment_service.approve_apply_flow(session, org_id, apply_id, actor, trace_id)

    async def reject_apply_flow(
        self, session: AsyncSession, org_id: str, apply_id: str, req: ApplyRejectReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.replenishment_service.reject_apply_flow(session, org_id, apply_id, req, actor, trace_id)

    async def list_pos(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.replenishment_service.list_pos(session, org_id)

    async def ship_po(self, session: AsyncSession, org_id: str, po_id: str, actor: ActorContext, trace_id: str) -> dict:
        return await self.replenishment_service.ship_po(session, org_id, po_id, actor, trace_id)

    async def receive_po(
        self, session: AsyncSession, org_id: str, po_id: str, req: PoReceiveReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.replenishment_service.receive_po(session, org_id, po_id, req, actor, trace_id)

    async def cancel_po(
        self, session: AsyncSession, org_id: str, po_id: str, req: PoCancelReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.replenishment_service.cancel_po(session, org_id, po_id, req, actor, trace_id)

    async def list_alerts(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.operations_service.list_alerts(session, org_id)

    async def ack_alert(self, session: AsyncSession, org_id: str, alert_id: str, actor: ActorContext, trace_id: str) -> dict:
        return await self.operations_service.ack_alert(session, org_id, alert_id, actor, trace_id)

    async def list_weekly_reviews(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.operations_service.list_weekly_reviews(session, org_id)

    async def create_weekly_review(
        self, session: AsyncSession, org_id: str, req: WeeklyReviewCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.operations_service.create_weekly_review(session, org_id, req, actor, trace_id)

    async def import_sales_csv(
        self, session: AsyncSession, org_id: str, req: SalesHistoryCsvReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.operations_service.import_sales_csv(session, org_id, req, actor, trace_id)

    async def update_sku_supply_params(
        self, session: AsyncSession, org_id: str, sku: str, req: SkuSupplyParamsReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.forecast_service.update_sku_supply_params(session, org_id, sku, req, actor, trace_id)

    async def scan_alerts(self, session: AsyncSession, org_id: str, actor: ActorContext, trace_id: str) -> dict:
        return await self.operations_service.scan_alerts(session, org_id, actor, trace_id)
