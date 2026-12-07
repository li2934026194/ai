import html
import uuid
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.product_catalog_contract import ProductCatalogContract
from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.exceptions import M7Error
from app.core.storage import FileStorage
from app.modules.m7_content.domain.media_bytes import read_media
from app.modules.m7_content.models import (
    M7GenerationAsset,
    M7GenerationJob,
    M7GenerationMedia,
)
from app.modules.m7_content.repository import M7Repository
from app.modules.m7_content.schemas import (
    AplusGenerateReq,
    VideoSegmentEditReq,
)


class VideoAplusService:
    def __init__(self) -> None:
        self.catalog = ProductCatalogContract()

    async def edit_segment(
        self,
        session: AsyncSession,
        *,
        org_id: str,
        seg_idx: int,
        req: VideoSegmentEditReq,
        actor: ActorContext,
        trace_id: str,
    ) -> dict:
        if seg_idx < 0 or seg_idx > 2:
            raise M7Error("M7-4001", f"分镜索引越界: {seg_idx}（必须为 0..2）", http_status=400)
        repo = M7Repository(session)
        selected = await repo.list_selected_assets(org_id, req.sku, req.platform)
        vid_asset = next((a for a in selected if a.asset_slot == "vid_15s"), None)
        if not vid_asset:
            raise M7Error("M7-4041", f"{req.sku} 尚未生成 15s 短视频资产", http_status=404)
        if vid_asset.version != req.version:
            raise M7Error("M7-4091", f"视频分镜版本冲突（当前 v{vid_asset.version}）", http_status=409)

        content = dict(vid_asset.content_json or {})
        segs = [dict(s) for s in (content.get("segments") or [])]
        if seg_idx >= len(segs):
            raise M7Error("M7-4001", f"分镜 {seg_idx} 不存在", http_status=400)

        target = segs[seg_idx]
        if req.slot_idx is not None:
            target["slot_idx"] = req.slot_idx
        if req.motion is not None:
            target["motion"] = req.motion
        if req.sub_en is not None:
            target["sub_en"] = req.sub_en
        if req.sub_cn is not None:
            target["sub_cn"] = req.sub_cn

        content["segments"] = segs
        vid_asset.content_json = content
        vid_asset.edit_status = "MANUALLY_EDITED"
        vid_asset.version += 1
        vid_asset.last_edited_by = actor.user_id
        inv = await repo.invalidate_active_approvals(org_id, req.sku, req.platform, "VIDEO_SEG_EDITED")

        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            action="VIDEO_SEGMENT_EDITED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 修改了 {req.sku} 短视频第 {seg_idx + 1} 段分镜配置（v{vid_asset.version}）",
            payload={"seg_idx": seg_idx, "invalidated_approvals": inv},
            trace_id=trace_id,
        )
        await session.commit()
        return {"asset_id": vid_asset.asset_id, "version": vid_asset.version, "segments": segs}

    async def generate_aplus(
        self,
        session: AsyncSession,
        *,
        org_id: str,
        req: AplusGenerateReq,
        actor: ActorContext,
        idempotency_key: str,
        trace_id: str,
    ) -> dict:
        repo = M7Repository(session)
        request_data = req.model_dump()
        existing = await repo.get_job_by_idempotency(org_id, idempotency_key)
        if existing:
            if existing.job_type != "APLUS" or existing.sku != req.sku or existing.params_json.get("request") != request_data:
                raise M7Error("M7-4091", "幂等键已用于不同请求", http_status=409)
            existing_asset = await session.scalar(
                select(M7GenerationAsset).where(
                    M7GenerationAsset.org_id == org_id,
                    M7GenerationAsset.job_id == existing.job_id,
                    M7GenerationAsset.asset_slot == "aplus_page",
                )
            )
            if existing_asset:
                return {"asset_id": existing_asset.asset_id, "job_id": existing.job_id, **(existing_asset.content_json or {})}
            raise M7Error("M7-4091", "A+ 任务记录不完整，请更换幂等键重试", http_status=409)
        product = await self.catalog.aget_product(session, org_id, req.sku)
        if not product:
            raise M7Error("M7-4041", f"未找到 SKU: {req.sku}", http_status=404)
        if product.data_source not in {"INTERNAL", "OPEN_PUBLIC"} or not product.source_reference:
            raise M7Error("M7-4221", "商品来源待核实，禁止组装正式商品详情", http_status=422)

        selected = await repo.list_selected_assets(org_id, req.sku, req.platform)
        by_slot = {a.asset_slot: a for a in selected}
        missing_copy = [slot for slot in ("copy_title", "copy_bullets", "copy_desc") if slot not in by_slot]
        if missing_copy:
            raise M7Error("M7-4221", f"请先采纳 M7-1 文案：{', '.join(missing_copy)}", http_status=422)
        title_content = by_slot["copy_title"].content_json or {}
        bullets_content = by_slot["copy_bullets"].content_json or {}
        desc_content = by_slot["copy_desc"].content_json or {}
        title_txt = str(title_content.get("text", "")).strip()
        bullets = bullets_content.get("bullets")
        if not isinstance(bullets, list):
            bullets = str(bullets_content.get("text", "")).splitlines()
        bullets_txt = "\n".join(str(line).strip() for line in bullets if str(line).strip())
        desc_txt = str(desc_content.get("text", "")).strip()
        if not title_txt or not bullets_txt or not desc_txt:
            raise M7Error("M7-4221", "已采纳的标题、五点描述和商品详情不能为空", http_status=422)

        img_assets = [by_slot.get(f"img_{i}") for i in range(5)]
        if any(asset is None for asset in img_assets):
            raise M7Error("M7-4221", "A+ 组装需要完整的 1+4 图片套图", http_status=422)
        media_map = await repo.list_media_for_assets(org_id, [asset.asset_id for asset in img_assets])
        storage = FileStorage()
        slot_urls: list[str] = []
        for asset in img_assets:
            media = media_map.get(asset.asset_id)
            if not media or media.media_kind != "IMAGE":
                raise M7Error("M7-4241", f"素材 {asset.asset_slot} 缺少有效图片媒体", http_status=424)
            read_media(media, storage)
            slot_urls.append(f"/api/v1/orgs/{org_id}/m7/media/{media.media_id}")

        # XSS 实体转义
        safe_name = html.escape(product.name)
        safe_sku = html.escape(product.sku)
        safe_brand = html.escape(product.brand_name)
        safe_plat = html.escape(req.platform.upper())
        safe_title = html.escape(title_txt)
        safe_desc = html.escape(desc_txt)
        safe_theme = html.escape(req.theme)
        safe_bullets_li = "".join(
            f"<li><span class=\"aplus-dot\">✓</span><span>{html.escape(line.strip())}</span></li>"
            for line in bullets_txt.splitlines()
            if line.strip()
        )
        safe_specs_tr = "".join(
            f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>"
            for k, v in product.specs.items()
        )
        gallery_titles = ["Product Image 01", "Product Image 02", "Product Image 03", "Product Image 04"]
        safe_gallery_cards = "".join(
            f'<div class="aplus-gal-card">'
            f'<img src="{html.escape(slot_urls[idx])}" alt="{safe_name} - {gallery_titles[idx - 1]}" />'
            f'<div class="aplus-gal-cap"><strong>0{idx}</strong> {gallery_titles[idx - 1]}</div>'
            f'</div>'
            for idx in range(1, 5)
        )
        safe_hero_img = html.escape(slot_urls[0])
        safe_story_img = html.escape(slot_urls[1])
        aplus_html = (
            f'<section class="m7-aplus-page" data-theme="{safe_theme}">'
            f'<header class="aplus-hero">'
            f'<div class="aplus-hero-copy">'
            f'<div class="aplus-brand-tag">{safe_brand} · {safe_plat} A+ Brand Story</div>'
            f'<h2>{safe_title}</h2>'
            f'<p class="aplus-sub">{safe_name} · SKU: {safe_sku}</p>'
            f'</div>'
            f'<div class="aplus-hero-media"><img src="{safe_hero_img}" alt="{safe_name}" /></div>'
            f'</header>'
            f'<div class="aplus-story">'
            f'<div class="aplus-story-media"><img src="{safe_story_img}" alt="{safe_name} Feature" /></div>'
            f'<div class="aplus-story-body">'
            f'<h3>Why Choose {safe_brand}</h3>'
            f'<p>{safe_desc}</p>'
            f'<ul class="aplus-bullets">{safe_bullets_li}</ul>'
            f'</div>'
            f'</div>'
            f'<div class="aplus-gallery-wrap">'
            f'<div class="aplus-sec-hdr">Product Highlights &amp; Detail Gallery (M7-2 1+4 套图联动)</div>'
            f'<div class="aplus-gallery">{safe_gallery_cards}</div>'
            f'</div>'
            f'<div class="aplus-specs-wrap">'
            f'<div class="aplus-sec-hdr">Verified Technical Specifications (M0-2 实标参数)</div>'
            f'<table class="aplus-specs"><tbody>{safe_specs_tr}</tbody></table>'
            f'</div>'
            f'</section>'
        )

        job_id = f"job_{uuid.uuid4().hex[:14]}"
        job = M7GenerationJob(
            job_id=job_id,
            org_id=org_id,
            sku=req.sku,
            job_type="APLUS",
            platform=req.platform,
            workflow_id=None,
            workflow_version="1.0.0",
            idempotency_key=idempotency_key,
            status="SUCCEEDED",
            progress=100,
            params_json={"request": request_data},
            created_by=actor.user_id,
        )
        session.add(job)
        await session.flush()

        previous_versions = list((await session.scalars(select(M7GenerationAsset.version).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == req.sku,
            M7GenerationAsset.platform == req.platform,
            M7GenerationAsset.asset_slot == "aplus_page",
            M7GenerationAsset.deleted_at.is_(None),
        ))).all())
        next_version = max(previous_versions, default=0) + 1
        await session.execute(
            update(M7GenerationAsset)
            .where(
                M7GenerationAsset.org_id == org_id,
                M7GenerationAsset.sku == req.sku,
                M7GenerationAsset.platform == req.platform,
                M7GenerationAsset.asset_slot == "aplus_page",
                M7GenerationAsset.is_selected.is_(True),
                M7GenerationAsset.deleted_at.is_(None),
            )
            .values(is_selected=False)
        )
        asset_id = f"ast_{uuid.uuid4().hex[:14]}"
        content_payload = {
            "theme": req.theme,
            "html": aplus_html,
            "modules": [
                {"title": "品牌主视觉 Banner", "summary": title_txt},
                {"title": "核心卖点解析", "summary": bullets_txt[:220]},
                {"title": "M0-2 实标参数对比表", "specs": product.specs},
            ],
        }
        asset = M7GenerationAsset(
            asset_id=asset_id,
            org_id=org_id,
            sku=req.sku,
            job_id=job_id,
            asset_slot="aplus_page",
            platform=req.platform,
            lang="en-US",
            variant_idx=0,
            version=next_version,
            is_selected=True,
            edit_status="AI_GENERATED",
            content_json=content_payload,
            orig_content_json=content_payload,
            scan_result_json={},
            last_edited_by=actor.user_id,
        )
        session.add(asset)
        inv = await repo.invalidate_active_approvals(org_id, req.sku, req.platform, "APLUS_GENERATED")
        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            action="APLUS_ASSEMBLED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 组装完成了 {req.sku}（{req.platform}）的 A+ 图文详情长页",
            payload={"asset_id": asset_id, "invalidated_approvals": inv},
            trace_id=trace_id,
        )
        await session.commit()
        return {"asset_id": asset_id, "job_id": job_id, **content_payload}
