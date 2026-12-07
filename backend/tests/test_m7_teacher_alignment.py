"""Synthetic fixtures are confined to isolated tests, never business seed data."""
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
import httpx
from PIL import Image, ImageChops, ImageDraw, ImageDraw
import pytest
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.main import create_app
from app.core.database import Base, get_db_session
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.contracts.product_catalog_contract import ProductFactSnapshot, ProductCatalogContract
from app.contracts.voice_faq_contract import VoiceFaqSnapshot
from app.modules.m0_catalog.models import M0Product
from app.modules.m7_content.models import M7GenerationJob, M7GenerationMedia, M7WorkflowRegistry, M7GenerationAsset
from app.modules.m7_content.domain.content_strategy import WorkflowTemplateContentStrategy
from app.modules.m7_content.domain.media_bytes import read_media, validate_media
from app.modules.m7_content.adapters.comfyui_client import ComfyUIClient
from app.modules.m7_content.adapters.video_segment_mux import VideoSegmentMux
from app.modules.m7_content.services.visual_service import VisualService
from app.modules.m7_content.schemas import VideoGenerateReq, VideoSegmentInput


def png():
    out = io.BytesIO()
    Image.new("RGB", (32, 32), "white").save(out, format="PNG")
    return out.getvalue()


def high_res_reference():
    out = io.BytesIO()
    image = Image.new("RGB", (1200, 1200), "white")
    ImageDraw.Draw(image).rectangle((80, 280, 1120, 920), fill=(100, 100, 100))
    image.save(out, format="PNG")
    return out.getvalue()


def test_us_video_sends_only_english_screen_text_to_comfy():
    segments = [
        VideoSegmentInput(seg_idx=i, duration_sec=5, sub_en="Product detail", sub_cn="中文预览")
        for i in range(3)
    ]
    req = VideoGenerateReq(sku="TEST-ONLY", platform="amazon_us", segments=segments)
    prompt = VisualService._segment_prompt("Verified product facts", req.segments[0])
    assert "Product detail" in prompt
    assert "中文预览" not in prompt
    segments[0].sub_en = "中文不能上屏"
    with pytest.raises(ValueError, match="英文字幕"):
        VideoGenerateReq(sku="TEST-ONLY", platform="amazon_us", segments=segments)


def test_keyword_drafts_stay_lowercase_ascii_and_under_byte_limit():
    from app.modules.m7_content.domain.content_strategy import _keyword_terms

    text = _keyword_terms(
        "Amazon Essentials 灰色中号旅行收纳包四件套",
        ["双拉链头", "mesh top panel", "double zipper pulls"],
        ["material: 聚酯纤维", "color: 灰色", "set_quantity: 4"],
    )
    assert text
    assert len(text.encode("utf-8")) < 250
    assert text == text.lower()
    assert all(char.isascii() for char in text)
    assert "灰色" not in text and "asin" not in text


def test_three_drafts_do_not_invent_product_claims():
    product = ProductFactSnapshot(org_id="test", sku="TEST", name="测试收纳盒", category="bags_travel",
        category_label_zh="测试", platform="amazon_us", sale_price_usd=None, strike_price_usd=None,
        origin="INTERNAL", approver="", decision_reason="", brand_name="测试品牌")
    strategy = WorkflowTemplateContentStrategy()
    for slot in ["copy_title", "copy_bullets", "copy_desc", "copy_kw", "copy_warranty"]:
        result = strategy.generate(product, VoiceFaqSnapshot("test", "TEST"), slot=slot, lang="zh-CN", must_terms=["FDA"])
        assert len(result) == 3
        assert result == strategy.generate(product, VoiceFaqSnapshot("test", "TEST"), slot=slot, lang="zh-CN", must_terms=["FDA"])
        for row in result:
            assert "FDA" not in row.content["text"]
            assert "USB-C" not in row.content["text"]
            assert "12-Month" not in row.content["text"]
            assert row.content["review_flags"]


