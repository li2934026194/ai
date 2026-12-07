from datetime import datetime, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0FxRate, M0Order, M0Product, M0Shop, M0SyncBatch
from app.modules.m0_catalog.schemas import ProductCreateReq, ShopCreateReq


class CatalogService:
    async def list_shops(self, session: AsyncSession, org_id: str, actor: ActorContext | None = None) -> list[dict]:
        rows = (
            await session.scalars(select(M0Shop).where(M0Shop.org_id == org_id).order_by(M0Shop.shop_code))
        ).all()
        if actor and actor.allowed_shop_ids:
            allowed = set(actor.allowed_shop_ids)
            rows = [r for r in rows if r.shop_id in allowed or r.shop_code in allowed]
        batches = (
            await session.scalars(
                select(M0SyncBatch).where(M0SyncBatch.org_id == org_id).order_by(M0SyncBatch.created_at.desc())
            )
        ).all()
        latest_batch: dict[str, M0SyncBatch] = {}
        for b in batches:
            if b.shop_id not in latest_batch:
                latest_batch[b.shop_id] = b
        return [
            {
                "shop_id": r.shop_id,
                "shop_code": r.shop_code,
                "name": r.name,
                "platform": r.platform,
                "currency": r.currency,
                "credential_mask": r.credential_mask,
                "is_mock": r.is_mock,
                "status": r.status,
                "last_sync_at": r.last_sync_at.isoformat() if r.last_sync_at else "",
                "last_batch": {
                    "batch_id": latest_batch[r.shop_id].batch_id,
                    "added_count": latest_batch[r.shop_id].added_count,
                    "dedup_count": latest_batch[r.shop_id].dedup_count,
                    "error_count": latest_batch[r.shop_id].error_count,
                    "missing_dates": latest_batch[r.shop_id].missing_dates_json,
                    "status": latest_batch[r.shop_id].status,
                }
                if r.shop_id in latest_batch
                else None,
            }
            for r in rows
        ]

    async def create_shop(
        self, session: AsyncSession, org_id: str, req: ShopCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        existing = await session.scalar(
            select(M0Shop).where(M0Shop.org_id == org_id, M0Shop.shop_code == req.shop_code)
        )
        if existing:
            raise M7Error("M7-4091", f"店铺代码已存在: {req.shop_code}", http_status=409)
        shop_id = f"shop_{uuid.uuid4().hex[:10]}"
        shop = M0Shop(
            shop_id=shop_id,
            org_id=org_id,
            shop_code=req.shop_code,
            name=req.name,
            platform=req.platform,
            currency=req.currency,
            credential_mask=req.credential_mask,
            is_mock=req.is_mock,
            status="CONNECTED",
        )
        session.add(shop)
        await write_audit_event(
            session,
            org_id=org_id,
            module="M0",
            action="SHOP_CONNECTED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 连接了店铺 {req.name}（{req.platform}，{'演示隔离' if req.is_mock else '实盘'}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"shop_id": shop_id, "shop_code": req.shop_code, "status": "CONNECTED"}

    async def sync_shop(
        self, session: AsyncSession, org_id: str, shop_id: str, actor: ActorContext, trace_id: str
    ) -> dict:
        shop = await session.scalar(select(M0Shop).where(M0Shop.org_id == org_id, M0Shop.shop_id == shop_id))
        if not shop:
            raise M7Error("M7-4041", f"未找到店铺: {shop_id}", http_status=404)
        batch_id = f"bat_{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc)
        if shop.status != "CONNECTED":
            missing_dates = [now.date().isoformat()]
            batch = M0SyncBatch(
                batch_id=batch_id,
                org_id=org_id,
                shop_id=shop_id,
                added_count=0,
                dedup_count=0,
                error_count=1,
                missing_dates_json=missing_dates,
                status="AUTH_FAILED",
                triggered_by=actor.user_id,
            )
            session.add(batch)
            await write_audit_event(
                session,
                org_id=org_id,
                module="M0",
                action="SHOP_SYNC_FAILED",
                actor_id=actor.user_id,
                actor_role=actor.role,
                ok=False,
                sentence_zh=f"{actor.display_name} 触发店铺 {shop.shop_code} 同步失败（授权状态={shop.status}，缺失日期保留未填零）",
                trace_id=trace_id,
            )
            await session.commit()
            return {"batch_id": batch_id, "status": "AUTH_FAILED", "missing_dates": missing_dates}

        shop.last_sync_at = now
        existing_orders = (
            await session.scalars(select(M0Order.order_id).where(M0Order.org_id == org_id, M0Order.shop_id == shop_id))
        ).all()
        batch = M0SyncBatch(
            batch_id=batch_id,
            org_id=org_id,
            shop_id=shop_id,
            added_count=0,
            dedup_count=len(existing_orders),
            error_count=0,
            missing_dates_json=[],
            status="SUCCESS",
            triggered_by=actor.user_id,
        )
        session.add(batch)
        await write_audit_event(
            session,
            org_id=org_id,
            module="M0",
            action="SHOP_SYNCED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 同步店铺 {shop.shop_code} 完成（新增 0 单，去重跳过 {len(existing_orders)} 单）",
            trace_id=trace_id,
        )
        await session.commit()
        return {
            "batch_id": batch_id,
            "status": "SUCCESS",
            "added_count": 0,
            "dedup_count": len(existing_orders),
            "error_count": 0,
            "missing_dates": [],
        }

    async def list_products(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(select(M0Product).where(M0Product.org_id == org_id).order_by(M0Product.sku))
        ).all()
        return [
            {
                "product_id": r.product_id,
                "sku": r.sku,
                "name": r.name,
                "category": r.category,
                "category_label_zh": r.category_label_zh,
                "platform": r.platform,
                "brand_name": r.brand_name,
                "sale_price_usd": r.sale_price_usd,
                "strike_price_usd": r.strike_price_usd,
                "unit_cost_usd": r.unit_cost_usd,
                "moq": r.moq,
                "pack_size": r.pack_size,
                "lead_time_days": r.lead_time_days,
                "origin": r.origin,
                "approver": r.approver,
                "decision_reason": r.decision_reason,
                "image_url": r.image_url,
                "specs": r.specs_json or {},
                "selling_points": r.selling_points_json or [],
                "data_source": r.data_source,
                "source_reference": r.source_reference,
            }
            for r in rows
        ]

    async def upsert_product(
        self, session: AsyncSession, org_id: str, req: ProductCreateReq, actor: ActorContext, trace_id: str
    ) -> dict:
        existing = await session.scalar(
            select(M0Product).where(M0Product.org_id == org_id, M0Product.sku == req.sku)
        )
        if existing:
            existing.name = req.name
            existing.category = req.category
            existing.category_label_zh = req.category_label_zh
            existing.platform = req.platform
            existing.brand_name = req.brand_name
            existing.sale_price_usd = req.sale_price_usd
            existing.strike_price_usd = req.strike_price_usd
            existing.unit_cost_usd = req.unit_cost_usd
            existing.moq = req.moq
            existing.pack_size = req.pack_size
            existing.lead_time_days = req.lead_time_days
            existing.specs_json = req.specs
            existing.selling_points_json = req.selling_points
            existing.data_source = req.data_source
            existing.source_reference = req.source_reference
            pid = existing.product_id
        else:
            pid = f"prd_{uuid.uuid4().hex[:10]}"
            session.add(
                M0Product(
                    product_id=pid,
                    org_id=org_id,
                    sku=req.sku,
                    name=req.name,
                    category=req.category,
                    category_label_zh=req.category_label_zh,
                    platform=req.platform,
                    brand_name=req.brand_name,
                    sale_price_usd=req.sale_price_usd,
                    strike_price_usd=req.strike_price_usd,
                    unit_cost_usd=req.unit_cost_usd,
                    moq=req.moq,
                    pack_size=req.pack_size,
                    lead_time_days=req.lead_time_days,
                    specs_json=req.specs,
                    selling_points_json=req.selling_points,
                    data_source=req.data_source,
                    source_reference=req.source_reference,
                )
            )
        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            module="M0",
            action="PRODUCT_SAVED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 维护了商品主档 {req.sku}（{req.name}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"product_id": pid, "sku": req.sku}

    async def list_fx_rates(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(select(M0FxRate).where(M0FxRate.org_id == org_id).order_by(M0FxRate.currency))
        ).all()
        return [
            {
                "rate_id": r.rate_id,
                "currency": r.currency,
                "rate_to_usd": r.rate_to_usd,
                "rate_source": r.rate_source,
            }
            for r in rows
        ]
