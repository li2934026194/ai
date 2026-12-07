from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.m2_m3_bi.models import M2AdCampaign, M3CompetitorWatch


async def seed_m2_m3_bi_data(session: AsyncSession, org_id: str) -> None:
    # 7. M2 广告与 M3 竞品监控
    ad_seeds = [
        ("ad_00704", "SKU-00704", "Amazon Sponsored", "SP-SKU00704-Exact", 65.0, 390.0, 1950.0, 0.20, 5.0, "ACTIVE"),
        ("ad_bag108", "BAG-108", "TikTok Shop Ads", "TT-Video-BAG108", 45.0, 260.0, 1120.0, 0.23, 4.3, "ACTIVE"),
    ]
    for aid, sku, plat, cname, bud, sp, sl, acos, roas, st in ad_seeds:
        full_aid = f"{aid}_{org_id}"
        if not await session.get(M2AdCampaign, full_aid):
            session.add(
                M2AdCampaign(
                    campaign_id=full_aid,
                    org_id=org_id,
                    sku=sku,
                    platform=plat,
                    campaign_name=cname,
                    daily_budget_usd=bud,
                    spend_7d_usd=sp,
                    sales_7d_usd=sl,
                    acos=acos,
                    roas=roas,
                    status=st,
                )
            )

    cmp_seeds = [
        ("cmp_00704", "SKU-00704", "Bonsenkitchen Mini", "B09XYZ1234", 29.99, 4.4, 842, 310, 0.79, ["发热丝易氧化", "不支持湿抽"], "竞品降价 $2 促销"),
        ("cmp_bag108", "BAG-108", "Tomtoc Slim 18L", "B08ABC5678", 35.99, 4.6, 1290, 185, 0.87, ["肩带调节扣偏紧"], "BSR 排名上升 15 位"),
    ]
    for wid, sku, brand, asin, pr, rt, rc, bsr, sent, topics, alert in cmp_seeds:
        full_wid = f"{wid}_{org_id}"
        if not await session.get(M3CompetitorWatch, full_wid):
            session.add(
                M3CompetitorWatch(
                    watch_id=full_wid,
                    org_id=org_id,
                    sku=sku,
                    competitor_brand=brand,
                    asin_or_ref=asin,
                    price_usd=pr,
                    rating=rt,
                    review_count=rc,
                    bsr_rank=bsr,
                    sentiment_score=sent,
                    negative_topics_json=topics,
                    last_alert=alert,
                )
            )

