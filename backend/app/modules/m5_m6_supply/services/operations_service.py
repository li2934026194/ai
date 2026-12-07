from datetime import date
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0Product

from ..models import M5SalesHistory, M6AlertEvent, M6PurchaseOrder, M6WeeklyReview
from ..schemas import SalesHistoryCsvReq, WeeklyReviewCreateReq
from .forecast_service import ForecastAndInventoryService
from .replenishment_service import ReplenishmentWorkflowService


class SupplyOperationsService:
    def __init__(
        self,
        forecast_service: ForecastAndInventoryService,
        replenishment_service: ReplenishmentWorkflowService,
    ) -> None:
        self.forecast_service = forecast_service
        self.replenishment_service = replenishment_service

    async def list_alerts(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(
                select(M6AlertEvent).where(M6AlertEvent.org_id == org_id).order_by(M6AlertEvent.created_at.desc())
            )
        ).all()
        return [
            {
                "alert_id": r.alert_id,
                "sku": r.sku,
                "severity": r.severity,
                "alert_type": r.alert_type,
                "message": r.message,
                "status": r.status,
                "ack_by": r.ack_by,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]

    async def ack_alert(self, session: AsyncSession, org_id: str, alert_id: str, actor: ActorContext, trace_id: str) -> dict:
        row = await session.scalar(
            select(M6AlertEvent).where(M6AlertEvent.org_id == org_id, M6AlertEvent.alert_id == alert_id)
        )
        if not row:
            raise M7Error("M7-4041", f"未找到告警事件: {alert_id}", http_status=404)
        row.status = "ACKED"
        row.ack_by = actor.user_id
        await write_audit_event(
            session,
            org_id=org_id,
            sku=row.sku,
            module="M6",
            action="ALERT_ACKED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 确认处理告警 {alert_id}（{row.sku}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"alert_id": alert_id, "status": "ACKED"}

    async def list_weekly_reviews(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(
                select(M6WeeklyReview).where(M6WeeklyReview.org_id == org_id).order_by(M6WeeklyReview.created_at.desc())
            )
        ).all()
        return [
            {
                "review_id": r.review_id,
                "week_label": r.week_label,
                "summary_text": r.summary_text,
                "metrics": r.metrics_json or {},
                "is_mock": r.is_mock,
                "created_by": r.created_by,
            }
            for r in rows
        ]

    async def create_weekly_review(
        self, session: AsyncSession, org_id: str, req: WeeklyReviewCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        rid = f"rev_{uuid.uuid4().hex[:8]}"
        pos = await self.replenishment_service.list_pos(session, org_id)
        alerts = await self.list_alerts(session, org_id)
        metrics = {
            "total_pos": len(pos),
            "fully_received": sum(1 for p in pos if p["status"] == "fully_received"),
            "open_alerts": sum(1 for a in alerts if a["status"] == "OPEN"),
        }
        session.add(
            M6WeeklyReview(
                review_id=rid,
                org_id=org_id,
                week_label=req.week_label,
                summary_text=req.summary_text,
                metrics_json=metrics,
                is_mock=False,
                created_by=actor.user_id,
            )
        )
        await write_audit_event(
            session,
            org_id=org_id,
            module="M6",
            action="WEEKLY_REVIEW_CREATED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 生成供应链周度复盘归档 {req.week_label}",
            trace_id=trace_id,
        )
        await session.commit()
        return {"review_id": rid, "metrics": metrics}

    async def import_sales_csv(
        self, session: AsyncSession, org_id: str, req: SalesHistoryCsvReq, actor: ActorContext, trace_id: str
    ) -> dict:
        import csv
        import io

        fn_low = (req.filename or "").lower()
        if any(k in fn_low for k in ("mock", "demo", "演示", "测试")):
            raise M7Error("M7-4221", f"文件名「{req.filename}」含演示/测试字样，禁止导入实盘销量历史", http_status=422)

        reader = csv.DictReader(io.StringIO(req.csv_text.strip()))
        imported = 0
        errors: list[dict] = []
        for idx, row in enumerate(reader, start=2):
            sku = (row.get("sku") or "").strip().upper()
            d_str = (row.get("sales_date") or row.get("date") or "").strip()
            if not sku or not d_str:
                errors.append({"line": idx, "message": "缺少 sku 或 sales_date"})
                continue
            try:
                s_date = date.fromisoformat(d_str)
                qty = float(row.get("qty_raw") or row.get("qty") or 0)
                eod = float(row.get("on_hand_eod") or 0)
                rev = float(row.get("revenue_usd") or 0)
            except (TypeError, ValueError):
                errors.append({"line": idx, "message": f"{sku} {d_str} 日期或数值非法"})
                continue
            if qty < 0 or eod < 0:
                errors.append({"line": idx, "message": f"{sku} {d_str} 销量或库存不能为负"})
                continue

            existing = await session.scalar(
                select(M5SalesHistory).where(
                    M5SalesHistory.org_id == org_id,
                    M5SalesHistory.sku == sku,
                    M5SalesHistory.sales_date == s_date,
                )
            )
            if existing:
                existing.qty_raw = qty
                existing.on_hand_eod = eod
                existing.revenue_usd = rev
            else:
                session.add(
                    M5SalesHistory(
                        org_id=org_id,
                        sku=sku,
                        sales_date=s_date,
                        qty_raw=qty,
                        on_hand_eod=eod,
                        revenue_usd=rev,
                    )
                )
            imported += 1

        await write_audit_event(
            session,
            org_id=org_id,
            module="M5",
            action="SALES_HISTORY_IMPORTED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 导入 {imported} 条日度销量与期末库存流水",
            trace_id=trace_id,
        )
        await session.commit()
        return {"imported": imported, "errors": errors}

    async def scan_alerts(self, session: AsyncSession, org_id: str, actor: ActorContext, trace_id: str) -> dict:
        created = 0
        prods = (await session.scalars(select(M0Product).where(M0Product.org_id == org_id))).all()
        open_alerts = (
            await session.scalars(
                select(M6AlertEvent).where(M6AlertEvent.org_id == org_id, M6AlertEvent.status == "OPEN")
            )
        ).all()
        open_keys = {(a.sku, a.alert_type) for a in open_alerts}

        for p in prods:
            try:
                fc = await self.forecast_service.get_forecast_and_suggestion(session, org_id, p.sku)
                fwd = (fc.get("suggestion", {}).get("inputs_json") or {}).get("stockout_forward") or {}
                if (fwd.get("zero_days") or 0) > 0 and (p.sku, "STOCKOUT_RISK") not in open_keys:
                    session.add(
                        M6AlertEvent(
                            alert_id=f"alt_{uuid.uuid4().hex[:8]}",
                            org_id=org_id,
                            sku=p.sku,
                            severity="HIGH",
                            alert_type="STOCKOUT_RISK",
                            message=f"未来 90 天预计断货 {fwd.get('zero_days')} 天（首次见底：{fwd.get('first_zero_date')}），建议按 ROP={fc['suggestion']['rop']} 及时补货",
                            status="OPEN",
                        )
                    )
                    open_keys.add((p.sku, "STOCKOUT_RISK"))
                    created += 1
            except M7Error:
                continue

        today = date.today()
        open_pos = (
            await session.scalars(
                select(M6PurchaseOrder).where(
                    M6PurchaseOrder.org_id == org_id,
                    M6PurchaseOrder.status.in_(["created", "shipping", "partial_received"]),
                )
            )
        ).all()
        for po in open_pos:
            if po.expect_arrive and po.expect_arrive < today and (po.sku, "PO_OVERDUE") not in open_keys:
                session.add(
                    M6AlertEvent(
                        alert_id=f"alt_{uuid.uuid4().hex[:8]}",
                        org_id=org_id,
                        sku=po.sku,
                        severity="HIGH",
                        alert_type="PO_OVERDUE",
                        message=f"采购单 {po.po_id} 已逾期（预计到货 {po.expect_arrive}，未收 {po.order_qty - po.receive_qty} 件）",
                        status="OPEN",
                    )
                )
                open_keys.add((po.sku, "PO_OVERDUE"))
                created += 1

        await write_audit_event(
            session,
            org_id=org_id,
            module="M6",
            action="ALERTS_SCANNED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 执行全盘断货与逾期 PO 巡检，新增 {created} 条预警",
            trace_id=trace_id,
        )
        await session.commit()
        return {"created": created}
