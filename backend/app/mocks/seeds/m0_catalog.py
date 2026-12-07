from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.m0_catalog.models import (
    M0CostRequest,
    M0FxRate,
    M0Inventory,
    M0Order,
    M0Product,
    M0Shop,
    M0SupplierQuote,
)

from ..catalogs import get_mock_products


async def seed_m0_catalog_data(session: AsyncSession, org_id: str) -> list[dict]:
    today = date.today()
    # 5. M0 店铺授权、商品主档、仓储库存、订单、1688 报价、成本审批
    shop_seeds = [
        ("shop_amz_us", "AMZ-US-01", "Amazon US Flagship", "amazon_us", "USD", "CONNECTED", False, "****4821"),
        ("shop_tt_us", "TT-US-01", "TikTok Shop CrossPilot US", "tiktok_us", "USD", "CONNECTED", False, "****9013"),
        ("shop_shp_th", "SHP-TH-01", "Shopee Thailand Sandbox (演示)", "shopee_th", "THB", "CONNECTED", True, "****7710"),
    ]
    for sid, scode, sname, plat, curr, st, is_mk, mask in shop_seeds:
        full_sid = f"{sid}_{org_id}"
        if not await session.get(M0Shop, full_sid):
            session.add(
                M0Shop(
                    shop_id=full_sid,
                    org_id=org_id,
                    shop_code=scode,
                    name=sname,
                    platform=plat,
                    currency=curr,
                    credential_mask=mask,
                    is_mock=is_mk,
                    status=st,
                )
            )

    fx_seeds = [
        ("USD", 1.0, "基准记账币种"),
        ("RMB", 0.1389, "固定参考汇率 (1 USD = 7.20 RMB)"),
        ("THB", 0.029, "参考汇率 (1 USD ≈ 34.48 THB)"),
        ("GBP", 1.27, "参考汇率 (1 GBP = 1.27 USD)"),
        ("EUR", 1.08, "参考汇率 (1 EUR = 1.08 USD)"),
        ("SGD", 0.75, "参考汇率 (1 SGD = 0.75 USD)"),
    ]
    for curr, rate, src in fx_seeds:
        rid = f"fx_{org_id}_{curr}"
        if not await session.get(M0FxRate, rid):
            session.add(
                M0FxRate(
                    rate_id=rid,
                    org_id=org_id,
                    currency=curr,
                    rate_to_usd=rate,
                    rate_source=src,
                )
            )

    prod_meta = {
        "SKU-00704": (38.5, 60, 20, 48, 180, 120, 28.0),
        "BAG-108": (46.0, 80, 20, 42, 240, 80, 22.0),
        "FAN-203": (31.0, 100, 20, 38, 110, 100, 19.5),
        "COS-052": (24.0, 120, 30, 42, 160, 0, 16.0),
        "MNT-405": (29.0, 60, 20, 36, 210, 60, 15.0),
    }
    sales_profiles = []
    for mp in get_mock_products(org_id):
        pid = f"prod_{org_id}_{mp.sku}"
        cost_rmb, moq, pack, lead_total, oh, it, base_daily = prod_meta.get(
            mp.sku, (35.0, 60, 20, 40, 150, 0, 12.0)
        )
        sales_profiles.append(
            {
                "sku": mp.sku,
                "sale_price_usd": float(mp.sale_price_usd or 24.9),
                "on_hand": oh,
                "base_daily": base_daily,
            }
        )
        if not await session.get(M0Product, pid):
            session.add(
                M0Product(
                    product_id=pid,
                    org_id=org_id,
                    sku=mp.sku,
                    name=mp.name,
                    category=mp.category,
                    category_label_zh=mp.category_label_zh,
                    platform=mp.platform,
                    brand_name=mp.brand_name,
                    sale_price_usd=mp.sale_price_usd or 24.9,
                    strike_price_usd=mp.strike_price_usd,
                    unit_cost_usd=round(cost_rmb / 7.2, 2),
                    moq=moq,
                    pack_size=pack,
                    lead_time_days=lead_total,
                    origin=mp.origin,
                    approver=mp.approver,
                    decision_reason=mp.decision_reason,
                    specs_json=mp.specs,
                    selling_points_json=mp.selling_points,
                )
            )
        inv_id = f"inv_{org_id}_{mp.sku}"
        if not await session.get(M0Inventory, inv_id):
            session.add(
                M0Inventory(
                    inv_id=inv_id,
                    org_id=org_id,
                    warehouse_code="FBA-ONT8",
                    sku=mp.sku,
                    on_hand=oh,
                    in_transit=it,
                    reserved=12,
                )
            )


    order_seeds = [
        ("ord_1001", "shop_amz_us", "SKU-00704", 42, 1129.8, "DELIVERED", 14, False),
        ("ord_1002", "shop_tt_us", "BAG-108", 35, 1046.5, "SHIPPED", 5, False),
        ("ord_1003", "shop_amz_us", "FAN-203", 58, 1073.0, "DELIVERED", 9, False),
        ("ord_1004", "shop_amz_us", "COS-052", 28, 641.2, "PAID", 2, False),
        ("ord_1005", "shop_amz_us", "MNT-405", 64, 1273.6, "DELIVERED", 7, False),
        ("ord_mock_01", "shop_shp_th", "SKU-00704", 10, 269.0, "DEMO_PAID", 1, True),
    ]
    for oid, shid, sku, qty, rev, st, days_ago, is_mk in order_seeds:
        full_oid = f"{oid}_{org_id}"
        if not await session.get(M0Order, full_oid):
            session.add(
                M0Order(
                    order_id=full_oid,
                    org_id=org_id,
                    shop_id=f"{shid}_{org_id}",
                    sku=sku,
                    order_date=(today - timedelta(days=days_ago)).isoformat(),
                    qty=qty,
                    revenue_usd=rev,
                    is_mock=is_mk,
                    status=st,
                )
            )

    quote_seeds = [
        ("qt_00704", "SKU-00704", "深圳科创新品智造厂", 38.5, 60, 12, "1688 模拟比价：https://detail.1688.com/offer/704001.html"),
        ("qt_bag108", "BAG-108", "义乌轻行箱包实业", 46.0, 80, 10, "1688 模拟比价：https://detail.1688.com/offer/108002.html"),
    ]
    for qid, sku, sup, pr, moq, ld, note in quote_seeds:
        full_qid = f"{qid}_{org_id}"
        if not await session.get(M0SupplierQuote, full_qid):
            session.add(
                M0SupplierQuote(
                    quote_id=full_qid,
                    org_id=org_id,
                    sku=sku,
                    supplier_name=sup,
                    unit_price_rmb=pr,
                    moq=moq,
                    lead_time_days=ld,
                    is_simulated=True,
                    note=note,
                )
            )

    cost_req_id = f"creq_00704_{org_id}"
    if not await session.get(M0CostRequest, cost_req_id):
        session.add(
            M0CostRequest(
                req_id=cost_req_id,
                org_id=org_id,
                sku="SKU-00704",
                old_cost_usd=5.55,
                new_cost_usd=5.35,
                reason="1688 年度阶梯议价降本 3.75%",
                status="PENDING",
                proposer_id="usr_purchasing",
            )
        )
    return sales_profiles