def test_normalize_main_image_enforces_white_background_and_coverage():
    from app.modules.m7_content.domain.main_image import normalize_main_image

    source = Image.new("RGB", (600, 600), (250, 248, 251))
    ImageDraw.Draw(source).rectangle((260, 260, 340, 340), fill=(40, 90, 160))
    buf = io.BytesIO()
    source.save(buf, "PNG")

    out = normalize_main_image(buf.getvalue())
    image = Image.open(io.BytesIO(out)).convert("RGB")
    assert image.size == (1000, 1000)
    width, height = image.size
    corners = [image.getpixel(p) for p in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))]
    assert all(min(pixel) >= 250 for pixel in corners)

    preview = image.copy()
    preview.thumbnail((512, 512))
    mask = ImageChops.difference(preview, Image.new("RGB", preview.size, "white")).convert("L")
    mask = mask.point(lambda value: 255 if value > 18 else 0)
    bounds = mask.getbbox()
    coverage = max(
        (bounds[2] - bounds[0]) / preview.width, (bounds[3] - bounds[1]) / preview.height
    )
    assert coverage >= 0.85


def test_database_bytes_do_not_require_cache_and_detect_corruption():
    data = png()
    mime, size, sha = validate_media(data, kind="IMAGE")
    media = SimpleNamespace(file_data=data, mime_type=mime, file_size=size, sha256=sha, media_kind="IMAGE")
    assert read_media(media, None) == data
    media.sha256 = "bad"
    with pytest.raises(M7Error): read_media(media, None)
    with pytest.raises(M7Error): validate_media(b"<html>error</html>", kind="IMAGE")


