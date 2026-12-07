import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0CostRequest, M0Order, M0Product, M0Shop, M0SupplierQuote
from app.modules.m0_catalog.schemas import CostDecisionReq, CostProposeReq


class LedgerService:
    async def list_orders_and_quotes(
        self, session: AsyncSession, org_id: str, actor: ActorContext | None = None
    ) -> dict:
        orders = (
            await session.scalars(select(M0Order).where(M0Order.org_id == org_id).order_by(M0Order.order_date.desc()).limit(100))
        ).all()
        if actor and actor.allowed_shop_ids:
            allowed_shops = (
                await session.scalars(select(M0Shop).where(M0Shop.org_id == org_id))
            ).all()
            allowed_ids = {
                s.shop_id for s in allowed_shops if s.shop_id in actor.allowed_shop_ids or s.shop_code in actor.allowed_shop_ids
            } | set(actor.allowed_shop_ids)
            orders = [o for o in orders if o.shop_id in allowed_ids]
        quotes = (
            await session.scalars(select(M0SupplierQuote).where(M0SupplierQuote.org_id == org_id).order_by(M0SupplierQuote.sku))
        ).all()
        cost_reqs = (
            await session.scalars(select(M0CostRequest).where(M0CostRequest.org_id == org_id).order_by(M0CostRequest.created_at.desc()))
        ).all()
        return {
            "orders": [
                {
                    "order_id": o.order_id,
                    "shop_id": o.shop_id,
                    "sku": o.sku,
                    "order_date": o.order_date,
                    "qty": o.qty,
                    "revenue_usd": o.revenue_usd,
                    "is_mock": o.is_mock,
                    "status": o.status,
                }
                for o in orders
            ],
            "quotes": [
                {
                    "quote_id": q.quote_id,
                    "sku": q.sku,
                    "supplier_name": q.supplier_name,
                    "unit_price_rmb": q.unit_price_rmb,
                    "moq": q.moq,
                    "lead_time_days": q.lead_time_days,
                    "is_simulated": q.is_simulated,
                    "note": q.note,
                }
                for q in quotes
            ],
            "cost_requests": [
                {
                    "req_id": c.req_id,
                    "sku": c.sku,
                    "old_cost_usd": c.old_cost_usd,
                    "new_cost_usd": c.new_cost_usd,
                    "reason": c.reason,
                    "status": c.status,
                    "proposer_id": c.proposer_id,
                    "reviewer_id": c.reviewer_id,
                }
                for c in cost_reqs
            ],
        }

    async def propose_cost_change(
        self, session: AsyncSession, org_id: str, req: CostProposeReq, actor: ActorContext, trace_id: str
    ) -> dict:
        prod = await session.scalar(select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == req.sku))
        if not prod:
            raise M7Error("M7-4041", f"未找到 SKU: {req.sku}", http_status=404)
        req_id = f"cst_{uuid.uuid4().hex[:10]}"
        session.add(
            M0CostRequest(
                req_id=req_id,
                org_id=org_id,
                sku=req.sku,
                old_cost_usd=prod.unit_cost_usd,
                new_cost_usd=req.new_cost_usd,
                reason=req.reason,
                status="PENDING",
                proposer_id=actor.user_id,
            )
        )
        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            module="M0",
            action="COST_CHANGE_PROPOSED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 发起 {req.sku} 成本调整申请（${prod.unit_cost_usd} -> ${req.new_cost_usd}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"req_id": req_id, "status": "PENDING"}

    async def decide_cost_change(
        self, session: AsyncSession, org_id: str, req_id: str, req: CostDecisionReq, actor: ActorContext, trace_id: str
    ) -> dict:
        cr = await session.scalar(select(M0CostRequest).where(M0CostRequest.org_id == org_id, M0CostRequest.req_id == req_id))
        if not cr:
            raise M7Error("M7-4041", f"未找到成本申请: {req_id}", http_status=404)
        if get_settings().M7_STRICT_SEPARATION_OF_DUTIES and cr.proposer_id == actor.user_id:
            raise M7Error("M7-4032", "违反职责分离：发起人禁止自批成本变更", http_status=403)
        cr.status = req.decision
        cr.reviewer_id = actor.user_id
        if req.decision == "APPROVED":
            prod = await session.scalar(select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == cr.sku))
            if prod:
                prod.unit_cost_usd = cr.new_cost_usd
        await write_audit_event(
            session,
            org_id=org_id,
            sku=cr.sku,
            module="M0",
            action="COST_CHANGE_DECIDED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} {'批准' if req.decision == 'APPROVED' else '驳回'}了 {cr.sku} 成本变更申请",
            trace_id=trace_id,
        )
        await session.commit()
        return {"req_id": req_id, "status": cr.status}
