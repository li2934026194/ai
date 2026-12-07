from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.m4_selection.models import M4Candidate


async def seed_m4_selection_data(session: AsyncSession, org_id: str) -> None:
    # 8. M4 选品候选池
    cand_seeds = [
        ("cand_704", "SKU-00704", "无线真空迷你封口机", "kitchen_appliance", "1688 趋势选品", 26.9, 38.5, 16.0, 0.34, {"demand": 88, "competition": 78, "margin": 85, "supply": 86, "compliance": 82}, 84, "APPROVED", "usr_operator", "陈主管", "毛利率健康且专利检索通过"),
        ("cand_812", "LED-812", "磁吸感应橱柜灯条", "3c_accessories", "TikTok 爆款池", 24.9, 28.0, 14.0, 0.41, {"demand": 86, "competition": 72, "margin": 90, "supply": 84, "compliance": 80}, 82, "PENDING_APPROVAL", "usr_operator", None, None),
        ("cand_905", "PET-905", "智能恒温宠物饮水机", "kitchen_appliance", "Amazon Movers", 39.9, 64.0, 26.0, 0.29, {"demand": 79, "competition": 68, "margin": 74, "supply": 76, "compliance": 75}, 74, "DISCOVERED", None, None, None),
    ]
    for cid, sku, cname, cat, src, pr, cost, ship, mg, sc, tot, st, sub, app, dnote in cand_seeds:
        full_cid = f"{cid}_{org_id}"
        if not await session.get(M4Candidate, full_cid):
            session.add(
                M4Candidate(
                    candidate_id=full_cid,
                    org_id=org_id,
                    sku=sku,
                    name=cname,
                    category=cat,
                    source_channel=src,
                    target_price_usd=pr,
                    est_cost_rmb=cost,
                    est_shipping_rmb=ship,
                    est_margin_pct=mg,
                    scores_json=sc,
                    total_score=tot,
                    operator_note="已完成 1688 样品核价与竞品差评分析",
                    status=st,
                    submitter_id=sub,
                    approver_id=app,
                    decision_note=dnote,
                )
            )

