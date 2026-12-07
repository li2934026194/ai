"""Comfy Cloud v2 transport for the existing M7 media jobs."""
from contextlib import asynccontextmanager
import os

from comfy_sdk import (
    AsyncComfy, COMFY_CLOUD_BASE_URL, ComfyError, Forbidden, InsufficientCredits,
    InvalidWorkflow, NotFound, Unauthorized,
)
import httpx

from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m7_content.domain.media_bytes import validate_media


@asynccontextmanager
async def cloud_client():
    key = get_settings().COMFY_CLOUD_API_KEY.get_secret_value().strip()
    if not key:
        raise M7Error("M7-5031", "尚未配置 Comfy Cloud API Key", http_status=503)
    # AsyncComfy reads this process variable even when given an explicit key.
    target = os.environ.get("COMFY_BASE_URL", "").strip().rstrip("/")
    if target and target != COMFY_CLOUD_BASE_URL.rstrip("/"):
        raise M7Error("M7-5031", "Comfy Cloud 模式要求 SDK 连接官方服务，请检查 COMFY_BASE_URL", http_status=503)
    try:
        async with AsyncComfy(api_key=key) as client:
            yield client
    except (Unauthorized, Forbidden) as exc:
        raise M7Error("M7-5031", f"Comfy Cloud 拒绝访问，请核对 API Key 和订阅权限（{exc}）", http_status=503) from exc
    except InsufficientCredits as exc:
        raise M7Error("M7-4241", f"Comfy Cloud 积分不足（{exc}）", http_status=424) from exc
    except (InvalidWorkflow, NotFound) as exc:
        raise M7Error("M7-4241", f"Comfy Cloud 工作流无效或任务、素材不存在（{exc}）", http_status=424) from exc
    except (ComfyError, httpx.HTTPError) as exc:
        raise M7Error(
            "M7-5031",
            f"Comfy Cloud 请求失败，请检查服务连接或账号权限（{str(exc) or type(exc).__name__}）",
            http_status=503,
        ) from exc


async def upload_image(data, name, mime):
    async with cloud_client() as client:
        asset = client.assets.from_bytes(data, filename=name, content_type=mime)
        return await asset.as_reference()


async def submit(graph):
    async with cloud_client() as client:
        job = await client.submit(client.workflows.from_json(graph))
        return f"cloud:{job.id}"


async def poll(job_id, kind):
    async with cloud_client() as client:
        job = await client.jobs.get(job_id)
        if job.status in {"queued", "running", "canceling"}:
            return None
        if job.status != "succeeded":
            raise M7Error("M7-4241", f"Comfy Cloud 任务未完成（{job.status}）", http_status=424)
        # Cloud 把 mp4 输出也标成 type="image"，只能按字节魔数判断，不能信 type 字段。
        candidates = sorted(job.outputs, key=lambda item: item.type != kind.lower())
        for output in candidates:
            try:
                data = await output.to_bytes()
            except (ComfyError, httpx.HTTPError):
                continue
            try:
                validate_media(data, kind=kind)
            except M7Error:
                continue
            return data
        raise M7Error("M7-4241", "Comfy Cloud 已完成任务，但没有有效的目标媒体", http_status=424)
