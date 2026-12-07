"""Persistent ComfyUI tasks shared by image batches and short videos."""
import io
import json
import hashlib
import re
import uuid
import base64
from PIL import Image
from sqlalchemy import select, update

from app.contracts.product_catalog_contract import ProductCatalogContract
from app.core.audit import write_audit_event
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.core.storage import FileStorage
from app.modules.m7_content.adapters.comfyui_client import ComfyUIClient
from app.modules.m7_content.adapters.video_segment_mux import VideoSegmentMux
from app.modules.m7_content.domain.iptc_handler import IptcMetadataHandler
from app.modules.m7_content.domain.main_image import normalize_main_image
from app.modules.m7_content.domain.media_bytes import read_media, validate_media
from app.modules.m7_content.models import M7GenerationJob, M7GenerationAsset, M7GenerationMedia, M7WorkflowRegistry
from app.modules.m7_content.repository import M7Repository
from app.modules.m7_content.schemas import CORE_COPY_SLOTS


# 1 张主图 + 4 张细节图各有分工，避免五张图变成同一种构图。
# denoise 决定"多相信参考图"：主图要像实拍（低），场景/细节/包装要重新构图（高）。
IMAGE_SLOT_DENOISE = (0.2, 1.0, 1.0, 1.0, 1.0)

# 短视频验收区间：亚马逊详情页 10 秒以内通常说明不清，15 秒以上成本陡增，取 10–16 秒。
VIDEO_MIN_SECONDS = 10.0
VIDEO_MAX_SECONDS = 16.0
VIDEO_FPS = 24

# 把分镜里的 motion 代号翻成 LTX 能识别的镜头语言。
_MOTION_PHRASES = {
    "push_in": "the camera slowly pushes in toward the product",
    "zoom_in": "the camera slowly zooms in on the product",
    "orbit": "the camera slowly orbits around the product",
    "pan_left": "the camera slowly pans across the product",
    "pan_right": "the camera slowly pans across the product",
    "close_up": "a slow close-up drift across the product details",
    "tilt_up": "the camera slowly tilts up along the product",
}


def _video_frames(duration_sec: float) -> int:
    """LTX 要求帧数满足 (n-1) % 8 == 0，按目标时长取最近的对齐值。"""
    frames = max(9, round(duration_sec * VIDEO_FPS))
    step = round((frames - 1) / 8)
    return max(9, step * 8 + 1)
# 每张图给不同的摄影风格，避免五张只是同一张图的噪声变体。
IMAGE_SLOT_STYLES = (
    "clean studio product photography, pure white seamless background, soft even lighting",
    "warm lifestyle photography, bright living room, natural window light, shallow depth of field",
    "macro detail photography, dark moody background, dramatic side light, rich texture",
    "bright functional demonstration photo on a kitchen counter, daylight, clean composition",
    "top-down flat lay on light oak wood, soft daylight, parts neatly arranged",
)
IMAGE_SLOT_BRIEFS = (
    "Main hero image: the whole product centered on a clean white seamless background, "
    "no props, no text overlay, e-commerce main-image rules.",
    "Lifestyle scene: the product in a believable real-life setting with natural light; "
    "context props stay minimal and never replace the product.",
    "Material and detail close-up: macro shot showing texture, finish, seams and hardware; "
    "every physical feature stays identical to the reference.",
    "Function or dimension demonstration: show how the product is used or its real proportions, "
    "using only verified specifications and no invented accessories.",
    "Package and included parts: neatly arranged set showing exactly what is in the box, "
    "matching the verified bill of materials.",
)

# 合成路线：这些是"背景场景"提示词，商品由 RMBG 抠图后合成，场景里不能再出现商品。
IMAGE_SLOT_PLAN = (
    "background scene only: flat pure white background, completely empty, no studio equipment, no lights, no stands, no furniture, no shadow of equipment, just blank white space",
    "background scene only: bright living room with sofa and window light, minimal furniture, no object, no person",
    "background scene only: dark charcoal textured surface, dramatic side light, no object, no person",
    "background scene only: clean kitchen countertop by a window, daylight, no object, no person",
    "background scene only: light oak wood table top, soft daylight, no object, no person",
)
STYLE_MODIFIERS = {
    "Studio Minimalist": "clean composition, minimal props",
    "Warm Kitchen Lifestyle": "warm tone, natural light",
    "Tech Macro Detail": "sharp details, technical accuracy",
}
ANGLE_PROMPTS = {
    "45° 立体俯拍": "three-quarter top-down view",
    "正视平拍白底": "front-facing eye-level view",
    "微距特写": "extreme close-up",
}


def _product_brief(product) -> str:
    specs = product.specs or {}
    pairs = ", ".join(f"{k}={v}" for k, v in list(specs.items())[:2])
    points = "; ".join(str(p) for p in (product.selling_points or [])[:1])
    return f"Product: {product.name}, {product.brand_name}. {pairs}. {points}."[:90]


def _scaled_size(width: int, height: int, scale: float) -> tuple[int, int]:
    """Draft resolutions snap to multiples of 8, which latent models expect."""
    factor = max(0.25, min(1.0, float(scale or 1.0)))
    if factor >= 1.0:
        return width, height

    def snap(value: int) -> int:
        return max(256, int(round(value * factor / 8.0)) * 8)

    return snap(width), snap(height)


