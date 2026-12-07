from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0Inventory, M0Product

from ..domain import InventoryParams
from ..domain.backtest import backtest
from ..domain.demand import calibrate_demand
from ..domain.inventory import build_suggestion
from ..domain.models import MODELS
from ..domain.routes import build_route_plan, with_objective, with_route
from ..models import M5SalesHistory, M6PurchaseOrder
from ..schemas import SkuSupplyParamsReq, WhatIfSandboxReq


class ForecastAndInventoryService:
    async def _load_sku_context(self, session: AsyncSession, org_id: str, sku: str):
        prod = await session.scalar(
            select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == sku)
        )
        if not prod:
            raise M7Error("M7-4041", f"未找到 SKU 主档: {sku}", http_status=404)
        inv_row = await session.scalar(
            select(M0Inventory).where(
                M0Inventory.org_id == org_id, M0Inventory.sku == sku
            )
        )
        on_hand = float(inv_row.on_hand if inv_row else 0)
        in_transit = float(inv_row.in_transit if inv_row else 0)

        hist_rows = (
            await session.scalars(
                select(M5SalesHistory)
                .where(M5SalesHistory.org_id == org_id, M5SalesHistory.sku == sku)
                .order_by(M5SalesHistory.sales_date.asc())
            )
        ).all()
        if not hist_rows:
            raise M7Error("M5-1003", f"SKU {sku} 暂无销量历史记录", http_status=422)

        daily_records = [
            {"sku": sku, "date": r.sales_date, "qty_raw": float(r.qty_raw)} for r in hist_rows
        ]
        inv_records = [
            {"sku": sku, "date": r.sales_date, "on_hand": float(r.on_hand_eod)} for r in hist_rows
        ]
        series = calibrate_demand(daily_records, inv_records, sku=sku, min_history=30)

        inv_params = InventoryParams(
            unit_cost=round(float(prod.unit_cost_usd) * 7.2, 2) if prod.unit_cost_usd else None,
            price=round(float(prod.sale_price_usd) * 7.2, 2) if prod.sale_price_usd else None,
            moq=max(int(prod.moq or 60), 1),
            pack_size=max(int(prod.pack_size or 20), 1),
            lead_prod=max(int(prod.lead_time_days or 12) - 9, 4),
            lead_transit=max(int(prod.lead_time_days or 21), 10),
            lead_customs=5,
            lead_inbound=3,
            review_period=15,
        )

        # Open PO inbound batches
        open_pos = (
            await session.scalars(
                select(M6PurchaseOrder).where(
                    M6PurchaseOrder.org_id == org_id,
                    M6PurchaseOrder.sku == sku,
                    M6PurchaseOrder.status.in_(["created", "shipping", "partial_received"]),
                )
            )
        ).all()
        inbound_batches = [
            (po.expect_arrive or date.today(), max(0, po.order_qty - po.receive_qty))
            for po in open_pos
        ]
        return prod, series, inv_params, on_hand, in_transit, inbound_batches, hist_rows

    async def get_forecast_and_suggestion(
        self,
        session: AsyncSession,
        org_id: str,
        sku: str,
        route_code: str | None = None,
        objective_mode: str | None = None,
    ) -> dict:
        prod, series, inv_params, on_hand, in_transit, inbound_batches, hist_rows = (
            await self._load_sku_context(session, org_id, sku)
        )
        bt = backtest(series, MODELS)
        effective_inv = inv_params
        if route_code:
            effective_inv = with_route(effective_inv, route_code)
        if objective_mode:
            effective_inv = with_objective(effective_inv, objective_mode)

        sug = build_suggestion(
            series, effective_inv, on_hand=on_hand, in_transit=in_transit, inbound_batches=inbound_batches
        )
        mu_daily = float(sug.inputs_json.get("mu_daily", 0.0))
        sigma_daily = float(sug.inputs_json.get("sigma_daily", 0.0))
        plan = build_route_plan(
            mu_daily=max(mu_daily, 0.1),
            sigma_daily=sigma_daily,
            lead_time=effective_inv.lead_time,
            review_period=effective_inv.review_period,
            on_hand=on_hand,
            in_transit=in_transit,
            base_qty=max(sug.qty, effective_inv.moq),
            moq=effective_inv.moq,
            pack_size=effective_inv.pack_size,
            unit_cost=effective_inv.unit_cost,
        )

        per_model = {
            name: {
                "wape": round(m.wape, 4) if m.wape is not None else None,
                "bias": round(m.bias, 4) if m.bias is not None else None,
                "mae": round(m.mae, 4) if m.mae is not None else None,
                "n_obs": m.n_obs,
            }
            for name, m in bt.per_model.items()
        }

        tail_series = [
            {
                "date": str(d),
                "qty_raw": float(hist_rows[idx].qty_raw),
                "qty_calibrated": q,
                "is_stockout": bool(so),
                "on_hand_eod": float(hist_rows[idx].on_hand_eod),
            }
            for idx, (d, q, so) in enumerate(zip(series.dates, series.qty, series.is_stockout))
        ][-45:]

        return {
            "sku": sku,
            "product_name": prod.name,
            "best_model": bt.best,
            "warning": series.warning,
            "per_model": per_model,
            "series_tail": tail_series,
            "suggestion": {
                "sku": sug.sku,
                "qty": sug.qty,
                "amount": sug.amount,
                "service_level": round(sug.service_level, 4),
                "raw_service_level": round(sug.raw_service_level, 4) if sug.raw_service_level is not None else None,
                "service_level_source": sug.service_level_source,
                "z": round(sug.z, 4),
                "sigma_lt": round(sug.sigma_lt, 4),
                "ss": round(sug.ss, 2),
                "rop": round(sug.rop, 2),
                "target_s": round(sug.target_s, 2),
                "on_hand": sug.on_hand,
                "in_transit": sug.in_transit,
                "stockout_date": sug.stockout_date.isoformat() if sug.stockout_date else None,
                "zero_days": sug.zero_days,
                "lost_amount": sug.lost_amount,
                "reason": sug.reason,
                "inputs_json": sug.inputs_json,
            },
            "route_plan": plan,
        }

    async def run_whatif_sandbox(self, session: AsyncSession, org_id: str, req: WhatIfSandboxReq) -> dict:
        prod, series, inv_params, on_hand, in_transit, inbound_batches, _ = (
            await self._load_sku_context(session, org_id, req.sku)
        )
        if req.demand_multiplier != 1.0:
            series.qty = [None if q is None else round(q * req.demand_multiplier, 2) for q in series.qty]
        eff = with_route(inv_params, req.route_code)
        eff = with_objective(eff, req.objective_mode)
        if req.lead_prod_override is not None:
            eff.lead_prod = req.lead_prod_override
        if req.review_period_override is not None:
            eff.review_period = req.review_period_override
        if req.service_level_override is not None:
            eff.service_level = req.service_level_override

        sug = build_suggestion(
            series, eff, on_hand=on_hand, in_transit=in_transit, inbound_batches=inbound_batches
        )
        return {
            "sku": req.sku,
            "product_name": prod.name,
            "route_code": req.route_code,
            "objective_mode": req.objective_mode,
            "lead_time_total": eff.lead_time,
            "review_period": eff.review_period,
            "service_level": round(sug.service_level, 4),
            "ss": round(sug.ss, 2),
            "rop": round(sug.rop, 2),
            "target_s": round(sug.target_s, 2),
            "qty_suggest": sug.qty,
            "amount_rmb": sug.amount,
            "stockout_forward": sug.inputs_json.get("stockout_forward"),
        }

    async def update_sku_supply_params(
        self, session: AsyncSession, org_id: str, sku: str, req: SkuSupplyParamsReq, actor: ActorContext, trace_id: str
    ) -> dict:
        sku_norm = sku.strip().upper()
        prod = await session.scalar(select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == sku_norm))
        if not prod:
            raise M7Error("M7-4041", f"未找到 SKU 主档: {sku_norm}", http_status=404)
        prod.moq = req.moq
        prod.pack_size = req.pack_size
        prod.lead_time_days = req.lead_time_days
        await write_audit_event(
            session,
            org_id=org_id,
            sku=sku_norm,
            module="M5",
            action="SKU_SUPPLY_PARAMS_UPDATED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 调整 {sku_norm} 补货参数（MOQ={req.moq}，整箱={req.pack_size}，交期={req.lead_time_days}天）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"sku": sku_norm, "moq": prod.moq, "pack_size": prod.pack_size, "lead_time_days": prod.lead_time_days}