@pytest.fixture
async def aligned_ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("M7_ENABLE_DEMO_DATA", "false")
    monkeypatch.setenv("M7_ENABLE_DEMO_ROLE_SWITCH", "true")
    monkeypatch.setenv("M7_ENV", "test")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path / "cache"))
    monkeypatch.setenv("M7_IMAGE_BATCH_COUNT", "5")
    monkeypatch.setenv("M7_IMAGE_SCALE", "1.0")
    monkeypatch.setenv("M7_VIDEO_SCALE", "1.0")
    monkeypatch.setenv("M7_VIDEO_SEGMENT_MODE", "false")
    get_settings.cache_clear()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'isolated.db'}")
    async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(M0Product(product_id="test-product", org_id="test-org", sku="TEST-ONLY", name="测试收纳盒",
            data_source="INTERNAL", source_reference="isolated-test-fixture", brand_name="测试品牌",
            specs_json={"material": "测试材质"}, selling_points_json=["测试卖点"], sale_price_usd=0))
        reference_data = high_res_reference()
        reference_mime, reference_size, reference_sha = validate_media(reference_data, kind="IMAGE")
        reference_job = M7GenerationJob(job_id="test-reference-job", org_id="test-org", sku="TEST-ONLY",
            job_type="REFERENCE_IMAGE", platform="amazon_us", workflow_version="1",
            idempotency_key="test-reference-upload", status="SUCCEEDED", progress=100,
            params_json={}, created_by="test-creator")
        reference_asset = M7GenerationAsset(asset_id="test-reference-asset", org_id="test-org",
            sku="TEST-ONLY", job_id=reference_job.job_id, asset_slot="product_reference",
            platform="amazon_us", lang="", version=1, is_selected=True,
            edit_status="MANUALLY_EDITED", content_json={"source": "USER_UPLOAD"},
            orig_content_json={"source": "USER_UPLOAD"}, scan_result_json={}, last_edited_by="test-creator")
        reference_media = M7GenerationMedia(media_id="test-reference-media", org_id="test-org",
            asset_id=reference_asset.asset_id, media_kind="IMAGE", mime_type=reference_mime,
            file_size=reference_size, sha256=reference_sha, storage_key="test/reference.png",
            file_data=reference_data, width=1200, height=1200)
        session.add_all([reference_job, reference_asset, reference_media])
        session.add(M7WorkflowRegistry(workflow_id="test-workflow", org_id="test-org", purpose="MAIN_IMAGE",
            version="1", status="PUBLISHED", adapter_type="COMFYUI", config_json={"api_graph": {
                "1": {"class_type": "LoadImage", "inputs": {"image": "{{reference_image}}"}},
                "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0],
                    "filename_prefix": "{{prompt}}", "width": "{{width}}", "height": "{{height}}"}}}}))
        await session.commit()
    app = create_app()
    async def db():
        async with factory() as session: yield session
    app.dependency_overrides[get_db_session] = db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        yield client, factory
    await engine.dispose()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_low_resolution_reference_blocks_multi_image_cloud_spend(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    async with factory() as session:
        media = await session.get(M7GenerationMedia, "test-reference-media")
        media.file_data = png()
        media.mime_type, media.file_size, media.sha256 = validate_media(media.file_data, kind="IMAGE")
        media.width = media.height = 32
        await session.commit()

    async def unexpected_upload(self, data, *, file_name):
        pytest.fail("低清多图请求不应访问云端")
    monkeypatch.setattr(ComfyUIClient, "upload_image", unexpected_upload)
    response = await client.post(
        "/api/v1/orgs/test-org/m7/images/batch",
        headers={"X-Actor-Role": "creator", "X-Idempotency-Key": "low-res-batch"},
        json={"sku": "TEST-ONLY", "image_count": 5},
    )
    assert response.status_code == 422
    assert "1000" in response.json()["message"]


@pytest.mark.asyncio
async def test_real_copy_api_idempotency_source_gate_and_empty_catalogue(aligned_ctx):
    client, factory = aligned_ctx
    headers = {"X-Actor-Role": "creator", "X-Actor-Id": "test-creator", "X-Idempotency-Key": "copy-test"}
    url = "/api/v1/orgs/test-org/m7/copy/generate"
    body = {"sku": "TEST-ONLY", "asset_slot": "copy_title", "lang": "zh-CN"}
    response = await client.post(url, headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert len(response.json()["data"]["variants"]) == 3
    again = await client.post(url, headers=headers, json=body)
    assert again.json()["data"]["job_id"] == response.json()["data"]["job_id"]
    changed = await client.post(url, headers=headers, json={**body, "asset_slot": "copy_desc"})
    assert changed.status_code == 409
    async with factory() as session:
        product = await session.get(M0Product, "test-product")
        assert (await ProductCatalogContract().aget_product(session, "test-org", "TEST-ONLY")).sale_price_usd == 0
        assert await ProductCatalogContract().alist_available_products(session, "empty-org") == []
        product.data_source = "UNVERIFIED"
        await session.commit()
    blocked = await client.post(url, headers={**headers, "X-Idempotency-Key": "blocked"}, json=body)
    assert blocked.status_code == 422


@pytest.mark.asyncio
async def test_visual_queue_wait_success_repeat_and_database_download(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    ids = []
    async def submit(self, graph):
        ids.append(str(len(ids)))
        return ids[-1]
    async def upload_image(self, data, *, file_name):
        return f"test-input/{file_name}"
    ready = False
    async def poll(self, prompt_id, kind): return png() if ready else None
    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    monkeypatch.setattr(ComfyUIClient, "poll", poll)
    headers = {"X-Actor-Role": "creator", "X-Actor-Id": "test-creator", "X-Idempotency-Key": "image-test"}
    base = "/api/v1/orgs/test-org/m7"
    response = await client.post(base + "/images/batch", headers=headers, json={"sku": "TEST-ONLY"})
    assert response.status_code == 202, response.text
    job_id = response.json()["data"]["job_id"]
    waiting = await client.post(base + f"/jobs/{job_id}/sync", headers=headers)
    assert waiting.json()["data"]["status"] == "RUNNING"
    ready = True
    complete = await client.post(base + f"/jobs/{job_id}/sync", headers=headers)
    assert complete.status_code == 200, complete.text
    assert complete.json()["data"]["status"] == "SUCCEEDED"
    repeated = await client.post(base + f"/jobs/{job_id}/sync", headers=headers)
    assert len(repeated.json()["data"]["slots"]) == 5
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(M7GenerationMedia)) == 6
    media_id = complete.json()["data"]["slots"][0]["media_id"]
    binary = await client.get(base + f"/media/{media_id}", headers=headers)
    assert binary.status_code == 200 and binary.content.startswith(b"\x89PNG")
    cross = await client.get(f"/api/v1/orgs/another-org/m7/media/{media_id}", headers=headers)
    assert cross.status_code == 404


@pytest.mark.asyncio
async def test_draft_batch_submits_one_scaled_job(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    submitted = []

    async def submit(self, graph):
        submitted.append(graph)
        return f"draft-{len(submitted)}"

    async def upload_image(self, data, *, file_name):
        return f"test-input/{file_name}"

    async def poll(self, prompt_id, kind):
        return png()

    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    monkeypatch.setattr(ComfyUIClient, "poll", poll)
    settings = get_settings()
    monkeypatch.setattr(settings, "M7_IMAGE_BATCH_COUNT", 1)
    monkeypatch.setattr(settings, "M7_IMAGE_SCALE", 0.5)

    headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "draft-images"}
    base = "/api/v1/orgs/test-org/m7"
    created = await client.post(base + "/images/batch", headers=headers, json={"sku": "TEST-ONLY"})
    assert created.status_code == 202, created.text
    assert len(submitted) == 1
    assert submitted[0]["2"]["inputs"]["width"] == 512
    assert submitted[0]["2"]["inputs"]["height"] == 512

    job_id = created.json()["data"]["job_id"]
    done = await client.post(base + f"/jobs/{job_id}/sync", headers=headers)
    assert done.status_code == 200, done.text
    data = done.json()["data"]
    assert data["status"] == "SUCCEEDED"
    assert len(data["slots"]) == 1
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(M7GenerationMedia)) == 2


@pytest.mark.asyncio
async def test_image_prompts_carry_slot_requirements_and_approved_copy(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    graphs = []

    async def submit(self, graph):
        graphs.append(graph)
        return f"slot-{len(graphs)}"

    async def upload_image(self, data, *, file_name):
        return f"test-input/{file_name}"

    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    async with factory() as session:
        session.add(M7GenerationAsset(
            asset_id="test-copy-title", org_id="test-org", sku="TEST-ONLY",
            job_id="test-reference-job", asset_slot="copy_title", platform="amazon_us",
            lang="zh-CN", version=1, is_selected=True, edit_status="MANUALLY_EDITED",
            content_json={"text": "Lightweight commuter backpack 20L"},
            orig_content_json={"text": "Lightweight commuter backpack 20L"},
            scan_result_json={}, last_edited_by="test-creator"))
        await session.commit()

    headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "slot-briefs"}
    base = "/api/v1/orgs/test-org/m7"
    created = await client.post(base + "/images/batch", headers=headers, json={"sku": "TEST-ONLY"})
    assert created.status_code == 202, created.text
    prompts = [graph["2"]["inputs"]["filename_prefix"] for graph in graphs]
    assert len(prompts) == 5
    assert "flat pure white background" in prompts[0]
    assert "light oak wood table top" in prompts[4]
    assert all("Lightweight commuter backpack 20L" in prompt for prompt in prompts)


@pytest.mark.asyncio
async def test_image_generation_uses_product_master_image_without_manual_upload(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    graphs = []

    async def submit(self, graph):
        graphs.append(graph)
        return f"master-{len(graphs)}"

    async def upload_image(self, data, *, file_name):
        return f"test-input/{file_name}"

    async def poll(self, prompt_id, kind):
        return png()

    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    monkeypatch.setattr(ComfyUIClient, "poll", poll)
    storage_root = Path(get_settings().STORAGE_ROOT)
    (storage_root / "product-images").mkdir(parents=True, exist_ok=True)
    (storage_root / "product-images" / "TEST-ONLY.png").write_bytes(high_res_reference())
    async with factory() as session:
        reference = await session.get(M7GenerationAsset, "test-reference-asset")
        reference.is_selected = False
        product = await session.get(M0Product, "test-product")
        product.image_url = "/api/v1/product-images/TEST-ONLY.png"
        await session.commit()

    headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "master-image"}
    created = await client.post(
        "/api/v1/orgs/test-org/m7/images/batch", headers=headers, json={"sku": "TEST-ONLY"}
    )
    assert created.status_code == 202, created.text
    assert len(graphs) == 5

    job_id = created.json()["data"]["job_id"]
    synced = await client.post(f"/api/v1/orgs/test-org/m7/jobs/{job_id}/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    async with factory() as session:
        generated = await session.scalar(select(M7GenerationAsset).where(
            M7GenerationAsset.asset_slot == "img_0",
            M7GenerationAsset.job_id == job_id,
        ))
        assert generated.content_json["reference"]["source"] == "product_master"
        imported = await session.scalar(select(M7GenerationAsset).where(
            M7GenerationAsset.asset_slot == "product_reference",
            M7GenerationAsset.is_selected.is_(True),
        ))
        assert imported.content_json["source"] == "PRODUCT_MASTER"
        imported_media = await session.scalar(select(M7GenerationMedia).where(
            M7GenerationMedia.asset_id == imported.asset_id))
        assert imported_media.file_data == high_res_reference()


FAKE_VIDEO = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42TEST_VIDEO"


@pytest.mark.asyncio
async def test_video_is_assembled_from_three_regenerable_segments(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    monkeypatch.setattr(get_settings(), "M7_VIDEO_SEGMENT_MODE", True)
    async with factory() as session:
        for idx in range(5):
            data = png()
            mime, size, sha = validate_media(data, kind="IMAGE")
            asset = M7GenerationAsset(
                asset_id=f"seg-img-{idx}", org_id="test-org", sku="TEST-ONLY",
                job_id="test-reference-job", asset_slot=f"img_{idx}", platform="amazon_us",
                lang="", version=1, is_selected=True, edit_status="AI_GENERATED",
                content_json={}, orig_content_json={}, scan_result_json={}, last_edited_by="test-creator")
            media = M7GenerationMedia(
                media_id=f"seg-media-{idx}", org_id="test-org", asset_id=asset.asset_id,
                media_kind="IMAGE", mime_type=mime, file_size=size, sha256=sha,
                storage_key=f"db/test-org/{asset.asset_id}", file_data=data, width=32, height=32)
            session.add_all([asset, media])
        session.add(M7WorkflowRegistry(
            workflow_id="seg-workflow", org_id="test-org", purpose="VIDEO_SEGMENT",
            version="1", status="PUBLISHED", adapter_type="COMFYUI",
            config_json={"api_graph": {
                "1": {"class_type": "LoadImage", "inputs": {"image": "{{image}}"}},
                "2": {"class_type": "SaveVideo", "inputs": {
                    "text": "{{prompt}}", "duration": "{{duration_sec}}"}}}}))
        await session.commit()

    submitted = []

    async def submit(self, graph):
        submitted.append(graph)
        return f"seg-{len(submitted)}"

    async def upload_image(self, data, *, file_name):
        return f"test-input/{file_name}"

    async def poll(self, prompt_id, kind):
        return FAKE_VIDEO

    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    monkeypatch.setattr(ComfyUIClient, "poll", poll)

    seen = {"count": 0}

    async def fake_inspect(self, data):
        seen["count"] += 1
        duration = 5.0 if seen["count"] <= 3 else 15.0
        return {"width": 540, "height": 960, "duration": duration, "aspect_ratio": 540 / 960}

    async def fake_concat(self, parts):
        assert len(parts) == 3
        return FAKE_VIDEO

    monkeypatch.setattr(VideoSegmentMux, "inspect", fake_inspect)
    monkeypatch.setattr(VideoSegmentMux, "concat", fake_concat)

    headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "segment-video"}
    base = "/api/v1/orgs/test-org/m7"
    created = await client.post(base + "/videos/generate", headers=headers, json={
        "sku": "TEST-ONLY", "platform": "amazon_us", "use_m7_copy": False,
        "segments": [
            {"seg_idx": 0, "slot_idx": 0, "duration_sec": 5, "title": "开箱", "motion": "zoom_in",
             "sub_en": "Open the box", "sub_cn": "开箱"},
            {"seg_idx": 1, "slot_idx": 1, "duration_sec": 5, "title": "使用", "motion": "pan_left",
             "sub_en": "Use it", "sub_cn": "使用"},
            {"seg_idx": 2, "slot_idx": 2, "duration_sec": 5, "title": "细节", "motion": "close_up",
             "sub_en": "Details", "sub_cn": "细节"},
        ]})
    assert created.status_code == 202, created.text
    assert len(submitted) == 3

    job_id = created.json()["data"]["job_id"]
    synced = await client.post(base + f"/jobs/{job_id}/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["data"]["status"] == "SUCCEEDED"

    async with factory() as session:
        slots = set((await session.scalars(
            select(M7GenerationAsset.asset_slot).where(M7GenerationAsset.org_id == "test-org"))).all())
        assert {"vid_seg_0", "vid_seg_1", "vid_seg_2", "vid_15s"} <= slots
        final = await session.scalar(select(M7GenerationAsset).where(
            M7GenerationAsset.asset_slot == "vid_15s"))
        assert final.content_json["assembly"] == "segments+ffmpeg"
        assert len(final.content_json["segment_media_ids"]) == 3


@pytest.mark.asyncio
async def test_repeated_requests_reuse_saved_copy_and_images(aligned_ctx, monkeypatch):
    client, _ = aligned_ctx
    base = "/api/v1/orgs/test-org/m7"
    copy_headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "reuse-copy-1"}
    first = await client.post(base + "/copy/generate", headers=copy_headers, json={"sku": "TEST-ONLY"})
    assert first.status_code == 200, first.text
    first_job = first.json()["data"]["job_id"]
    again = await client.post(base + "/copy/generate",
                              headers={**copy_headers, "X-Idempotency-Key": "reuse-copy-2"},
                              json={"sku": "TEST-ONLY"})
    assert again.json()["data"]["reused"] is True
    assert again.json()["data"]["job_id"] == first_job
    forced = await client.post(base + "/copy/generate",
                               headers={**copy_headers, "X-Idempotency-Key": "reuse-copy-3"},
                               json={"sku": "TEST-ONLY", "force": True})
    assert forced.json()["data"]["job_id"] != first_job

    submitted = []

    async def submit(self, graph):
        submitted.append(graph)
        return f"reuse-{len(submitted)}"

    async def upload_image(self, data, *, file_name):
        return f"test-input/{file_name}"

    async def poll(self, prompt_id, kind):
        return png()

    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    monkeypatch.setattr(ComfyUIClient, "poll", poll)
    img_headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "reuse-img-1"}
    created = await client.post(base + "/images/batch", headers=img_headers,
                                json={"sku": "TEST-ONLY", "image_count": 2})
    assert created.status_code == 202, created.text
    job_id = created.json()["data"]["job_id"]
    synced = await client.post(base + f"/jobs/{job_id}/sync", headers=img_headers)
    assert synced.status_code == 200 and synced.json()["data"]["status"] == "SUCCEEDED"
    assert len(submitted) == 2

    replay = await client.post(base + "/images/batch",
                               headers={**img_headers, "X-Idempotency-Key": "reuse-img-2"},
                               json={"sku": "TEST-ONLY", "image_count": 2})
    assert replay.status_code == 202
    assert replay.json()["data"]["reused"] is True
    assert len(submitted) == 2  # 复用后没有再调用云端


@pytest.mark.asyncio
@pytest.mark.parametrize("history,expected", [({}, None),
    ({"p": {"status": {"status_str": "error"}}}, "M7-4241"),
    ({"p": {"status": {"completed": True}, "outputs": {}}}, "M7-4241")])
async def test_comfy_history_branches(history, expected, monkeypatch):
    async def request(self, *args, **kwargs): return httpx.Response(200, json=history)
    monkeypatch.setattr(ComfyUIClient, "request", request)
    if expected:
        with pytest.raises(M7Error) as exc: await ComfyUIClient().poll("p", "IMAGE")
        assert exc.value.code == expected
    else: assert await ComfyUIClient().poll("p", "IMAGE") is None


@pytest.mark.asyncio
async def test_visual_invalid_media_records_failure_without_assets(aligned_ctx, monkeypatch):
    client, factory = aligned_ctx
    async def submit(self, graph): return "provider-id"
    async def upload_image(self, data, *, file_name): return f"test-input/{file_name}"
    async def poll(self, prompt_id, kind):
        raise M7Error("M7-4241", "invalid provider output", http_status=424)
    monkeypatch.setattr(ComfyUIClient, "submit", submit)
    monkeypatch.setattr(ComfyUIClient, "upload_image", upload_image)
    monkeypatch.setattr(ComfyUIClient, "poll", poll)
    headers = {"X-Actor-Role": "creator", "X-Idempotency-Key": "fail-test"}
    base = "/api/v1/orgs/test-org/m7"
    created = await client.post(base + "/images/batch", headers=headers, json={"sku": "TEST-ONLY"})
    job_id = created.json()["data"]["job_id"]
    synced = await client.post(base + f"/jobs/{job_id}/sync", headers=headers)
    assert synced.json()["data"]["status"] == "FAILED"
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(M7GenerationAsset).where(
            M7GenerationAsset.asset_slot.like("img_%"))) == 0


