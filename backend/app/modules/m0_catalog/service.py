from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext
from app.modules.m0_catalog.schemas import (
    CostDecisionReq,
    CostProposeReq,
    ProductCreateReq,
    ShopCreateReq,
    StocktakeReq,
)
from .services.catalog_service import CatalogService
from .services.inventory_service import InventoryService
from .services.ledger_service import LedgerService


class M0CatalogService:
    """Stable façade preserving the module service API while composing focused services."""

    def __init__(self) -> None:
        self.catalog_service = CatalogService()
        self.ledger_service = LedgerService()
        self.inventory_service = InventoryService()

    async def list_shops(self, session: AsyncSession, org_id: str, actor: ActorContext | None = None) -> list[dict]:
        return await self.catalog_service.list_shops(session, org_id, actor)

    async def create_shop(
        self, session: AsyncSession, org_id: str, req: ShopCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.catalog_service.create_shop(session, org_id, req, actor, trace_id)

    async def sync_shop(
        self, session: AsyncSession, org_id: str, shop_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.catalog_service.sync_shop(session, org_id, shop_id, actor, trace_id)

    async def list_products(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.catalog_service.list_products(session, org_id)

    async def upsert_product(
        self, session: AsyncSession, org_id: str, req: ProductCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.catalog_service.upsert_product(session, org_id, req, actor, trace_id)

    async def list_orders_and_quotes(
        self, session: AsyncSession, org_id: str, actor: ActorContext | None = None
    ) -> dict:
        return await self.ledger_service.list_orders_and_quotes(session, org_id, actor)

    async def propose_cost_change(
        self, session: AsyncSession, org_id: str, req: CostProposeReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.ledger_service.propose_cost_change(session, org_id, req, actor, trace_id)

    async def decide_cost_change(
        self, session: AsyncSession, org_id: str, req_id: str, req: CostDecisionReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.ledger_service.decide_cost_change(session, org_id, req_id, req, actor, trace_id)

    async def list_inventory(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.inventory_service.list_inventory(session, org_id)

    async def list_fx_rates(self, session: AsyncSession, org_id: str) -> list[dict]:
        return await self.catalog_service.list_fx_rates(session, org_id)

    async def submit_stocktake(
        self, session: AsyncSession, org_id: str, req: StocktakeReq, actor: ActorContext, trace_id: str
    ) -> dict:
        return await self.inventory_service.submit_stocktake(session, org_id, req, actor, trace_id)

    async def import_csv_orders(
        self,
        session: AsyncSession,
        org_id: str,
        csv_text: str,
        actor: ActorContext,
        trace_id: str,
        filename: str = "",
        source_type: str = "auto",
    ) -> dict:
        return await self.inventory_service.import_csv_orders(session, org_id, csv_text, actor, trace_id, filename, source_type)
