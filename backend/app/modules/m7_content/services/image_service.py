from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.core.storage import FileStorage
from app.modules.m7_content.domain.media_bytes import read_media
from app.modules.m7_content.domain.iptc_handler import IptcMetadataHandler
from app.modules.m7_content.models import (
    M7GenerationAsset,
    M7GenerationMedia,
    M7WorkflowRegistry,
)
from app.modules.m7_content.repository import M7Repository
from app.modules.m7_content.schemas import (
    IMAGE_SLOTS,
    IptcVerifyReq,
)


def _slot_response(org_id: str, asset: M7GenerationAsset, media: M7GenerationMedia) -> dict:
    return {
        "asset_id": asset.asset_id,
        "media_id": media.media_id,
        "asset_slot": asset.asset_slot,
        "slot_idx": int(asset.asset_slot.split("_")[1]),
        "version": asset.version,
        "is_selected": asset.is_selected,
        "mime_type": media.mime_type,
        "file_size": media.file_size,
        "sha256": media.sha256,
        "width": media.width,
        "height": media.height,
        "ai_person_flag": media.ai_person_flag,
        "iptc_verified": media.iptc_verified,
        "iptc_tags_json": media.iptc_tags_json,
        "media_url": f"/api/v1/orgs/{org_id}/m7/media/{media.media_id}",
        "content_json": asset.content_json,
    }


class ImageService:
    def __init__(self) -> None:
        self.iptc = IptcMetadataHandler()

    async def get_engines_status(self, session: AsyncSession, org_id: str) -> dict:
        settings = get_settings()
        workflows = {
            purpose: await session.scalar(
                select(M7WorkflowRegistry.workflow_id)
                .where(
                    M7WorkflowRegistry.org_id == org_id,
                    M7WorkflowRegistry.purpose == purpose,
                    M7WorkflowRegistry.status == "PUBLISHED",
                )
                .order_by(M7WorkflowRegistry.created_at.desc())
                .limit(1)
            )
            for purpose in ("MAIN_IMAGE", "IMAGE_EDIT", "SHORT_VIDEO", "VIDEO_SEGMENT")
        }
        endpoint_configured = bool(settings.COMFYUI_BASE_URL.strip()) or settings.comfy_cloud_enabled
        return {
            "org_id": org_id,
            "video_segment_mode": settings.M7_VIDEO_SEGMENT_MODE,
            "engines": [
                {
                    "id": "catalogue_copy",
                    "name": "商品事实五组文案",
                    "configured": True,
                    "mode": "deterministic",
                },
                {
                    "id": "comfyui_images",
                    "name": "ComfyUI 图片",
                    "configured": endpoint_configured,
                    "workflow_published": bool(workflows["MAIN_IMAGE"]),
                    "mode": (
                        "configured_unverified"
                        if endpoint_configured and workflows["MAIN_IMAGE"]
                        else "unconfigured"
                    ),
                },
                {
                    "id": "comfyui_video",
                    "name": "ComfyUI 视频",
                    "configured": endpoint_configured,
                    "workflow_published": bool(workflows["SHORT_VIDEO"]),
                    "mode": (
                        "configured_unverified"
                        if endpoint_configured and workflows["SHORT_VIDEO"]
                        else "unconfigured"
                    ),
                },
                {
                    "id": "comfyui_image_edit",
                    "name": "ComfyUI 图片重绘/精修",
                    "configured": endpoint_configured,
                    "workflow_published": bool(workflows["IMAGE_EDIT"]),
                    "mode": (
                        "configured_unverified"
                        if endpoint_configured and workflows["IMAGE_EDIT"]
                        else "unconfigured"
                    ),
                },
                {
                    "id": "comfyui_video_segment",
                    "name": "ComfyUI 分镜重做与本机拼接",
                    "configured": endpoint_configured,
                    "workflow_published": bool(workflows["VIDEO_SEGMENT"]),
                    "mode": (
                        "configured_unverified"
                        if endpoint_configured and workflows["VIDEO_SEGMENT"]
                        else "unconfigured"
                    ),
                },
            ],
        }

    async def verify_or_repair_iptc(
        self,
        session: AsyncSession,
        *,
        org_id: str,
        req: IptcVerifyReq,
        actor: ActorContext,
        trace_id: str,
    ) -> dict:
        repo = M7Repository(session)
        selected = await repo.list_selected_assets(org_id, req.sku, req.platform)
        target_slots = (
            [f"img_{req.slot_idx}"] if req.slot_idx is not None else list(IMAGE_SLOTS)
        )
        img_assets = [a for a in selected if a.asset_slot in target_slots]
        if not img_assets:
            raise M7Error("M7-4041", f"未找到 {req.sku} 已选套图资产", http_status=404)

        media_map = await repo.list_media_for_assets(org_id, [a.asset_id for a in img_assets])
        storage = FileStorage()
        results: list[dict] = []

        for a in sorted(img_assets, key=lambda x: x.asset_slot):
            m = media_map.get(a.asset_id)
            if not m:
                continue
            raw = read_media(m, storage)
            if req.mode == "simulate_strip":
                import io
                from PIL import Image
                with Image.open(io.BytesIO(raw)) as im:
                    out = io.BytesIO()
                    im.convert("RGB").save(out, format="PNG")
                    raw = out.getvalue()
            elif req.mode == "rewrite":
                raw = self.iptc.embed_tags(raw, ai_person_flag=m.ai_person_flag)
            from app.modules.m7_content.domain.media_bytes import validate_media
            m.mime_type, m.file_size, m.sha256 = validate_media(raw, kind="IMAGE")
            m.file_data = raw
            ok, tags = self.iptc.verify_bytes(raw, ai_person_flag=m.ai_person_flag)
            m.iptc_verified = ok
            m.iptc_tags_json = tags

            results.append(
                {
                    "asset_slot": a.asset_slot,
                    "media_id": m.media_id,
                    "ai_person_flag": m.ai_person_flag,
                    "iptc_verified": m.iptc_verified,
                    "iptc_tags_json": m.iptc_tags_json,
                }
            )

        all_ok = all(r["iptc_verified"] for r in results)
        if req.mode == "simulate_strip" or not all_ok:
            await repo.invalidate_active_approvals(org_id, req.sku, req.platform, "IPTC_METADATA_MISSING")

        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            action=f"IPTC_{req.mode.upper()}",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=all_ok,
            sentence_zh=f"{actor.display_name} 对 {req.sku} 执行了磁盘 IPTC/XMP {req.mode} 操作，核验结果：{'全部通过' if all_ok else '存在缺失待修复'}",
            payload={"results": results},
            trace_id=trace_id,
        )
        await session.commit()
        return {"all_verified": all_ok, "items": results}