@pytest.mark.asyncio
async def test_jwt_revocation_and_live_role(aligned_ctx):
    from app.core.auth_rbac import issue_actor_jwt
    from app.modules.m8_org.models import M8UserAccount
    client, factory = aligned_ctx
    token = issue_actor_jwt("test-user", "creator", "test-org", "Test User")
    headers = {"Authorization": f"Bearer {token}"}
    url = "/api/v1/orgs/test-org/m7/copy/generate"
    missing = await client.post(url, headers=headers, json={"sku": "TEST-ONLY"})
    assert missing.status_code == 401
    async with factory() as session:
        session.add(M8UserAccount(user_id="test-user", org_id="test-org", display_name="Test User",
            role_code="manager", email="test@example.invalid", is_active=True))
        await session.commit()
    downgraded = await client.post(url, headers=headers, json={"sku": "TEST-ONLY"})
    assert downgraded.status_code == 403


@pytest.mark.asyncio
async def test_production_rejects_demo_headers(aligned_ctx, monkeypatch):
    client, _ = aligned_ctx
    monkeypatch.setenv("M7_ENV", "production")
    get_settings.cache_clear()
    result = await client.get("/api/v1/orgs/test-org/m7/products/available", headers={"X-Actor-Role": "creator"})
    assert result.status_code == 401
