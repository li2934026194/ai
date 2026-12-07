"""ComfyUI queue transport. Dependency failures must never become mock successes."""
from copy import deepcopy
from pathlib import PurePosixPath
import re
import uuid
import httpx
from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m7_content.adapters import comfy_cloud
from app.modules.m7_content.domain.media_bytes import validate_media


class ComfyUIClient:
    @staticmethod
    def response_json(response, message):
        try:
            return response.json()
        except ValueError as exc:
            raise M7Error("M7-5031", message, http_status=503) from exc

    async def request(self, method, path, **kwargs):
        base = get_settings().COMFYUI_BASE_URL.strip().rstrip("/")
        if not base:
            raise M7Error("M7-5031", "尚未配置 ComfyUI，请先安装服务和模型", http_status=503)
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                result = await client.request(method, base + path, **kwargs)
                result.raise_for_status()
                return result
        except httpx.HTTPError as exc:
            raise M7Error("M7-5031", "ComfyUI 请求失败，请检查服务、模型和工作流", http_status=503) from exc

    async def upload_image(self, data: bytes, *, file_name: str) -> str | dict:
        """Return the local LoadImage path or a Cloud v2 asset reference."""
        mime, _, _ = validate_media(data, kind="IMAGE")
        suffix = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime)
        if not suffix:
            raise M7Error("M7-4221", "ComfyUI 参考图仅支持 PNG、JPEG、WebP", http_status=422)
        safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", PurePosixPath(file_name).stem)[:40] or "image"
        safe_name = f"{safe_stem}_{uuid.uuid4().hex}{suffix}"
        if get_settings().comfy_cloud_enabled:
            return await comfy_cloud.upload_image(data, safe_name, mime)
        response = await self.request(
            "POST",
            "/upload/image",
            data={"type": "input", "overwrite": "false"},
            files={"image": (safe_name, data, mime)},
        )
        result = self.response_json(response, "ComfyUI 图片上传返回了无效结果")
        if not isinstance(result, dict) or not isinstance(result.get("name"), str):
            raise M7Error("M7-5031", "ComfyUI 未返回上传图片名称", http_status=503)
        name = result["name"]
        subfolder = result.get("subfolder") or ""
        if not isinstance(subfolder, str) or ".." in PurePosixPath(subfolder).parts:
            raise M7Error("M7-5031", "ComfyUI 返回了无效的图片路径", http_status=503)
        return f"{subfolder.strip('/')}/{name}" if subfolder.strip("/") else name

    def prepare_workflow(
        self,
        graph,
        prompt,
        *,
        require_prompt=False,
        replacements: dict[str, str | int | float | dict] | None = None,
        required_placeholders: set[str] | None = None,
    ):
        if not isinstance(graph, dict) or not graph:
            raise M7Error("M7-4221", "工作流必须为 ComfyUI API 格式节点对象", http_status=422)
        graph = deepcopy(graph)
        has_prompt = False
        placeholders = set()
        for node in graph.values():
            if not isinstance(node, dict) or not node.get("class_type") or not isinstance(node.get("inputs"), dict):
                raise M7Error("M7-4221", "工作流节点缺少 class_type/inputs", http_status=422)
            for key, value in node["inputs"].items():
                if isinstance(value, str):
                    has_prompt = has_prompt or "{{prompt}}" in value
                    placeholders.update(
                        token.split("}}", 1)[0]
                        for token in value.split("{{")[1:]
                        if "}}" in token
                    )
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and value[0] not in graph:
                    raise M7Error("M7-4221", "工作流引用不存在的节点", http_status=422)
        if require_prompt and not has_prompt:
            raise M7Error("M7-4221", "工作流必须在文本输入中包含 {{prompt}} 占位符", http_status=422)
        missing = (required_placeholders or set()) - placeholders
        if missing:
            names = ", ".join(f"{{{{{name}}}}}" for name in sorted(missing))
            raise M7Error("M7-4221", f"工作流缺少必需占位符：{names}", http_status=422)
        values = {"prompt": prompt, **(replacements or {})}
        for node in graph.values():
            for key, value in node["inputs"].items():
                if isinstance(value, str):
                    for token, replacement in values.items():
                        placeholder = "{{" + token + "}}"
                        if value == placeholder and not isinstance(replacement, str):
                            value = replacement
                            break
                        if isinstance(replacement, dict) and placeholder in value:
                            raise M7Error("M7-4221", "云端素材占位符必须独占节点输入值", http_status=422)
                        value = value.replace(placeholder, str(replacement))
                    if not isinstance(value, str):
                        node["inputs"][key] = value
                        continue
                    if replacements and re.search(r"\{\{[A-Za-z0-9_]+\}\}", value):
                        raise M7Error("M7-4221", "工作流包含未配置的占位符", http_status=422)
                    node["inputs"][key] = value
        return graph

    async def submit(self, graph):
        if get_settings().comfy_cloud_enabled:
            return await comfy_cloud.submit(graph)
        response = await self.request(
            "POST", "/prompt", json={"prompt": graph, "client_id": uuid.uuid4().hex}
        )
        result = self.response_json(response, "ComfyUI 返回了无效的任务提交结果")
        if not isinstance(result, dict):
            raise M7Error("M7-5031", "ComfyUI 返回了无效的任务提交结果", http_status=503)
        if result.get("node_errors") or not result.get("prompt_id"):
            raise M7Error("M7-4241", "ComfyUI 拒绝工作流或未返回任务标识", http_status=424)
        return str(result["prompt_id"])

    async def poll(self, prompt_id, kind):
        if prompt_id.startswith("cloud:"):
            return await comfy_cloud.poll(prompt_id.removeprefix("cloud:"), kind)
        response = await self.request("GET", f"/history/{prompt_id}")
        payload = self.response_json(response, "ComfyUI 返回了无效的任务状态")
        if not isinstance(payload, dict):
            raise M7Error("M7-5031", "ComfyUI 返回了无效的任务状态", http_status=503)
        history = payload.get(prompt_id)
        if not history: return None
        if not isinstance(history, dict):
            raise M7Error("M7-5031", "ComfyUI 返回了无效的任务历史", http_status=503)
        status = history.get("status") or {}
        if not isinstance(status, dict):
            raise M7Error("M7-5031", "ComfyUI 返回了无效的任务状态", http_status=503)
        messages = status.get("messages") or []
        if status.get("status_str") == "error" or any(m and m[0] == "execution_error" for m in messages):
            raise M7Error("M7-4241", "ComfyUI 节点执行失败，请查看服务日志", http_status=424)
        outputs = history.get("outputs") or {}
        if not isinstance(outputs, dict):
            raise M7Error("M7-5031", "ComfyUI 返回了无效的输出记录", http_status=503)
        for output in outputs.values():
            if not isinstance(output, dict):
                continue
            for key in ("images", "gifs", "videos"):
                for item in output.get(key) or []:
                    if not item.get("filename"): continue
                    response = await self.request("GET", "/view", params={"filename": item["filename"],
                        "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")})
                    try: validate_media(response.content, kind=kind)
                    except M7Error: continue
                    return response.content
        if status.get("completed") or status.get("status_str") == "success":
            raise M7Error("M7-4241", "ComfyUI 已结束但没有用途匹配的有效媒体", http_status=424)
        return None
