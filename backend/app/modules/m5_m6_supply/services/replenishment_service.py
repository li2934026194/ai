import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0Inventory, M0Product

from ..domain.replenish_flow import (
    APPLY_ID_PREFIX,
    PO_ID_PREFIX,
    STATUS_LABELS,
    FlowError,
    approve_apply,
    cancel_purchase_order,
    close_apply,
    mark_shipping,
    receive_goods,
    reject_apply,
    submit_apply,
)
from ..domain.routes import route_lead_time
from ..models import M6PurchaseOrder, M6ReplenishApply
from ..schemas import ApplyCreateReq, ApplyRejectReq, PoCancelReq, PoReceiveReq
from .common import _now_utc
from .forecast_service import ForecastAndInventoryService


class ReplenishmentWorkflowService:
    def __init__(self, forecast_service: ForecastAndInventoryService) -> None:
        self.forecast_service = forecast_service

    async def list_applies(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(
                select(M6ReplenishApply)
                .where(M6ReplenishApply.org_id == org_id)
                .order_by(M6ReplenishApply.created_at.desc())
            )
        ).all()
        return [
            {
                "apply_id": r.apply_id,
                "sku": r.sku,
                "route_code": r.route_code,
                "objective_mode": r.objective_mode,
                "qty_suggest": r.qty_suggest,
                "qty_propose": r.qty_propose,
                "est_amount_rmb": r.est_amount_rmb,
                "status": r.status,
                "status_label": STATUS_LABELS.get(r.status, r.status),
                "submit_user": r.submit_user,
                "approve_user": r.approve_user,
                "reject_reason": r.reject_reason,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]

    async def create_apply(
        self, session: AsyncSession, org_id: str, req: ApplyCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        calc = await self.forecast_service.get_forecast_and_suggestion(
            session, org_id, req.sku, route_code=req.route_code, objective_mode=req.objective_mode
        )
        sug = calc["suggestion"]
        prod = await session.scalar(select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == req.sku))
        unit_cost = round(float(prod.unit_cost_usd) * 7.2, 2) if prod else 40.0
        apply_id = f"{APPLY_ID_PREFIX}{uuid.uuid4().hex[:8]}"
        session.add(
            M6ReplenishApply(
                apply_id=apply_id,
                org_id=org_id,
                sku=req.sku,
                route_code=req.route_code,
                objective_mode=req.objective_mode,
                qty_suggest=int(sug["qty"]),
                qty_propose=req.qty_propose,
                est_amount_rmb=round(req.qty_propose * unit_cost, 2),
                status="draft",
                snapshot_json=sug,
            )
        )
        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            module="M6",
            action="REPLENISH_APPLY_CREATED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 创建补货申请 {apply_id}（{req.sku}, {req.route_code}/{req.objective_mode}, {req.qty_propose}件）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"apply_id": apply_id, "status": "draft"}

    async def submit_apply_flow(
        self, session: AsyncSession, org_id: str, apply_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        row = await session.scalar(
            select(M6ReplenishApply).where(M6ReplenishApply.org_id == org_id, M6ReplenishApply.apply_id == apply_id)
        )
        if not row:
            raise M7Error("M7-4041", f"未找到补货申请: {apply_id}", http_status=404)
        try:
            res = submit_apply(
                {
                    "status": row.status,
                    "qty_propose": row.qty_propose,
                    "route_code": row.route_code,
                    "objective_mode": row.objective_mode,
                },
                submit_user=actor.user_id,
                now=_now_utc(),
            )
        except FlowError as exc:
            raise M7Error(exc.code, exc.message, http_status=422)
        row.status = res["status"]
        row.submit_user = res["submit_user"]
        row.submit_at = res["submit_at"]
        await write_audit_event(
            session,
            org_id=org_id,
            sku=row.sku,
            module="M6",
            action="REPLENISH_APPLY_SUBMITTED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 提交补货申请 {apply_id} 等待审批",
            trace_id=trace_id,
        )
        await session.commit()
        return {"apply_id": apply_id, "status": row.status}

    async def approve_apply_flow(
        self, session: AsyncSession, org_id: str, apply_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        row = await session.scalar(
            select(M6ReplenishApply).where(M6ReplenishApply.org_id == org_id, M6ReplenishApply.apply_id == apply_id)
        )
        if not row:
            raise M7Error("M7-4041", f"未找到补货申请: {apply_id}", http_status=404)
        if get_settings().M7_STRICT_SEPARATION_OF_DUTIES and row.submit_user == actor.user_id:
            raise M7Error("M7-4032", "违反职责分离：补货申请提交人禁止自批", http_status=403)
        prod = await session.scalar(select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == row.sku))
        lead_days = route_lead_time(row.route_code, max(int(prod.lead_time_days if prod else 12) - 9, 4))
        po_id = f"{PO_ID_PREFIX}{uuid.uuid4().hex[:8]}"
        try:
            out = approve_apply(
                {"apply_id": row.apply_id, "sku_id": row.sku, "status": row.status, "qty_propose": row.qty_propose},
                approve_user=actor.user_id,
                now=_now_utc(),
                po_id=po_id,
                lead_time_days=lead_days,
            )
        except FlowError as exc:
            raise M7Error(exc.code, exc.message, http_status=422)

        row.status = out["apply"]["status"]
        row.approve_user = out["apply"]["approve_user"]
        row.approve_at = out["apply"]["approve_at"]
        row.reject_reason = None
        po_data = out["purchase_order"]
        session.add(
            M6PurchaseOrder(
                po_id=po_data["po_id"],
                org_id=org_id,
                apply_id=row.apply_id,
                sku=row.sku,
                route_code=row.route_code,
                order_qty=po_data["order_qty"],
                receive_qty=0,
                defect_qty=0,
                status=po_data["status"],
                expect_arrive=po_data["expect_arrive"],
            )
        )
        inv_row = await session.scalar(
            select(M0Inventory).where(M0Inventory.org_id == org_id, M0Inventory.sku == row.sku)
        )
        if inv_row:
            inv_row.in_transit += po_data["order_qty"]
        await write_audit_event(
            session,
            org_id=org_id,
            sku=row.sku,
            module="M6",
            action="REPLENISH_APPLY_APPROVED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 审批通过补货申请 {apply_id} 并生成采购单 {po_id}（{po_data['order_qty']}件）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"apply_id": apply_id, "status": row.status, "po_id": po_id}

    async def reject_apply_flow(
        self, session: AsyncSession, org_id: str, apply_id: str, req: ApplyRejectReq, actor: ActorContext, trace_id: str
    ) -> dict:
        row = await session.scalar(
            select(M6ReplenishApply).where(M6ReplenishApply.org_id == org_id, M6ReplenishApply.apply_id == apply_id)
        )
        if not row:
            raise M7Error("M7-4041", f"未找到补货申请: {apply_id}", http_status=404)
        if get_settings().M7_STRICT_SEPARATION_OF_DUTIES and row.submit_user == actor.user_id:
            raise M7Error("M7-4032", "违反职责分离：补货申请提交人禁止自批驳回", http_status=403)
        try:
            res = reject_apply(
                {"status": row.status}, approve_user=actor.user_id, now=_now_utc(), reject_reason=req.reason
            )
        except FlowError as exc:
            raise M7Error(exc.code, exc.message, http_status=422)
        row.status = res["status"]
        row.approve_user = res["approve_user"]
        row.approve_at = res["approve_at"]
        row.reject_reason = res["reject_reason"]
        await write_audit_event(
            session,
            org_id=org_id,
            sku=row.sku,
            module="M6",
            action="REPLENISH_APPLY_REJECTED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 驳回补货申请 {apply_id}：{req.reason}",
            trace_id=trace_id,
        )
        await session.commit()
        return {"apply_id": apply_id, "status": row.status}

    async def list_pos(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(
                select(M6PurchaseOrder).where(M6PurchaseOrder.org_id == org_id).order_by(M6PurchaseOrder.created_at.desc())
            )
        ).all()
        return [
            {
                "po_id": r.po_id,
                "apply_id": r.apply_id,
                "sku": r.sku,
                "route_code": r.route_code,
                "order_qty": r.order_qty,
                "receive_qty": r.receive_qty,
                "defect_qty": r.defect_qty,
                "status": r.status,
                "status_label": STATUS_LABELS.get(r.status, r.status),
                "expect_arrive": r.expect_arrive.isoformat() if r.expect_arrive else None,
                "cancel_reason": r.cancel_reason,
            }
            for r in rows
        ]

    async def ship_po(self, session: AsyncSession, org_id: str, po_id: str, actor: ActorContext, trace_id: str) -> dict:
        po = await session.scalar(
            select(M6PurchaseOrder).where(M6PurchaseOrder.org_id == org_id, M6PurchaseOrder.po_id == po_id)
        )
        if not po:
            raise M7Error("M7-4041", f"未找到采购单: {po_id}", http_status=404)
        try:
            res = mark_shipping({"status": po.status})
        except FlowError as exc:
            raise M7Error(exc.code, exc.message, http_status=422)
        po.status = res["status"]
        await write_audit_event(
            session,
            org_id=org_id,
            sku=po.sku,
            module="M6",
            action="PO_SHIPPED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 将采购单 {po_id} 标记为运输中",
            trace_id=trace_id,
        )
        await session.commit()
        return {"po_id": po_id, "status": po.status}

    async def receive_po(
        self, session: AsyncSession, org_id: str, po_id: str, req: PoReceiveReq, actor: ActorContext, trace_id: str
    ) -> dict:
        po = await session.scalar(
            select(M6PurchaseOrder).where(M6PurchaseOrder.org_id == org_id, M6PurchaseOrder.po_id == po_id)
        )
        if not po:
            raise M7Error("M7-4041", f"未找到采购单: {po_id}", http_status=404)
        try:
            out = receive_goods(
                {"status": po.status, "order_qty": po.order_qty, "receive_qty": po.receive_qty, "defect_qty": po.defect_qty},
                receive_qty=req.receive_qty,
                defect_qty=req.defect_qty,
                now=_now_utc(),
            )
        except FlowError as exc:
            raise M7Error(exc.code, exc.message, http_status=422)
        po_upd = out["purchase_order"]
        po.status = po_upd["status"]
        po.receive_qty = po_upd["receive_qty"]
        po.defect_qty = po_upd["defect_qty"]
        po.actual_arrive = po_upd["actual_arrive"]

        # Update warehouse stock: good units move from in_transit -> on_hand
        good_units = max(0, req.receive_qty - req.defect_qty)
        inv_row = await session.scalar(
            select(M0Inventory).where(M0Inventory.org_id == org_id, M0Inventory.sku == po.sku)
        )
        if inv_row:
            inv_row.on_hand += good_units
            inv_row.in_transit = max(0, inv_row.in_transit - req.receive_qty)

        if out["fully_received"]:
            app_row = await session.scalar(
                select(M6ReplenishApply).where(M6ReplenishApply.org_id == org_id, M6ReplenishApply.apply_id == po.apply_id)
            )
            if app_row and app_row.status == "approved":
                closed = close_apply({"status": app_row.status, "approve_at": app_row.approve_at}, now=_now_utc())
                app_row.status = closed["status"]

        await write_audit_event(
            session,
            org_id=org_id,
            sku=po.sku,
            module="M6",
            action="PO_RECEIVED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 对采购单 {po_id} 质检收货 {req.receive_qty} 件（不良 {req.defect_qty} 件），状态：{po.status}",
            trace_id=trace_id,
        )
        await session.commit()
        return {"po_id": po_id, "status": po.status, "receive_qty": po.receive_qty, "remaining_qty": out["remaining_qty"]}

    async def cancel_po(
        self, session: AsyncSession, org_id: str, po_id: str, req: PoCancelReq, actor: ActorContext, trace_id: str
    ) -> dict:
        po = await session.scalar(
            select(M6PurchaseOrder).where(M6PurchaseOrder.org_id == org_id, M6PurchaseOrder.po_id == po_id)
        )
        if not po:
            raise M7Error("M7-4041", f"未找到采购单: {po_id}", http_status=404)
        remaining = max(0, po.order_qty - po.receive_qty)
        try:
            res = cancel_purchase_order({"status": po.status}, cancel_user=actor.user_id, now=_now_utc(), reason=req.reason)
        except FlowError as exc:
            raise M7Error(exc.code, exc.message, http_status=422)
        po.status = res["status"]
        po.cancel_reason = res["cancel_reason"]
        inv_row = await session.scalar(
            select(M0Inventory).where(M0Inventory.org_id == org_id, M0Inventory.sku == po.sku)
        )
        if inv_row:
            inv_row.in_transit = max(0, inv_row.in_transit - remaining)
        await write_audit_event(
            session,
            org_id=org_id,
            sku=po.sku,
            module="M6",
            action="PO_CANCELLED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 取消采购单 {po_id}：{req.reason}",
            trace_id=trace_id,
        )
        await session.commit()
        return {"po_id": po_id, "status": po.status}
