from datetime import date, timedelta
import math

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.m5_m6_supply.models import (
    M5SalesHistory,
    M6AlertEvent,
    M6PurchaseOrder,
    M6ReplenishApply,
    M6WeeklyReview,
)


async def seed_m5_sales_history(
    session: AsyncSession, org_id: str, sales_profiles: list[dict]
) -> None:
    today = date.today()
    for profile in sales_profiles:
        sku = profile["sku"]
        existing_hist = await session.scalar(
            select(M5SalesHistory)
            .where(M5SalesHistory.org_id == org_id, M5SalesHistory.sku == sku)
            .limit(1)
        )
        if existing_hist:
            continue

        for offset in range(90, 0, -1):
            sales_date = today - timedelta(days=offset)
            wave = 1.0 + 0.25 * math.sin(offset / 6.0) + (0.12 if sales_date.weekday() >= 5 else 0.0)
            is_stockout = sku == "SKU-00704" and offset in (22, 21, 20)
            quantity = 0.0 if is_stockout else round(max(1.0, profile["base_daily"] * wave), 1)
            ending_inventory = (
                0.0 if is_stockout else float(max(20, profile["on_hand"] - (offset % 15) * 4))
            )
            session.add(
                M5SalesHistory(
                    org_id=org_id,
                    sku=sku,
                    sales_date=sales_date,
                    qty_raw=quantity,
                    on_hand_eod=ending_inventory,
                    revenue_usd=round(quantity * profile["sale_price_usd"], 2),
                )
            )


async def seed_m6_supply_data(session: AsyncSession, org_id: str) -> None:
    today = date.today()
    # 9. M6 补货申请、采购单、告警与周复盘
    ap_id = f"ap_seed1_{org_id}"
    if not await session.get(M6ReplenishApply, ap_id):
        session.add(
            M6ReplenishApply(
                apply_id=ap_id,
                org_id=org_id,
                sku="FAN-203",
                route_code="sea",
                objective_mode="profit",
                qty_suggest=500,
                qty_propose=500,
                est_amount_rmb=15500.0,
                status="pending_approve",
                submit_user="usr_operator",
            )
        )

    po_id = f"po_seed1_{org_id}"
    if not await session.get(M6PurchaseOrder, po_id):
        session.add(
            M6PurchaseOrder(
                po_id=po_id,
                org_id=org_id,
                apply_id=f"ap_prev_{org_id}",
                sku="SKU-00704",
                route_code="air",
                order_qty=120,
                receive_qty=0,
                defect_qty=0,
                status="shipping",
                expect_arrive=today + timedelta(days=5),
            )
        )

    alt_id = f"alt_seed1_{org_id}"
    if not await session.get(M6AlertEvent, alt_id):
        session.add(
            M6AlertEvent(
                alert_id=alt_id,
                org_id=org_id,
                sku="FAN-203",
                severity="HIGH",
                alert_type="STOCKOUT_RISK",
                message="FAN-203 当前在手 110 件，按日均 19.5 件预计 5.6 天触及断货警戒线，建议审批补货。",
                status="OPEN",
            )
        )

    rev_id = f"rev_seed1_{org_id}"
    if not await session.get(M6WeeklyReview, rev_id):
        session.add(
            M6WeeklyReview(
                review_id=rev_id,
                org_id=org_id,
                week_label="2026-W46",
                summary_text="本周 SKU-00704 空运补货 120 件已发出；FAN-203 旺季销量环比 +18%，已发起 500 件海运补货申请。",
                metrics_json={"total_pos": 1, "fully_received": 0, "open_alerts": 1},
                is_mock=True,
                created_by="usr_supervisor",
            )
        )

