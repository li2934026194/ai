import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0Product
from app.modules.m2_m3_bi.models import M2AdCampaign, M3CompetitorWatch
from app.modules.m2_m3_bi.schemas import AdAdjustReq, AdCreateReq, CompetitorCreateReq, CompetitorUpdateReq


class CampaignMonitoringService:
    async def list_ads(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (await session.scalars(select(M2AdCampaign).where(M2AdCampaign.org_id == org_id))).all()
        return [
            {
                "campaign_id": r.campaign_id,
                "sku": r.sku,
                "platform": r.platform,
                "campaign_name": r.campaign_name,
                "daily_budget_usd": r.daily_budget_usd,
                "spend_7d_usd": r.spend_7d_usd,
                "sales_7d_usd": r.sales_7d_usd,
                "acos": r.acos,
                "roas": r.roas,
                "status": r.status,
                "high_acos_alert": r.acos > 0.30,
            }
            for r in rows
        ]

    async def create_ad(
        self, session: AsyncSession, org_id: str, req: AdCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        cid = f"ad_{uuid.uuid4().hex[:8]}"
        sku_norm = req.sku.strip().upper()
        session.add(
            M2AdCampaign(
                campaign_id=cid,
                org_id=org_id,
                sku=sku_norm,
                platform=req.platform,
                campaign_name=req.campaign_name.strip(),
                daily_budget_usd=req.daily_budget_usd,
                spend_7d_usd=0.0,
                sales_7d_usd=0.0,
                acos=0.0,
                roas=0.0,
                status="ACTIVE",
            )
        )
        await write_audit_event(
            session,
            org_id=org_id,
            sku=sku_norm,
            module="M2",
            action="AD_CAMPAIGN_CREATED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 新建广告计划 {req.campaign_name}（日预算 ${req.daily_budget_usd}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"campaign_id": cid, "sku": sku_norm, "status": "ACTIVE"}

    async def adjust_ad(
        self, session: AsyncSession, org_id: str, campaign_id: str, req: AdAdjustReq, actor: ActorContext, trace_id: str
    ) -> dict:
        row = await session.scalar(
            select(M2AdCampaign).where(M2AdCampaign.org_id == org_id, M2AdCampaign.campaign_id == campaign_id)
        )
        if not row:
            raise M7Error("M7-4041", f"未找到广告计划: {campaign_id}", http_status=404)
        row.daily_budget_usd = req.daily_budget_usd
        row.status = req.status
        await write_audit_event(
            session,
            org_id=org_id,
            sku=row.sku,
            module="M2",
            action="AD_BUDGET_ADJUSTED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 调整广告 {row.campaign_name} 日预算为 ${req.daily_budget_usd}（{req.status}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"campaign_id": campaign_id, "daily_budget_usd": row.daily_budget_usd, "status": row.status}

    async def list_competitors(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (await session.scalars(select(M3CompetitorWatch).where(M3CompetitorWatch.org_id == org_id))).all()
        prods = (await session.scalars(select(M0Product).where(M0Product.org_id == org_id))).all()
        price_map = {p.sku: float(p.sale_price_usd) for p in prods}
        return [
            {
                "watch_id": r.watch_id,
                "sku": r.sku,
                "our_price_usd": price_map.get(r.sku),
                "price_diff_usd": round(r.price_usd - price_map[r.sku], 2) if r.sku in price_map else None,
                "competitor_brand": r.competitor_brand,
                "asin_or_ref": r.asin_or_ref,
                "price_usd": r.price_usd,
                "rating": r.rating,
                "review_count": r.review_count,
                "bsr_rank": r.bsr_rank,
                "sentiment_score": r.sentiment_score,
                "negative_topics": r.negative_topics_json or [],
                "last_alert": r.last_alert,
            }
            for r in rows
        ]

    async def create_competitor(
        self, session: AsyncSession, org_id: str, req: CompetitorCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        wid = f"cmp_{uuid.uuid4().hex[:8]}"
        sku_norm = req.sku.strip().upper()
        session.add(
            M3CompetitorWatch(
                watch_id=wid,
                org_id=org_id,
                sku=sku_norm,
                competitor_brand=req.competitor_brand,
                asin_or_ref=req.asin_or_ref,
                price_usd=req.price_usd,
                rating=req.rating,
                review_count=85,
                bsr_rank=req.bsr_rank,
                sentiment_score=0.84,
                negative_topics_json=["包装盒略软", "线长待优化"],
                last_alert="新增竞品监控项",
            )
        )
        await write_audit_event(
            session,
            org_id=org_id,
            sku=sku_norm,
            module="M3",
            action="COMPETITOR_ADDED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 新增竞品监控 {req.competitor_brand}（{req.asin_or_ref}）对标 {sku_norm}",
            trace_id=trace_id,
        )
        await session.commit()
        return {"watch_id": wid}

    async def update_competitor(
        self,
        session: AsyncSession,
        org_id: str,
        watch_id: str,
        req: CompetitorUpdateReq,
        actor: ActorContext,
        trace_id: str,
    ) -> dict:
        row = await session.scalar(
            select(M3CompetitorWatch).where(M3CompetitorWatch.org_id == org_id, M3CompetitorWatch.watch_id == watch_id)
        )
        if not row:
            raise M7Error("M7-4041", f"未找到竞品监控记录: {watch_id}", http_status=404)
        price_delta = round(req.price_usd - row.price_usd, 2)
        row.price_usd = req.price_usd
        row.rating = req.rating
        row.bsr_rank = req.bsr_rank
        if req.negative_topics:
            row.negative_topics_json = req.negative_topics
        if price_delta < 0:
            row.last_alert = f"竞品降价 ${abs(price_delta):.2f} 至 ${req.price_usd:.2f}"
        await write_audit_event(
            session,
            org_id=org_id,
            sku=row.sku,
            module="M3",
            action="COMPETITOR_UPDATED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 更新竞品 {row.competitor_brand}（售价 ${req.price_usd}，BSR #{req.bsr_rank}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"watch_id": watch_id, "last_alert": row.last_alert}
