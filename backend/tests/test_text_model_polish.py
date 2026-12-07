import json
import pytest
import httpx
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m7_content.adapters import text_model_polisher
from tests.test_m7_teacher_alignment import aligned_ctx

def test_output_blocks_new_numbers_and_claims():
    for text in ["capacity 999 litres", "waterproof", "终身质保"]:
        with pytest.raises(M7Error): text_model_polisher.check_output(text, "容量18升")
    text_model_polisher.check_output("18 litres", "18升")

@pytest.mark.asyncio
async def test_missing_key_does_not_call_network(monkeypatch):
    monkeypatch.setenv("CONTENT_LLM_API_KEY", "")
    get_settings.cache_clear()
    with pytest.raises(M7Error) as exc:
        await text_model_polisher.polish({}, [], lang="en-US", slot="copy_title", platform="amazon_us")
    assert exc.value.code == "M7-5033"
    get_settings.cache_clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["success", "unauthorized", "malformed", "timeout"])
async def test_text_model_transport_contract(monkeypatch, mode):
    monkeypatch.setenv("CONTENT_LLM_API_KEY", "test-placeholder-not-real")
    monkeypatch.setenv("CONTENT_LLM_BASE_URL", "https://stariver.top/v1")
    monkeypatch.setenv("CONTENT_LLM_MODEL", "deepseek-v4-pro")
    get_settings.cache_clear()
    async def post(self, url, **kwargs):
        assert url.endswith("/chat/completions")
        assert url == "https://stariver.top/v1/chat/completions"
        assert kwargs["json"]["model"] == "deepseek-v4-pro"
        assert kwargs["json"]["response_format"] == {"type":"json_object"}
        request = httpx.Request("POST", url)
        if mode == "timeout": raise httpx.ReadTimeout("timeout", request=request)
        if mode == "unauthorized": return httpx.Response(401, request=request)
        content = json.dumps({"variants":[{"variant_idx":i,"text":"Storage box"} for i in range(3)]}) if mode == "success" else "invalid"
        return httpx.Response(200, request=request, json={"choices":[{"message":{"content":content}}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    try:
        if mode == "success":
            result=await text_model_polisher.polish({"name":"收纳盒"},[],lang="en-US",slot="copy_title",platform="amazon_us")
            assert len(result)==3
        else:
            with pytest.raises(M7Error) as error:
                await text_model_polisher.polish({},[],lang="en-US",slot="copy_title",platform="amazon_us")
            assert error.value.code=="M7-5033"
            assert "test-placeholder" not in error.value.message
    finally: get_settings.cache_clear()

@pytest.mark.asyncio
async def test_polish_keeps_original_and_reuses_result(aligned_ctx, monkeypatch):
    client, _ = aligned_ctx
    calls = []
    async def fake(facts, drafts, **kwargs):
        calls.append(facts)
        return [{"variant_idx": i, "text": f"Test storage box variant"} for i in range(3)]
    monkeypatch.setattr(text_model_polisher, "polish", fake)
    headers={"X-Actor-Role":"creator", "X-Actor-Id":"test-creator", "X-Idempotency-Key":"polish-test"}
    base="/api/v1/orgs/test-org/m7"
    response=await client.post(base+"/copy/generate",headers=headers,json={"sku":"TEST-ONLY"})
    original=response.json()["data"]["variants"]
    job_id=response.json()["data"]["job_id"]
    result=await client.post(base+f"/copy/jobs/{job_id}/polish",headers=headers)
    assert result.status_code==200, result.text
    variants=result.json()["data"]["variants"]
    assert len(variants)==3
    assert variants[0]["orig_content_json"]==original[0]["orig_content_json"]
    assert variants[0]["content_json"]["source"]=="llm_polished"
    repeated=await client.post(base+f"/copy/jobs/{job_id}/polish",headers=headers)
    assert repeated.json()["data"]["reused"] and len(calls)==1
    forbidden=await client.post(base+f"/copy/jobs/{job_id}/polish",headers={"X-Actor-Role":"manager"})
    assert forbidden.status_code==403

@pytest.mark.asyncio
async def test_polish_failure_keeps_saved_drafts(aligned_ctx, monkeypatch):
    client, factory=aligned_ctx
    async def fail(*args,**kwargs): raise M7Error("M7-5033","文案模型不可用",http_status=503)
    monkeypatch.setattr(text_model_polisher,"polish",fail)
    headers={"X-Actor-Role":"creator","X-Idempotency-Key":"fail-polish"}
    base="/api/v1/orgs/test-org/m7"
    response=await client.post(base+"/copy/generate",headers=headers,json={"sku":"TEST-ONLY"})
    job=response.json()["data"]["job_id"]
    failed=await client.post(base+f"/copy/jobs/{job}/polish",headers=headers)
    assert failed.status_code==503
    replay=await client.post(base+"/copy/generate",headers=headers,json={"sku":"TEST-ONLY"})
    for before, after in zip(response.json()["data"]["variants"], replay.json()["data"]["variants"]):
        for key in ["asset_id", "content_json", "orig_content_json", "version"]:
            assert before[key] == after[key]


@pytest.mark.asyncio
async def test_translation_preview_is_read_only(aligned_ctx, monkeypatch):
    client, _ = aligned_ctx
    async def fake_translate(text):
        assert text
        return "仅供学生查看的中文译文"
    monkeypatch.setattr(text_model_polisher, "translate_preview", fake_translate)
    base = "/api/v1/orgs/test-org/m7"
    created = await client.post(base + "/copy/generate", headers={"X-Actor-Role": "creator", "X-Idempotency-Key": "preview-translation"}, json={"sku": "TEST-ONLY"})
    assert created.status_code == 200, created.text
    asset = created.json()["data"]["variants"][0]
    preview = await client.post(base + f"/copy/assets/{asset['asset_id']}/translate-preview", headers={"X-Actor-Role": "creator"})
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert data["translation_zh"] == "仅供学生查看的中文译文"
    assert data["version"] == asset["version"]
    assert "translation_zh" not in asset["content_json"]


def test_polished_listing_rejects_mixed_language_and_incomplete_bullets():
    import json
    mixed = json.dumps({"variants": [{"variant_idx": i, "text": "English 标题"} for i in range(3)]})
    with pytest.raises(ValueError, match="English-only"):
        text_model_polisher._parse_variants(mixed, "verified facts", "copy_title")
    short = json.dumps({"variants": [{"variant_idx": i, "text": "Only one point"} for i in range(3)]})
    with pytest.raises(ValueError, match="five English bullet"):
        text_model_polisher._parse_variants(short, "verified facts", "copy_bullets")


@pytest.mark.asyncio
async def test_recent_candidates_restore_after_refresh(aligned_ctx, monkeypatch):
    client, _ = aligned_ctx
    base = "/api/v1/orgs/test-org/m7"
    created = await client.post(base + "/copy/generate", headers={"X-Actor-Role": "creator", "X-Idempotency-Key": "restore-candidates"}, json={"sku": "TEST-ONLY", "asset_slot": "copy_title"})
    assert created.status_code == 200, created.text
    async def fake_polish(facts, drafts, **kwargs):
        return [{"variant_idx": i, "text": "Storage organizer"} for i in range(3)]
    monkeypatch.setattr(text_model_polisher, "polish", fake_polish)
    polished = await client.post(base + f"/copy/jobs/{created.json()['data']['job_id']}/polish", headers={"X-Actor-Role": "creator"})
    assert polished.status_code == 200, polished.text
    found = await client.get(base + "/copy/candidates", headers={"X-Actor-Role": "creator"}, params={"sku": "TEST-ONLY", "platform": "amazon_us"})
    assert found.status_code == 200, found.text
    candidates = found.json()["data"]["slots"]["copy_title"]
    assert len(candidates) == 3
    assert candidates[0]["job_id"] == created.json()["data"]["job_id"]


def test_search_terms_require_compact_generic_english():
    long_form = json.dumps({"variants": [{"variant_idx": i, "text": "Amazon Essentials travel packing cubes.\nGreat for trips"} for i in range(3)]})
    with pytest.raises(ValueError, match="search terms"):
        text_model_polisher._parse_variants(long_form, json.dumps({"brand": "Amazon Essentials"}), "copy_kw")
    clean = json.dumps({"variants": [{"variant_idx": i, "text": "travel packing cubes organizer luggage polyester mesh"} for i in range(3)]})
    assert len(text_model_polisher._parse_variants(clean, json.dumps({"brand": "Amazon Essentials"}), "copy_kw")) == 3
