"""Import reviewed Amazon public facts, never overwrite existing records.

Run from backend: python -m scripts.import_public_m7_products
"""
import asyncio
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.modules.m0_catalog.models import M0Product

PRODUCTS = [
    ("B01M4NOUMB", "Lamicall", "银色桌面手机支架", "3c_accessories", {
        "model": "A-Stand 02", "color": "银色", "material": "铝（卖点称铝合金）",
        "dimensions_cm": "7.6 × 7.6 × 10.2", "screen_size": "4–8英寸",
        "device_thickness_max_mm": "14", "usage_note": "大于6英寸手机建议横放"},
        ["可调观看角度", "橡胶垫设计"], None),
    ("B01IJ5A2UA", "Amazon Basics", "黑色多角度可折叠支架", "3c_accessories", {
        "model": "L6LSH002-CS-R", "color": "黑色", "material": "锌合金",
        "screen_size": "4–10英寸", "weight_oz": "6.7", "load_limit_lb_seller_claim": "11",
        "package_contents": "仅支架本体，不含展示设备", "warranty_seller_claim": "页面列出1年，条件待查"},
        ["侧边按钮调节观看角度", "可拆卸橡胶垫", "可折叠平放"], None),
    ("B014VBI5MS", "Amazon Essentials", "灰色中号旅行收纳包四件套", "bags_travel", {
        "model": "NB25060-M-Gray", "color": "灰色", "material": "聚酯纤维",
        "set_quantity": "4", "each_dimensions_in": "13.75 × 9.75 × 3",
        "each_dimensions_cm_page": "34.9 × 24.8 × 7.6",
        "brand_note": "原Amazon Basics，页面正文说明现为Amazon Essentials",
        "care_seller_claim": "可机洗"},
        ["双拉链头", "网眼顶面", "织带手柄"], "https://m.media-amazon.com/images/I/71XfhZTioHL._AC_SX450_.jpg"),
    ("B09CGLMQD1", "Samhita", "金合欢木带把手矩形托盘", "kitchen_appliance", {
        "model": "KC459", "color": "咖啡色", "material": "金合欢木",
        "dimensions_cm": "38.1 × 25.4 × 4.1", "weight_kg": "0.96", "quantity": "1",
        "load_limit_kg_seller_claim": "3", "care": "湿布擦拭并擦干；不可用洗碗机清洗；定期涂油养护"},
        ["带把手矩形托盘", "用于上菜和桌面收纳"], "https://m.media-amazon.com/images/I/61-I-EZJCSL._AC_SX679_.jpg"),
    ("B01DN8TCEU", "Amazon Basics", "黑色经典横线精装笔记本", "office_stationery", {
        "color": "黑色", "page_count": "240页，不等于240张", "dimensions_in": "5 × 8.25",
        "binding": "精装", "ruling": "横线",
        "review_note": "相邻对比表涉及其他变体；纸张克重、封面材质未确认"},
        ["弹性封口", "横线内页"], "https://m.media-amazon.com/images/I/71XH9F-CN+L._SY342_.jpg"),
]

async def import_products(session, org_id="org_demo"):
    added, skipped = [], []
    for asin, brand, name, category, specs, points, image in PRODUCTS:
        sku = f"AMZ-{asin}"
        existing = await session.scalar(select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == sku))
        if existing:
            skipped.append(sku)
            continue
        product = M0Product(product_id=f"public_{org_id}_{asin}", org_id=org_id, sku=sku,
            name=name, brand_name=brand, category=category,
            category_label_zh={"3c_accessories": "3C配件", "bags_travel": "旅行收纳",
                "kitchen_appliance": "家居用品", "office_stationery": "办公文具"}[category],
            platform="amazon_us", origin="PUBLIC_REFERENCE", approver="",
            decision_reason="公开商品资料，仅供内容创作测试；未经实物验证，不是自营经营事实",
            data_source="OPEN_PUBLIC", source_reference=f"https://www.amazon.com/dp/{asin}",
            sale_price_usd=None, unit_cost_usd=None, image_url=image,
            specs_json={**specs, "asin": asin, "source_observed_date": "2026-12-03",
                "verification_scope": "Amazon页面商家声明，非实测"}, selling_points_json=points)
        # These supply parameters are irrelevant to public-reference goods; no inventory is created.
        session.add(product)
        added.append(sku)
    await session.commit()
    return {"added": added, "skipped": skipped}

async def main():
    async with AsyncSessionLocal() as session:
        print(await import_products(session))

if __name__ == "__main__":
    asyncio.run(main())