def _fit_reference_canvas(data: bytes, width: int, height: int) -> bytes:
    """Keep the product proportions while giving image-to-image the requested canvas."""
    with Image.open(io.BytesIO(data)) as source:
        source = source.convert("RGB")
        source.thumbnail((width, height), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (width, height), "white")
        canvas.paste(source, ((width - source.width) // 2, (height - source.height) // 2))
        output = io.BytesIO()
        canvas.save(output, format="PNG")
        return output.getvalue()


class VisualService:
    def __init__(self):
        self.client = ComfyUIClient()
        self.video_mux = VideoSegmentMux()

    async def upload_reference(self, session, *, org_id, req, actor, idempotency_key, trace_id):
        product = await ProductCatalogContract().aget_product(session, org_id, req.sku)
        if not product:
            raise M7Error("M7-4041", "商品不存在", http_status=404)
        if product.data_source not in {"INTERNAL", "OPEN_PUBLIC"} or not product.source_reference:
            raise M7Error("M7-4221", "商品来源待核实，禁止上传生成用参考图", http_status=422)
        try:
            data = base64.b64decode(req.image_base64, validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise M7Error("M7-4221", "参考图必须是有效的 Base64 图片", http_status=422) from exc
        if len(data) > 15 * 1024 * 1024:
            raise M7Error("M7-4131", "参考图不能超过 15 MB", http_status=413)
        mime, size, sha = validate_media(data, kind="IMAGE")
        if mime not in {"image/png", "image/jpeg", "image/webp"}:
            raise M7Error("M7-4221", "参考图仅支持 PNG、JPEG、WebP", http_status=422)

        repo = M7Repository(session)
        request_sig = {"sku": req.sku, "platform": req.platform, "sha256": sha}
        existing = await repo.get_job_by_idempotency(org_id, idempotency_key)
        if existing:
            if existing.job_type != "REFERENCE_IMAGE" or existing.params_json.get("request") != request_sig:
                raise M7Error("M7-4091", "幂等键已用于不同请求", http_status=409)
            asset = await session.scalar(
                select(M7GenerationAsset).where(
                    M7GenerationAsset.org_id == org_id,
                    M7GenerationAsset.job_id == existing.job_id,
                    M7GenerationAsset.asset_slot == "product_reference",
                )
            )
            media = await session.scalar(
                select(M7GenerationMedia).where(M7GenerationMedia.org_id == org_id,
                    M7GenerationMedia.asset_id == asset.asset_id)
            ) if asset else None
            if asset and media:
                return self.reference_result(org_id, asset, media)
            raise M7Error("M7-4091", "参考图上传任务记录不完整，请更换幂等键重试", http_status=409)

        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
        previous = list((await session.scalars(select(M7GenerationAsset).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == req.sku,
            M7GenerationAsset.platform == req.platform,
            M7GenerationAsset.asset_slot == "product_reference",
            M7GenerationAsset.deleted_at.is_(None),
        ))).all())
        version = max((asset.version for asset in previous), default=0) + 1
        job = M7GenerationJob(
            job_id=f"job_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=req.sku,
            job_type="REFERENCE_IMAGE", platform=req.platform, workflow_version="1.0.0",
            idempotency_key=idempotency_key, status="SUCCEEDED", progress=100,
            params_json={"request": request_sig}, created_by=actor.user_id,
        )
        session.add(job)
        await session.flush()
        await session.execute(update(M7GenerationAsset).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == req.sku,
            M7GenerationAsset.platform == req.platform,
            M7GenerationAsset.asset_slot == "product_reference",
            M7GenerationAsset.is_selected.is_(True),
            M7GenerationAsset.deleted_at.is_(None),
        ).values(is_selected=False))
        asset = M7GenerationAsset(
            asset_id=f"ast_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=req.sku,
            job_id=job.job_id, asset_slot="product_reference", platform=req.platform,
            lang="", version=version, is_selected=True, edit_status="MANUALLY_EDITED",
            content_json={"source": "USER_UPLOAD", "file_name": req.file_name},
            orig_content_json={"source": "USER_UPLOAD", "file_name": req.file_name},
            scan_result_json={}, last_edited_by=actor.user_id,
        )
        session.add(asset)
        await session.flush()
        media = M7GenerationMedia(
            media_id=f"med_{uuid.uuid4().hex[:14]}", org_id=org_id,
            asset_id=asset.asset_id, media_kind="IMAGE", mime_type=mime,
            file_size=size, sha256=sha, storage_key=f"db/{org_id}/{asset.asset_id}",
            file_data=data, width=width, height=height, ai_person_flag=False,
            iptc_verified=False, iptc_tags_json={},
        )
        session.add(media)
        await write_audit_event(session, org_id=org_id, sku=req.sku,
            action="PRODUCT_REFERENCE_UPLOADED", actor_id=actor.user_id,
            actor_role=actor.role, ok=True,
            sentence_zh=f"{actor.display_name} 为 {req.sku} 更新了生成参考图",
            payload={"media_id": media.media_id, "sha256": sha, "file_size": size},
            trace_id=trace_id)
        await session.commit()
        return self.reference_result(org_id, asset, media)

    @staticmethod
    def reference_result(org_id, asset, media):
        return {
            "asset_id": asset.asset_id,
            "media_id": media.media_id,
            "file_name": (asset.content_json or {}).get("file_name", ""),
            "version": asset.version,
            "mime_type": media.mime_type,
            "file_size": media.file_size,
            "media_url": f"/api/v1/orgs/{org_id}/m7/media/{media.media_id}",
        }

    async def selected_product_reference(self, session, org_id, sku, platform):
        assets = await M7Repository(session).list_selected_assets(org_id, sku, platform)
        asset = next((item for item in assets if item.asset_slot == "product_reference"), None)
        if asset:
            media = await session.scalar(select(M7GenerationMedia).where(
                M7GenerationMedia.org_id == org_id, M7GenerationMedia.asset_id == asset.asset_id))
            if media:
                return asset, media, read_media(media, FileStorage())
        # 选品阶段确定下来的商品主档图片同样是有效参考图，不必再手工上传一次。
        product = await ProductCatalogContract().aget_product(session, org_id, sku)
        data = await self._product_image_bytes(product) if product else None
        if not data:
            raise M7Error(
                "M7-4221",
                "请先上传该商品的实物参考图（商品主档里也没有可用图片）",
                http_status=422,
            )
        validate_media(data, kind="IMAGE")
        return None, None, data

    async def _persist_product_reference(self, session, *, org_id, req, data, actor, trace_id):
        """商品主档照片落库成 M7 参考图资产：以后每次生成都从数据库取，不再依赖外链。"""
        mime, size, sha = validate_media(data, kind="IMAGE")
        existing = await session.scalar(select(M7GenerationAsset).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == req.sku,
            M7GenerationAsset.platform == req.platform,
            M7GenerationAsset.asset_slot == "product_reference",
            M7GenerationAsset.is_selected.is_(True),
            M7GenerationAsset.deleted_at.is_(None),
        ))
        if existing:
            media = await session.scalar(select(M7GenerationMedia).where(
                M7GenerationMedia.org_id == org_id,
                M7GenerationMedia.asset_id == existing.asset_id,
            ))
            if media and media.sha256 == sha:
                return existing, media
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
        job = M7GenerationJob(
            job_id=f"job_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=req.sku,
            job_type="REFERENCE_IMAGE", platform=req.platform, workflow_version="1.0.0",
            idempotency_key=f"auto_ref_{sha[:24]}", status="SUCCEEDED", progress=100,
            params_json={"source": "PRODUCT_MASTER", "sha256": sha}, created_by=actor.user_id)
        session.add(job)
        await session.flush()
        previous = list((await session.scalars(select(M7GenerationAsset).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == req.sku,
            M7GenerationAsset.platform == req.platform,
            M7GenerationAsset.asset_slot == "product_reference",
            M7GenerationAsset.deleted_at.is_(None),
        ))).all())
        version = max((item.version for item in previous), default=0) + 1
        await session.execute(update(M7GenerationAsset).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == req.sku,
            M7GenerationAsset.platform == req.platform,
            M7GenerationAsset.asset_slot == "product_reference",
            M7GenerationAsset.is_selected.is_(True),
            M7GenerationAsset.deleted_at.is_(None),
        ).values(is_selected=False))
        content = {"source": "PRODUCT_MASTER", "sha256": sha, "file_name": "", "imported_from": "m0_products.image_url"}
        asset = M7GenerationAsset(
            asset_id=f"ast_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=req.sku,
            job_id=job.job_id, asset_slot="product_reference", platform=req.platform,
            lang="", version=version, is_selected=True, edit_status="AI_GENERATED",
            content_json=content, orig_content_json=content, scan_result_json={},
            last_edited_by=actor.user_id)
        media = M7GenerationMedia(
            media_id=f"med_{uuid.uuid4().hex[:14]}", org_id=org_id, asset_id=asset.asset_id,
            media_kind="IMAGE", mime_type=mime, file_size=size, sha256=sha,
            storage_key=f"db/{org_id}/{asset.asset_id}", file_data=data, width=width, height=height,
            ai_person_flag=False, iptc_verified=False, iptc_tags_json={})
        session.add(asset)
        await session.flush()
        session.add(media)
        await write_audit_event(
            session, org_id=org_id, sku=req.sku, action="PRODUCT_REFERENCE_IMPORTED",
            actor_id=actor.user_id, actor_role=actor.role, ok=True,
            sentence_zh=f"{actor.display_name} 将商品主档图片导入 M7 作为 {req.sku} 的生成参考图",
            payload={"asset_id": asset.asset_id, "sha256": sha, "file_size": size},
            trace_id=trace_id)
        await session.commit()
        return asset, media

    async def _product_image_bytes(self, product) -> bytes | None:
        url = (getattr(product, "image_url", "") or "").strip()
        if not url:
            return None
        storage = FileStorage()
        prefix = "/api/v1/product-images/"
        if url.startswith(prefix):
            key = f"product-images/{url[len(prefix):].lstrip('/')}"
            return storage.read_bytes(key) if storage.exists(key) else None
        if not url.startswith(("http://", "https://")):
            return None
        # 电商详情页给的是缩略图（Amazon 的 ._AC_SX450_ 之类），去掉尺寸段取原图，
        # 否则参考图会被多图门禁判成"低清"而生成不了 1+4 套图。
        url = re.sub(r"\._[A-Za-z0-9,_]+_\.(jpg|jpeg|png|webp)$", r".\1", url, flags=re.IGNORECASE)
        try:
            import httpx

            async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
                response = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (CrossPilot M7)"})
                response.raise_for_status()
                return response.content
        except Exception as exc:  # 外链失效时必须回退到人工上传，不能静默用错图
            raise M7Error(
                "M7-4221",
                f"商品主档图片无法读取，请先上传参考图：{exc}",
                http_status=422,
            ) from exc

    async def _submit_graphs(self, session, job, graphs):
        job.params_json = {**job.params_json, "graphs": graphs, "prompt_ids": []}
        session.add(job)
        await session.commit()
        try:
            for graph in graphs:
                prompt_id = await self.client.submit(graph)
                job.params_json = {**job.params_json, "prompt_ids": [*job.params_json["prompt_ids"], prompt_id]}
                job.engine_run_id = job.engine_run_id or prompt_id
                await session.commit()
            job.status = "RUNNING"
            job.progress = 10
            await session.commit()
        except M7Error as exc:
            job.status, job.error_code, job.error_detail = "FAILED", exc.code, exc.message
            await session.commit()
            raise
        return self.result(job)

    @staticmethod
    def _short_facts(product) -> str:
        """图片提示词只保留能塞进 77 token 的关键事实，完整规格仍留在数据库里。"""
        points = "; ".join(str(item) for item in (product.selling_points or [])[:3])
        specs = product.specs or {}
        pairs = ", ".join(f"{key}={value}" for key, value in list(specs.items())[:3])
        return "; ".join(filter(None, [points, pairs]))[:120]

    @staticmethod
    def _segment_prompt(base: str, segment) -> str:
        """LTX 的文本编码器吃不下千字商品事实；镜头运动必须写在最前面，否则几乎是静止画面。"""
        motion = _MOTION_PHRASES.get(str(segment.motion), "slow camera movement")
        return "; ".join(filter(None, [
            f"cinematic product video, {motion}",
            f"scene: {segment.title}" if segment.title else "",
            f"on-screen text: {segment.sub_en}" if segment.sub_en else "",
            "realistic materials, soft studio lighting, the product stays clearly visible",
            "no Chinese text, no text overlay, no watermark, no extra objects",
        ]))[:300]

    async def _approved_copy_text(self, session, repo, org_id, sku, platform) -> str:
        """文案先行：已采纳的五组文案要进图片提示词，图片才和卖点一致。"""
        selected = await repo.list_selected_assets(org_id, sku, platform)
        copy_by_slot = {
            asset.asset_slot: asset.content_json or {}
            for asset in selected
            if asset.asset_slot in CORE_COPY_SLOTS
        }
        title = str(copy_by_slot.get("copy_title", {}).get("text", "")).strip()
        bullets = copy_by_slot.get("copy_bullets", {}).get("bullets", [])
        if not isinstance(bullets, list):
            bullets = []
        bullets = [str(bullet).strip() for bullet in bullets if str(bullet).strip()]
        if not title and not bullets:
            return ""
        # 只带标题：SD1.5 的 77 token 预算装不下长句，标题足够把图片和卖点对齐。
        return f"Copy: {title or '; '.join(bullets[:2])}"[:110]

    async def submit(self, session, *, org_id, req, actor, idempotency_key, trace_id, video=False):
        repo = M7Repository(session)
        job_type = "COMFY_VIDEO" if video else "COMFY_IMAGES"
        existing = await repo.get_job_by_idempotency(org_id, idempotency_key)
        if existing:
            if (
                existing.job_type != job_type
                or existing.sku != req.sku
                or existing.params_json.get("request") != req.model_dump()
            ):
                raise M7Error("M7-4091", "幂等键已用于不同请求", http_status=409)
            return self.result(existing)
        if video and not get_settings().VIDEO_ENGINE_ENABLED:
            raise M7Error("M7-5031", "视频生成引擎未启用", http_status=503)
        product = await ProductCatalogContract().aget_product(session, org_id, req.sku)
        if not product:
            raise M7Error("M7-4041", "商品不存在", http_status=404)
        if product.data_source not in {"INTERNAL", "OPEN_PUBLIC"} or not product.source_reference:
            raise M7Error("M7-4221", "商品来源待核实，禁止使用演示商品生成", http_status=422)
        purpose = "SHORT_VIDEO" if video else "MAIN_IMAGE"
        if video and get_settings().M7_VIDEO_SEGMENT_MODE:
            purpose = "VIDEO_SEGMENT"
        wf = await session.scalar(select(M7WorkflowRegistry).where(M7WorkflowRegistry.org_id == org_id,
            M7WorkflowRegistry.purpose == purpose, M7WorkflowRegistry.status == "PUBLISHED")
            .order_by(M7WorkflowRegistry.created_at.desc()).limit(1))
        if not wf or wf.org_id != org_id or wf.purpose != purpose or wf.status != "PUBLISHED":
            raise M7Error("M7-4221", "请先配置并发布用途匹配的 ComfyUI 工作流", http_status=422)
        if wf.adapter_type != "COMFYUI":
            raise M7Error("M7-4221", "该工作流不是 ComfyUI 工作流，不能用于真实生成", http_status=422)
        graph = (wf.config_json or {}).get("api_graph")
        if not graph:
            label = "视频" if video else "参考图生图"
            raise M7Error("M7-4221", f"请先发布有效的{label} ComfyUI API 工作流", http_status=422)
        prompt = (
            f"Product name: {product.name}; brand: {product.brand_name}; "
            f"verified specifications: {json.dumps(product.specs, ensure_ascii=False)}; "
            f"verified selling points: {'; '.join(product.selling_points)}. "
            "Match the supplied product reference exactly. Preserve its shape, colors, controls, labels, "
            "materials, included parts, and proportions. Do not invent product features or accessories."
        )
        settings = get_settings()
        segment_mode = bool(video and settings.M7_VIDEO_SEGMENT_MODE)
        dims = {"1:1": (1024, 1024), "4:5": (896, 1120), "3:4": (768, 1024), "16:9": (1280, 720)}
        width, height = (736, 1280) if video else dims.get(getattr(req, "aspect", "1:1"), (1024, 1024))
        width, height = _scaled_size(
            width, height, settings.M7_VIDEO_SCALE if video else settings.M7_IMAGE_SCALE
        )
        image_limit = max(1, min(5, int(settings.M7_IMAGE_BATCH_COUNT or 5)))
        count = 1 if video else min(image_limit, req.image_count or image_limit)
        # 已有结果直接复用：同一商品重复点生成，不再花云端额度；命中不了的图位才补做。
        slot_order = list(range(count))
        # image_count=1 是显式「单图试跑」，语义就是重做一张，不能复用。
        reuse_allowed = not req.force and not (not video and req.image_count == 1)
        if reuse_allowed:
            selected = await repo.list_selected_assets(org_id, req.sku, req.platform)
            if not video:
                have = {a.asset_slot: a for a in selected if a.asset_slot.startswith("img_")}
                missing = [i for i in slot_order if f"img_{i}" not in have]
                if not missing:
                    anchor = have.get("img_0") or next(iter(have.values()))
                    return {
                        "job_id": anchor.job_id, "status": "SUCCEEDED", "progress": 100,
                        "job_type": "COMFY_IMAGES", "sku": req.sku,
                        "error_code": None, "error_detail": None,
                        "reused": True, "expected_count": len(slot_order), "slots": [],
                    }
                slot_order = missing
                count = len(missing)
            else:
                existing_video = next((a for a in selected if a.asset_slot == "vid_15s"), None)
                if existing_video:
                    return {
                        "job_id": existing_video.job_id, "status": "SUCCEEDED", "progress": 100,
                        "job_type": "COMFY_VIDEO", "sku": req.sku,
                        "error_code": None, "error_detail": None,
                        "reused": True, "expected_count": 1, "slots": [],
                    }
        replacements = {"width": width, "height": height}
        required_placeholders = set()
        reference_info: dict = {}
        segment_plan: list[dict] = []
        graphs: list[dict] = []
        if video:
            segments = sorted(req.segments, key=lambda segment: segment.seg_idx)
            storyboard = " ".join(
                f"Segment {segment.seg_idx + 1} ({segment.duration_sec:g}s). "
                f"Motion: {segment.motion}. On-screen text in English only: {segment.sub_en}."
                for segment in segments
            )
            selected_copy = ""
            if req.use_m7_copy:
                selected_assets = await repo.list_selected_assets(org_id, req.sku, req.platform)
                copy_by_slot = {
                    asset.asset_slot: asset.content_json or {}
                    for asset in selected_assets
                    if asset.asset_slot in CORE_COPY_SLOTS
                }
                title = str(copy_by_slot.get("copy_title", {}).get("text", "")).strip()
                bullets = copy_by_slot.get("copy_bullets", {}).get("bullets", [])
                if not isinstance(bullets, list):
                    bullets = []
                bullets = [str(bullet).strip() for bullet in bullets if str(bullet).strip()]
                if not title and not bullets:
                    raise M7Error(
                        "M7-4091",
                        "已开启引用 M7-1；请先采纳标题或卖点文案，或关闭该选项后再生成",
                        http_status=409,
                    )
                if req.platform == "amazon_us" and re.search(r"[\u3400-\u9fff]", f"{title} {' '.join(bullets)}"):
                    raise M7Error("M7-4221", "已采纳文案含中文，请先改为英文再引用到美国站视频", http_status=422)
                selected_copy = f"Approved M7-1 copy. Title: {title}. Bullets: {'; '.join(bullets)}."
            style = {
                "产品展示": "product showcase", "开箱测评": "product unboxing",
                "场景种草": "realistic product use", "卖点快剪": "concise feature demonstration",
            }.get(req.script_style, req.script_style)
            voice = {"女声": "warm English female", "男声": "clear English male", "无配音": "none"}.get(req.voice_over, req.voice_over)
            if req.platform == "amazon_us" and re.search(r"[\u3400-\u9fff]", f"{style} {voice}"):
                raise M7Error("M7-4221", "美国站视频风格和配音要求请使用英文", http_status=422)
            video_style = (
                f"Create a product video. Style: {style}. "
                f"Voice-over: {voice}. Background music: {req.bgm}. "
                "All visible text and spoken words must be in English. "
                "Use only the supplied product facts; do not add claims, features, accessories, or text not in the facts. "
            )
            prompt = "; ".join(
                part for part in (prompt, selected_copy, video_style, "" if segment_mode else storyboard) if part.strip()
            )
            selected_assets = await repo.list_selected_assets(org_id, req.sku, req.platform)
            images_by_slot = {
                asset.asset_slot: asset for asset in selected_assets if asset.asset_slot.startswith("img_")
            }
            media_by_asset = await repo.list_media_for_assets(
                org_id, [asset.asset_id for asset in images_by_slot.values()]
            )
            for segment in segments:
                slot = f"img_{segment.slot_idx}"
                asset = images_by_slot.get(slot)
                media = media_by_asset.get(asset.asset_id) if asset else None
                if not media:
                    raise M7Error("M7-4221", f"分镜 {segment.seg_idx + 1} 引用的套图 {slot} 尚未生成", http_status=422)
            if segment_mode:
                count = len(segments)
                for segment in segments:
                    slot = f"img_{segment.slot_idx}"
                    slot_media = media_by_asset[images_by_slot[slot].asset_id]
                    image_ref = await self.client.upload_image(
                        read_media(slot_media, FileStorage()),
                        file_name=f"{req.sku}_seg{segment.seg_idx}.png",
                    )
                    graphs.append(
                        self.client.prepare_workflow(
                            graph,
                            self._segment_prompt(prompt, segment),
                            require_prompt=True,
                            replacements={
                                "image": image_ref,
                                "duration_sec": float(segment.duration_sec),
                                "length": _video_frames(float(segment.duration_sec)),
                                "width": width,
                                "height": height,
                            },
                            required_placeholders={"image"},
                        )
                    )
                    segment_plan.append({
                        "seg_idx": int(segment.seg_idx),
                        "duration_sec": float(segment.duration_sec),
                        "slot_idx": int(segment.slot_idx),
                        "title": segment.title,
                        "motion": segment.motion,
                        "sub_en": segment.sub_en,
                        "sub_cn": segment.sub_cn,
                    })
            else:
                image_data_by_slot = {}
                for slot_idx in range(5):
                    asset = images_by_slot.get(f"img_{slot_idx}")
                    media = media_by_asset.get(asset.asset_id) if asset else None
                    if not media:
                        raise M7Error("M7-4221", f"请先完成全部 1+4 套图，缺少 img_{slot_idx}", http_status=422)
                    image_data_by_slot[slot_idx] = read_media(media, FileStorage())
                for slot_idx, data in image_data_by_slot.items():
                    replacements[f"image_{slot_idx}"] = await self.client.upload_image(
                        data, file_name=f"{req.sku}_img_{slot_idx}.png"
                    )
                required_placeholders.update(f"image_{segment.slot_idx}" for segment in segments)
        else:
            ref_asset, ref_media, reference_data = await self.selected_product_reference(
                session, org_id, req.sku, req.platform
            )
            if ref_asset is None:
                # 数据库里没有参考图时才回退到商品主档，并立刻把它落库，后续都从库里取。
                ref_asset, ref_media = await self._persist_product_reference(
                    session, org_id=org_id, req=req, data=reference_data,
                    actor=actor, trace_id=trace_id)
            elif (
                max(ref_media.width or 0, ref_media.height or 0) < 1000
                and (ref_asset.content_json or {}).get("source") == "PRODUCT_MASTER"
            ):
                # 早先从详情页缩略图导入的低清参考图：改取原图重新入库，否则多图门禁会一直挡住。
                refreshed = await self._product_image_bytes(product)
                if refreshed:
                    with Image.open(io.BytesIO(refreshed)) as source:
                        new_w, new_h = source.size
                    if max(new_w, new_h) > max(ref_media.width or 0, ref_media.height or 0):
                        ref_asset, ref_media = await self._persist_product_reference(
                            session, org_id=org_id, req=req, data=refreshed,
                            actor=actor, trace_id=trace_id)
                        reference_data = refreshed
                        # 参考图换代后，之前基于低清参考生成的图位已过期，取消选中以便整套重出。
                        await session.execute(update(M7GenerationAsset).where(
                            M7GenerationAsset.org_id == org_id,
                            M7GenerationAsset.sku == req.sku,
                            M7GenerationAsset.platform == req.platform,
                            M7GenerationAsset.asset_slot.like("img_%"),
                            M7GenerationAsset.is_selected.is_(True),
                            M7GenerationAsset.deleted_at.is_(None),
                        ).values(is_selected=False))
                        await session.commit()
            if count > 1 and req.platform == "amazon_us":
                with Image.open(io.BytesIO(reference_data)) as source:
                    width, height = source.size
                    if max(width, height) < 1000:
                        raise M7Error(
                            "M7-4221",
                            f"参考图仅 {width}×{height}，最长边不足 1000 像素；"
                            "可先试生成 1 张，或重新上传高清实拍参考图",
                            http_status=422,
                        )
            reference_info = {
                "asset_id": ref_asset.asset_id,
                "media_id": ref_media.media_id,
                "source": "product_master"
                if (ref_asset.content_json or {}).get("source") == "PRODUCT_MASTER"
                else "m7_upload",
            }
            generation_reference = _fit_reference_canvas(reference_data, width, height)
            replacements["reference_image"] = await self.client.upload_image(
                generation_reference, file_name=f"{req.sku}_reference.png"
            )
            required_placeholders.add("reference_image")
        # SD1.5/CLIP 只吃 77 个 token，提示词必须短，且槽位分工放最前面，否则会被整段截断。
        copy_text = ""
        if not video:
            copy_text = await self._approved_copy_text(session, repo, org_id, req.sku, req.platform)
        base_seed = uuid.uuid4().int % 100_000
        for idx in ([] if graphs else slot_order):
            note = getattr(req, "slot_notes", {}).get(str(idx), "")
            brief = IMAGE_SLOT_BRIEFS[idx] if idx < len(IMAGE_SLOT_BRIEFS) else ""
            if video:
                slot_prompt = prompt
            else:
                camera = ANGLE_PROMPTS.get(getattr(req, "angle", ""), "three-quarter view")
                if idx == 2:
                    camera = "extreme close-up"
                elif idx == 4:
                    camera = "top-down flat lay"
                # 合成路线：背景场景提示词。商品由 RMBG 抠图后合成，纯背景不能再画商品。
                slot_prompt = "; ".join(filter(None, [
                    IMAGE_SLOT_PLAN[idx] if idx < len(IMAGE_SLOT_PLAN) else brief,
                    "" if idx == 0 else STYLE_MODIFIERS.get(req.style, "clean product photo"),
                    f"Camera: {camera}",
                    # 承接上游已采纳文案：只作为场景情绪概念，不渲染商品本体。
                    f"Scene mood from approved copy: {copy_text[:60]}" if copy_text else "",
                    f"Avoid: {', '.join(req.avoid_terms)}",
                    f"Note: {note}" if note else "",
                ]))[:300]
            # 每张图换一个种子和 denoise，否则五张图会得到同一套噪声、构图完全一样。
            slot_replacements = {
                **replacements,
                "seed": base_seed + idx,
                "denoise": IMAGE_SLOT_DENOISE[idx] if idx < len(IMAGE_SLOT_DENOISE) else 0.6,
            }
            graphs.append(
                self.client.prepare_workflow(
                    graph,
                    slot_prompt,
                    require_prompt=True,
                    replacements=slot_replacements,
                    required_placeholders=required_placeholders,
                )
            )
        job = M7GenerationJob(job_id=f"job_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=req.sku,
            job_type=job_type, platform=req.platform,
            workflow_id=wf.workflow_id, workflow_version=wf.version, idempotency_key=idempotency_key,
            status="QUEUED", progress=0, created_by=actor.user_id,
            params_json={"request": req.model_dump(), "graphs": graphs, "prompt_ids": [],
                         "expected_count": count,
                         "mode": "segments" if segment_mode else "single",
                         "segment_plan": segment_plan,
                         "slot_order": slot_order,
                         "reference": reference_info,
                         "trace_id": trace_id})
        session.add(job)
        await session.flush()
        return await self._submit_graphs(session, job, graphs)

    async def submit_slot_edit(
        self, session, *, org_id, slot_idx, req, actor, idempotency_key, trace_id, operation
    ):
        if slot_idx < 0 or slot_idx > 4:
            raise M7Error("M7-4001", "图片图位索引必须为 0..4", http_status=400)
        if operation not in {"REGENERATE", "INPAINT"}:
            raise M7Error("M7-4001", "不支持的图片编辑操作", http_status=400)
        if operation == "INPAINT" and not req.instruction.strip():
            raise M7Error("M7-4001", "局部修改指令不能为空", http_status=422)
        if operation == "INPAINT" and not req.mask_png_base64:
            raise M7Error("M7-4221", "局部精修需要先在原图上绘制遮罩区域", http_status=422)
        repo = M7Repository(session)
        job_type = f"COMFY_IMAGE_{operation}"
        request_sig = req.model_dump(exclude={"mask_png_base64"})
        if req.mask_png_base64:
            request_sig["mask_sha256"] = hashlib.sha256(req.mask_png_base64.encode("ascii", errors="ignore")).hexdigest()
        existing = await repo.get_job_by_idempotency(org_id, idempotency_key)
        if existing:
            if existing.job_type != job_type or existing.sku != req.sku or existing.params_json.get("request") != request_sig:
                raise M7Error("M7-4091", "幂等键已用于不同请求", http_status=409)
            return self.result(existing)
        product = await ProductCatalogContract().aget_product(session, org_id, req.sku)
        if not product or product.data_source not in {"INTERNAL", "OPEN_PUBLIC"} or not product.source_reference:
            raise M7Error("M7-4221", "商品来源待核实或不存在，无法修改商品图", http_status=422)
        assets = await repo.list_selected_assets(org_id, req.sku, req.platform)
        target = next((asset for asset in assets if asset.asset_slot == f"img_{slot_idx}"), None)
        if not target:
            raise M7Error("M7-4041", f"图位 img_{slot_idx} 尚无已选图片", http_status=404)
        if target.version != req.version:
            raise M7Error("M7-4091", f"图片版本冲突（当前 v{target.version}，提交 v{req.version}）", http_status=409)
        target_media = await session.scalar(select(M7GenerationMedia).where(
            M7GenerationMedia.org_id == org_id, M7GenerationMedia.asset_id == target.asset_id))
        if not target_media:
            raise M7Error("M7-4241", "当前图片媒体记录缺失", http_status=424)
        target_bytes = read_media(target_media, FileStorage())
        _, _, reference_bytes = await self.selected_product_reference(session, org_id, req.sku, req.platform)
        mask_bytes = None
        if operation == "INPAINT":
            try:
                encoded = req.mask_png_base64.split(",", 1)[-1]
                mask_bytes = base64.b64decode(encoded, validate=True)
            except (ValueError, base64.binascii.Error) as exc:
                raise M7Error("M7-4221", "遮罩必须是有效的 PNG Base64 图片", http_status=422) from exc
            mask_mime, mask_size, _ = validate_media(mask_bytes, kind="IMAGE")
            if mask_mime != "image/png" or mask_size > 10 * 1024 * 1024:
                raise M7Error("M7-4221", "遮罩必须为不超过 10 MB 的 PNG 图片", http_status=422)
            with Image.open(io.BytesIO(target_bytes)) as source_image, Image.open(io.BytesIO(mask_bytes)) as mask_image:
                if mask_image.size != source_image.size:
                    raise M7Error("M7-4221", "遮罩尺寸必须与当前图位原图完全一致", http_status=422)
                grayscale_mask = mask_image.convert("L")
                if not grayscale_mask.getbbox():
                    raise M7Error("M7-4221", "遮罩为空，请在要修改的区域上涂抹", http_status=422)
                # ComfyUI LoadImage derives MASK from PNG alpha (1 - alpha),
                # not from the RGB brightness. White brush strokes therefore
                # become transparent alpha so the workflow receives white mask.
                comfy_mask = Image.new("RGBA", grayscale_mask.size, (255, 255, 255, 255))
                comfy_mask.putalpha(Image.eval(grayscale_mask, lambda value: 255 - value))
                mask_buffer = io.BytesIO()
                comfy_mask.save(mask_buffer, format="PNG")
                mask_bytes = mask_buffer.getvalue()
        else:
            with Image.open(io.BytesIO(target_bytes)) as source_image:
                # An all-transparent alpha channel maps to an all-white
                # ComfyUI MASK, allowing full-image regeneration.
                full_mask = Image.new("RGBA", source_image.size, (255, 255, 255, 0))
                mask_buffer = io.BytesIO()
                full_mask.save(mask_buffer, format="PNG")
                mask_bytes = mask_buffer.getvalue()

        wf = await session.scalar(select(M7WorkflowRegistry).where(
            M7WorkflowRegistry.org_id == org_id,
            M7WorkflowRegistry.purpose == "IMAGE_EDIT",
            M7WorkflowRegistry.status == "PUBLISHED",
        ).order_by(M7WorkflowRegistry.created_at.desc()).limit(1))
        graph = (wf.config_json or {}).get("api_graph") if wf else None
        if not graph or wf.adapter_type != "COMFYUI":
            raise M7Error("M7-4221", "请先发布 IMAGE_EDIT ComfyUI 工作流", http_status=422)
        replacements = {
            "reference_image": await self.client.upload_image(reference_bytes, file_name=f"{req.sku}_reference.png"),
            "image": await self.client.upload_image(target_bytes, file_name=f"{req.sku}_img_{slot_idx}.png"),
            "width": target_media.width or 1024,
            "height": target_media.height or 1024,
        }
        replacements["mask"] = await self.client.upload_image(mask_bytes, file_name=f"{req.sku}_mask_{slot_idx}.png")
        required_placeholders = {"reference_image", "image", "mask"}
        mode_prompt = "Precisely regenerate this image while preserving the same product." if operation == "REGENERATE" else "Inpaint only the white masked area; preserve all unmasked pixels and the product identity."
        prompt = "; ".join(filter(None, [mode_prompt, product.name, json.dumps(product.specs, ensure_ascii=False), req.style, req.instruction]))
        prepared = self.client.prepare_workflow(
            graph, prompt, require_prompt=True, replacements=replacements,
            required_placeholders=required_placeholders,
        )
        job = M7GenerationJob(
            job_id=f"job_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=req.sku,
            job_type=job_type, platform=req.platform, workflow_id=wf.workflow_id,
            workflow_version=wf.version, idempotency_key=idempotency_key,
            status="QUEUED", progress=0, created_by=actor.user_id,
            params_json={"request": request_sig, "slot_idx": slot_idx,
                "source_asset_id": target.asset_id, "source_media_id": target_media.media_id,
                "operation": operation, "trace_id": trace_id},
        )
        session.add(job)
        await session.flush()
        return await self._submit_graphs(session, job, [prepared])

    async def submit_video_segment_edit(
        self, session, *, org_id, seg_idx, sku, platform, actor, idempotency_key, trace_id
    ):
        if seg_idx < 0 or seg_idx > 2:
            raise M7Error("M7-4001", f"分镜索引越界: {seg_idx}", http_status=400)
        request_sig = {"sku": sku, "platform": platform, "seg_idx": seg_idx}
        repo = M7Repository(session)
        existing = await repo.get_job_by_idempotency(org_id, idempotency_key)
        if existing:
            if existing.job_type != "COMFY_VIDEO_SEGMENT" or existing.sku != sku or existing.params_json.get("request") != request_sig:
                raise M7Error("M7-4091", "幂等键已用于不同请求", http_status=409)
            return self.result(existing)
        product = await ProductCatalogContract().aget_product(session, org_id, sku)
        if not product or product.data_source not in {"INTERNAL", "OPEN_PUBLIC"} or not product.source_reference:
            raise M7Error("M7-4221", "商品来源待核实或不存在，无法重做视频分镜", http_status=422)
        selected = await repo.list_selected_assets(org_id, sku, platform)
        video_asset = next((asset for asset in selected if asset.asset_slot == "vid_15s"), None)
        if not video_asset:
            raise M7Error("M7-4041", f"{sku} 尚未生成 15 秒视频", http_status=404)
        segments = [dict(item) for item in (video_asset.content_json or {}).get("segments", [])]
        segments.sort(key=lambda item: int(item.get("seg_idx", -1)))
        if [int(item.get("seg_idx", -1)) for item in segments] != [0, 1, 2]:
            raise M7Error("M7-4241", "已选视频没有完整的三段分镜脚本", http_status=424)
        segment = segments[seg_idx]
        slot_idx = int(segment.get("slot_idx", -1))
        if slot_idx < 0 or slot_idx > 4:
            raise M7Error("M7-4241", f"分镜 {seg_idx + 1} 的图片槽位配置无效", http_status=424)
        image_asset = next((asset for asset in selected if asset.asset_slot == f"img_{slot_idx}"), None)
        image_media = await session.scalar(select(M7GenerationMedia).where(
            M7GenerationMedia.org_id == org_id,
            M7GenerationMedia.asset_id == image_asset.asset_id,
        )) if image_asset else None
        if not image_media:
            raise M7Error("M7-4221", f"分镜 {seg_idx + 1} 引用的 img_{slot_idx} 图片不存在", http_status=422)
        video_media = await session.scalar(select(M7GenerationMedia).where(
            M7GenerationMedia.org_id == org_id,
            M7GenerationMedia.asset_id == video_asset.asset_id,
        ))
        if not video_media:
            raise M7Error("M7-4241", "当前视频媒体记录缺失", http_status=424)
        read_media(video_media, FileStorage())
        image_bytes = read_media(image_media, FileStorage())
        wf = await session.scalar(select(M7WorkflowRegistry).where(
            M7WorkflowRegistry.org_id == org_id,
            M7WorkflowRegistry.purpose == "VIDEO_SEGMENT",
            M7WorkflowRegistry.status == "PUBLISHED",
        ).order_by(M7WorkflowRegistry.created_at.desc()).limit(1))
        graph = (wf.config_json or {}).get("api_graph") if wf else None
        if not graph or wf.adapter_type != "COMFYUI":
            raise M7Error("M7-4221", "请先发布 VIDEO_SEGMENT ComfyUI 工作流", http_status=422)
        image_path = await self.client.upload_image(image_bytes, file_name=f"{sku}_segment_{seg_idx}.png")
        duration = float(segment.get("duration_sec", 0))
        prompt = "; ".join(filter(None, [
            f"Product: {product.name}",
            f"Verified product specifications: {json.dumps(product.specs, ensure_ascii=False)}",
            f"Storyboard segment {seg_idx + 1}: {segment.get('title', '')}",
            f"Motion: {segment.get('motion', '')}",
            f"English on-screen text: {segment.get('sub_en', '')}",
            f"Chinese on-screen text: {segment.get('sub_cn', '')}",
            "Use the supplied image as the exact product reference. Do not alter the product or add claims.",
        ]))
        prepared = self.client.prepare_workflow(
            graph, prompt, require_prompt=True,
            replacements={"image": image_path, "duration_sec": duration,
                "length": _video_frames(duration),
                "width": image_media.width or 736, "height": image_media.height or 1280},
            required_placeholders={"image"},
        )
        start_sec = sum(float(item.get("duration_sec", 0)) for item in segments[:seg_idx])
        job = M7GenerationJob(
            job_id=f"job_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=sku,
            job_type="COMFY_VIDEO_SEGMENT", platform=platform,
            workflow_id=wf.workflow_id, workflow_version=wf.version,
            idempotency_key=idempotency_key, status="QUEUED", progress=0,
            created_by=actor.user_id,
            params_json={"request": request_sig, "operation": "VIDEO_SEGMENT", "segment_idx": seg_idx,
                "source_asset_id": video_asset.asset_id, "source_media_id": video_media.media_id,
                "source_version": video_asset.version, "source_segments": segments,
                "segment_start_sec": start_sec, "segment_duration_sec": duration,
                "trace_id": trace_id},
        )
        session.add(job)
        await session.flush()
        return await self._submit_graphs(session, job, [prepared])

    def result(self, job, **extra):
        return {"job_id": job.job_id, "status": job.status, "progress": job.progress,
            "job_type": job.job_type, "sku": job.sku,
            "expected_count": (job.params_json or {}).get("expected_count"),
            "error_code": job.error_code, "error_detail": job.error_detail, **extra}

    async def sync(self, session, *, org_id, job_id, actor, trace_id):
        try:
            return await self._sync(session, org_id=org_id, job_id=job_id, actor=actor, trace_id=trace_id)
        except M7Error as exc:
            await session.rollback()
            job = await M7Repository(session).get_job(org_id, job_id)
            if not job or exc.http_status == 404 or job.status == "SUCCEEDED":
                raise
            if exc.http_status == 503:
                params = dict(job.params_json or {})
                failures = int(params.get("sync_failures", 0)) + 1
                params["sync_failures"] = failures
                job.params_json = params
                if failures >= 3:
                    job.status, job.error_code = "FAILED", exc.code
                    job.error_detail = "ComfyUI 连续 3 次查询失败；已有素材保持不变，可在服务恢复后新建任务重试"
                else:
                    job.error_detail = f"ComfyUI 暂时不可达，等待重试（{failures}/3）"
                await session.commit()
                return self.result(job, retry_attempt=failures, retry_limit=3)
            job.status, job.error_code, job.error_detail = "FAILED", exc.code, exc.message
            await session.commit()
            raise

    async def _save_asset_media(self, session, *, org_id, job, slot, kind, data, width, height,
                                duration_sec=None, content=None):
        previous = await session.scalar(select(M7GenerationAsset).where(
            M7GenerationAsset.org_id == org_id,
            M7GenerationAsset.sku == job.sku,
            M7GenerationAsset.platform == job.platform,
            M7GenerationAsset.asset_slot == slot,
            M7GenerationAsset.is_selected.is_(True),
            M7GenerationAsset.deleted_at.is_(None),
        ).with_for_update())
        if previous:
            previous.is_selected = False
        version = (previous.version + 1) if previous else 1
        mime, size, sha = validate_media(data, kind=kind)
        payload = content or {}
        asset = M7GenerationAsset(
            asset_id=f"ast_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=job.sku, job_id=job.job_id,
            asset_slot=slot, platform=job.platform, lang="", version=version, is_selected=True,
            edit_status="AI_GENERATED", last_edited_by=job.created_by,
            content_json=payload, orig_content_json=payload, scan_result_json={})
        session.add(asset)
        await session.flush()
        media = M7GenerationMedia(
            media_id=f"med_{uuid.uuid4().hex[:14]}", org_id=org_id, asset_id=asset.asset_id,
            media_kind=kind, mime_type=mime, file_size=size, sha256=sha, file_data=data,
            storage_key=f"db/{org_id}/{asset.asset_id}", width=width, height=height,
            duration_sec=duration_sec, ai_person_flag=False, iptc_verified=False, iptc_tags_json={})
        session.add(media)
        await session.flush()
        return media

    async def _sync_video_segments(self, session, *, org_id, job, ids, actor, trace_id):
        plan = job.params_json.get("segment_plan") or []
        if len(plan) != len(ids):
            job.status, job.error_code, job.error_detail = "FAILED", "M7-4241", "分镜计划与已提交任务不一致，请新建任务重试"
            await session.commit()
            return self.result(job, slots=[])
        outputs = [await self.client.poll(prompt_id, "VIDEO") for prompt_id in ids]
        if any(data is None for data in outputs):
            job.progress = 10 + int(60 * sum(data is not None for data in outputs) / len(ids))
            await session.commit()
            return self.result(job, slots=[])
        request = job.params_json.get("request") or {}
        segment_media_ids = []
        for idx, (data, segment) in enumerate(zip(outputs, plan)):
            meta = await self.video_mux.inspect(data)
            if abs(float(meta["duration"]) - float(segment["duration_sec"])) > 0.25:
                raise M7Error("M7-4241", f"第 {idx + 1} 段生成时长与分镜不一致；本次结果未入库", http_status=424)
            if abs(float(meta["aspect_ratio"]) - (9 / 16)) > 0.025:
                raise M7Error("M7-4241", "分镜必须为 9:16 竖屏；本次结果未入库", http_status=424)
            media = await self._save_asset_media(
                session, org_id=org_id, job=job, slot=f"vid_seg_{idx}", kind="VIDEO",
                data=data, width=int(meta["width"]), height=int(meta["height"]),
                duration_sec=float(meta["duration"]),
                content={"engine_mode": "comfyui", "prompt_id": ids[idx],
                         "segment_idx": idx, "segments": [segment]},
            )
            segment_media_ids.append(media.media_id)
        combined = await self.video_mux.concat(outputs)
        meta = await self.video_mux.inspect(combined)
        if not VIDEO_MIN_SECONDS - 0.25 <= float(meta["duration"]) <= VIDEO_MAX_SECONDS + 0.25:
            raise M7Error(
                "M7-4241",
                f"拼接后的短视频时长需在 {VIDEO_MIN_SECONDS:g}–{VIDEO_MAX_SECONDS:g} 秒；本次结果未入库",
                http_status=424,
            )
        if abs(float(meta["aspect_ratio"]) - (9 / 16)) > 0.025:
            raise M7Error("M7-4241", "拼接后的短视频必须为 9:16 竖屏；本次结果未入库", http_status=424)
        await self._save_asset_media(
            session, org_id=org_id, job=job, slot="vid_15s", kind="VIDEO",
            data=combined, width=int(meta["width"]), height=int(meta["height"]),
            duration_sec=float(meta["duration"]),
            content={"engine_mode": "comfyui", "prompt_id": ids[0], "segments": plan,
                     "segment_media_ids": segment_media_ids, "assembly": "segments+ffmpeg",
                     "bgm": request.get("bgm", ""), "use_m7_copy": request.get("use_m7_copy", False)},
        )
        await M7Repository(session).invalidate_active_approvals(
            org_id, job.sku, job.platform, "COMFYUI_MEDIA_CHANGED"
        )
        job.status, job.progress = "SUCCEEDED", 100
        await session.commit()
        return self.result(job, slots=[])

    async def _sync(self, session, *, org_id, job_id, actor, trace_id):
        job = await session.scalar(select(M7GenerationJob).where(
            M7GenerationJob.org_id == org_id, M7GenerationJob.job_id == job_id).with_for_update())
        if not job:
            raise M7Error("M7-4041", "任务不存在", http_status=404)
        repo = M7Repository(session)
        if job.status in {"FAILED", "SUCCEEDED"}:
            assets = list((await session.scalars(select(M7GenerationAsset).where(
                M7GenerationAsset.org_id == org_id, M7GenerationAsset.job_id == job_id))).all())
            media = await repo.list_media_for_assets(org_id, [a.asset_id for a in assets])
            slots = []
            from app.modules.m7_content.services.image_service import _slot_response
            for asset in assets:
                if asset.asset_id in media and asset.asset_slot.startswith("img_"):
                    item = _slot_response(org_id, asset, media[asset.asset_id])
                    before_media_id = (asset.content_json or {}).get("before_media_id")
                    if before_media_id:
                        before_media = await session.scalar(select(M7GenerationMedia).where(
                            M7GenerationMedia.org_id == org_id,
                            M7GenerationMedia.media_id == before_media_id,
                        ))
                        if before_media:
                            item["before_media_url"] = f"/api/v1/orgs/{org_id}/m7/media/{before_media.media_id}"
                    slots.append(item)
            await session.commit()
            return self.result(job, slots=slots)
        ids = job.params_json.get("prompt_ids") or []
        expected = int(job.params_json.get("expected_count") or (5 if job.job_type == "COMFY_IMAGES" else 1))
        if len(ids) != expected:
            job.status, job.error_code, job.error_detail = "FAILED", "M7-4241", "任务提交中断，请使用新任务重试"
            await session.commit()
            return self.result(job, slots=[])
        if job.params_json.get("mode") == "segments":
            return await self._sync_video_segments(
                session, org_id=org_id, job=job, ids=ids, actor=actor, trace_id=trace_id
            )
        kind = "VIDEO" if job.job_type in {"COMFY_VIDEO", "COMFY_VIDEO_SEGMENT"} else "IMAGE"
        try:
            outputs = [await self.client.poll(prompt_id, kind) for prompt_id in ids]
        except M7Error as exc:
            if exc.http_status == 503:
                await session.rollback()
                raise
            job.status, job.error_code, job.error_detail = "FAILED", exc.code, exc.message
            await session.commit()
            return self.result(job, slots=[])
        if any(data is None for data in outputs):
            params = dict(job.params_json or {})
            params["sync_failures"] = 0
            job.params_json = params
            job.error_detail = None
            job.progress = 10 + int(70 * sum(data is not None for data in outputs) / expected)
            await session.commit()
            return self.result(job, slots=[])
        slots = []
        iptc = IptcMetadataHandler()
        for idx, data in enumerate(outputs):
            request = job.params_json.get("request") or {}
            operation = job.params_json.get("operation")
            is_image_edit = job.job_type in {"COMFY_IMAGE_REGENERATE", "COMFY_IMAGE_INPAINT"}
            order = job.params_json.get("slot_order") or []
            slot_idx = (
                int(job.params_json["slot_idx"])
                if is_image_edit
                else (order[idx] if idx < len(order) else idx)
            )
            ai_person = bool(request.get("ai_person_flag")) if is_image_edit else idx in request.get("ai_person_slots", [])
            segment_source = None
            if job.job_type == "COMFY_VIDEO_SEGMENT":
                segment_source = await session.scalar(select(M7GenerationAsset).where(
                    M7GenerationAsset.org_id == org_id,
                    M7GenerationAsset.asset_id == job.params_json.get("source_asset_id"),
                    M7GenerationAsset.is_selected.is_(True),
                    M7GenerationAsset.deleted_at.is_(None),
                ).with_for_update())
                if not segment_source or segment_source.version != job.params_json.get("source_version"):
                    raise M7Error("M7-4091", "视频已被其他操作更新；本次分镜结果未应用", http_status=409)
                source_media = await session.scalar(select(M7GenerationMedia).where(
                    M7GenerationMedia.org_id == org_id,
                    M7GenerationMedia.media_id == job.params_json.get("source_media_id"),
                    M7GenerationMedia.asset_id == segment_source.asset_id,
                ))
                if not source_media:
                    raise M7Error("M7-4241", "分镜任务引用的源视频媒体不存在", http_status=424)
                data = await self.video_mux.replace(
                    read_media(source_media, FileStorage()),
                    data,
                    start_sec=float(job.params_json["segment_start_sec"]),
                    duration_sec=float(job.params_json["segment_duration_sec"]),
                )
            tags = {}
            width = height = None
            duration_sec = None
            if kind == "IMAGE" and slot_idx == 0 and (
                job.job_type == "COMFY_IMAGES" or is_image_edit
            ):
                # 美国站主图硬门槛：纯白底 + 主体占画幅 ≥85%，生成/重绘后统一规范化。
                data = normalize_main_image(data)
            if kind == "IMAGE":
                data = iptc.embed_tags(data, ai_person_flag=ai_person)
                ok, tags = iptc.verify_bytes(data, ai_person_flag=ai_person)
                if not ok: raise M7Error("M7-4242", "媒体元数据验证失败", http_status=424)
                with Image.open(io.BytesIO(data)) as image: width, height = image.size
            else:
                video_meta = await self.video_mux.inspect(data)
                if not VIDEO_MIN_SECONDS - 0.25 <= float(video_meta["duration"]) <= VIDEO_MAX_SECONDS + 0.25:
                    raise M7Error(
                        "M7-4241",
                        f"短视频时长需在 {VIDEO_MIN_SECONDS:g}–{VIDEO_MAX_SECONDS:g} 秒；当前生成结果未入库",
                        http_status=424,
                    )
                if abs(float(video_meta["aspect_ratio"]) - (9 / 16)) > 0.025:
                    raise M7Error("M7-4241", "短视频必须为 9:16 竖屏；当前生成结果未入库", http_status=424)
                width, height = int(video_meta["width"]), int(video_meta["height"])
                duration_sec = float(video_meta["duration"])
            mime, size, sha = validate_media(data, kind=kind)
            slot = "vid_15s" if kind == "VIDEO" else f"img_{slot_idx}"
            previous = await session.scalar(select(M7GenerationAsset).where(
                M7GenerationAsset.org_id == org_id,
                M7GenerationAsset.sku == job.sku,
                M7GenerationAsset.platform == job.platform,
                M7GenerationAsset.asset_slot == slot,
                M7GenerationAsset.is_selected.is_(True),
                M7GenerationAsset.deleted_at.is_(None),
            ).with_for_update())
            previous_media = await session.scalar(select(M7GenerationMedia).where(
                M7GenerationMedia.org_id == org_id,
                M7GenerationMedia.asset_id == previous.asset_id,
            )) if previous else None
            if previous:
                previous.is_selected = False
            version = (previous.version + 1) if previous else 1
            content = {"engine_mode": "comfyui", "prompt_id": ids[idx]}
            if job.params_json.get("reference"):
                content["reference"] = job.params_json["reference"]
            if operation:
                content.update({"operation": operation, "source_asset_id": previous.asset_id if previous else None,
                    "before_media_id": previous_media.media_id if previous_media else None})
                if job.job_type == "COMFY_VIDEO_SEGMENT":
                    source_content = segment_source.content_json or {}
                    content.update({"segments": job.params_json.get("source_segments", []),
                        "bgm": source_content.get("bgm", ""),
                        "use_m7_copy": source_content.get("use_m7_copy", False),
                        "redone_segment_idx": int(job.params_json["segment_idx"])})
            elif kind == "VIDEO":
                content.update({"segments": request.get("segments", []), "bgm": request.get("bgm", ""),
                    "use_m7_copy": request.get("use_m7_copy", False)})
            asset = M7GenerationAsset(asset_id=f"ast_{uuid.uuid4().hex[:14]}", org_id=org_id, sku=job.sku,
                job_id=job.job_id, asset_slot=slot, platform=job.platform, lang="", variant_idx=idx,
                version=version, is_selected=True, edit_status="AI_GENERATED", last_edited_by=actor.user_id,
                content_json=content, orig_content_json=content, scan_result_json={})
            media = M7GenerationMedia(media_id=f"med_{uuid.uuid4().hex[:14]}", org_id=org_id, asset_id=asset.asset_id,
                media_kind=kind, mime_type=mime, file_size=size, sha256=sha, file_data=data,
                storage_key=f"db/{org_id}/{asset.asset_id}", width=width, height=height,
                duration_sec=duration_sec, ai_person_flag=ai_person,
                iptc_verified=kind == "IMAGE", iptc_tags_json=tags)
            session.add(asset)
            await session.flush()
            session.add(media)
            if kind == "IMAGE":
                from app.modules.m7_content.services.image_service import _slot_response
                item = _slot_response(org_id, asset, media)
                if previous_media:
                    item["before_media_url"] = f"/api/v1/orgs/{org_id}/m7/media/{previous_media.media_id}"
                slots.append(item)
        await repo.invalidate_active_approvals(org_id, job.sku, job.platform, "COMFYUI_MEDIA_CHANGED")
        job.status, job.progress = "SUCCEEDED", 100
        await session.commit()
        return self.result(job, slots=slots)
