from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image
import pytest

from app.core.config import Settings
from app.core.exceptions import M7Error
from app.modules.m7_content.adapters import comfy_cloud
from app.modules.m7_content.adapters.comfyui_client import ComfyUIClient


def test_explicit_local_url_takes_precedence():
    settings = Settings(_env_file=None, COMFYUI_BASE_URL="http://127.0.0.1:8188", COMFY_CLOUD_API_KEY="test")
    assert not settings.comfy_cloud_enabled
    settings.COMFYUI_BASE_URL = ""
    assert settings.comfy_cloud_enabled


def test_cloud_asset_passed_to_load_image_as_object():
    reference = {"__type": "core/ASSET", "info": {"id": "example-id"}}
    wf = {"1": {"class_type": "LoadImage", "inputs": {"image": "{{reference_image}}"}}}
    prepared = ComfyUIClient().prepare_workflow(wf, "", replacements={"reference_image": reference})
    assert prepared["1"]["inputs"]["image"] == reference
    assert wf["1"]["inputs"]["image"] == "{{reference_image}}"


@pytest.mark.parametrize("status", ["queued", "succeeded", "failed", "expired", "canceled"])
async def test_cloud_job_sync_uses_stored_cloud_id(status, monkeypatch):
    file = BytesIO()
    Image.new("RGB", (1, 1)).save(file, "PNG")
    data = file.getvalue()
    output = SimpleNamespace(type="image", to_bytes=AsyncMock(return_value=data))
    get_job = AsyncMock(return_value=SimpleNamespace(status=status, outputs=[output]))

    @asynccontextmanager
    async def client():
        yield SimpleNamespace(jobs=SimpleNamespace(get=get_job))

    monkeypatch.setattr(comfy_cloud, "cloud_client", client)
    poll = ComfyUIClient().poll("cloud:sample", "IMAGE")
    if status in {"failed", "expired", "canceled"}:
        with pytest.raises(M7Error, match=status):
            await poll
    else:
        result = await poll
        assert result == (data if status == "succeeded" else None)
    get_job.assert_awaited_once_with("sample")
    assert output.to_bytes.await_count == int(status == "succeeded")


async def test_check_script_treats_not_found_as_authenticated(monkeypatch, capsys):
    from comfy_sdk import NotFound

    from scripts import check_comfy_cloud

    calls = []

    async def probe(asset_id):
        calls.append(asset_id)
        raise NotFound("nothing here")

    @asynccontextmanager
    async def client():
        yield SimpleNamespace(assets=SimpleNamespace(get=probe), jobs=SimpleNamespace(get=probe))

    monkeypatch.setattr(check_comfy_cloud, "get_settings", lambda: SimpleNamespace(COMFYUI_BASE_URL=""))
    monkeypatch.setattr(check_comfy_cloud, "cloud_client", client)

    await check_comfy_cloud.main()

    out = capsys.readouterr().out
    assert "assets: authenticated" in out
    assert "jobs: authenticated" in out
    assert len(calls) == 2
