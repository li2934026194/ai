from functools import lru_cache
import re
from pathlib import Path
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


_SECRET_PATTERN = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|Bearer\s+[A-Za-z0-9._\-]+)", re.I)


def redact_secrets(text: str | None) -> str:
    if not text:
        return ""
    return _SECRET_PATTERN.sub("***REDACTED***", str(text))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    M7_ENV: str = "development"
    DATABASE_URL: str = "sqlite+aiosqlite:///./m7_dev.db"

    # 对象/文件存储（支持 local / minio / auto）
    STORAGE_BACKEND: str = "auto"
    STORAGE_ROOT: str = "./m7_storage"
    MINIO_ENDPOINT: str = ""
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "crosspilot-assets"
    MINIO_SECURE: bool = False

    # 缓存与异步任务队列（Redis + Celery）
    REDIS_URL: str = ""
    CELERY_BROKER_URL: str = ""
    CELERY_RESULT_BACKEND: str = ""

    # 向量检索（Milvus）
    VECTOR_BACKEND: str = "auto"
    MILVUS_URI: str = ""
    MILVUS_COLLECTION: str = "crosspilot_m1_products"

    # Vanna 2 智能问数 & ComfyUI 图像算力（按需配置外部地址）
    VANNA_BASE_URL: str = ""
    COMFYUI_BASE_URL: str = ""
    COMFY_CLOUD_API_KEY: SecretStr = SecretStr("")
    COMFYUI_IMAGE_CHECKPOINT: str = ""
    M7_ENABLE_DEMO_DATA: bool = False

    # 低成本联调：套图张数（1..5，正式验收为 5）与出图/出片分辨率缩放。
    # 缩放只影响使用 {{width}} / {{height}} 占位符的工作流；分辨率与帧率仍由工作流 JSON 决定。
    M7_IMAGE_BATCH_COUNT: int = 5
    M7_IMAGE_SCALE: float = 1.0
    M7_VIDEO_SCALE: float = 1.0
    # 短视频按分镜逐段生成再用本机 FFmpeg 拼接：任何一段出错都只重做该段。
    M7_VIDEO_SEGMENT_MODE: bool = True

    # 默认云端大模型：阿里云百炼；允许本地无密钥时按双模式策略回退
    CLOUD_LLM_PROVIDER: str = "dashscope"
    DASHSCOPE_API_KEY: str = ""
    DASHSCOPE_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    DASHSCOPE_TEXT_MODEL: str = "qwen-plus"
    CONTENT_LLM_API_KEY: str = ""
    CONTENT_LLM_BASE_URL: str = "https://stariver.top/v1"
    CONTENT_LLM_MODEL: str = "deepseek-v4-pro"
    CONTENT_LLM_JSON_MODE: bool = True
    # 推理模型会把 token 花在 reasoning 上，正文可能为空；电商文案不需要思维链。
    CONTENT_LLM_DISABLE_THINKING: bool = True
    DASHSCOPE_IMAGE_MODEL: str = "wanx2.1-t2i-turbo"

    # 视频合成门禁
    FFMPEG_BIN: str = "ffmpeg"
    VIDEO_ENGINE_ENABLED: bool = True

    # 职责分离（禁自批）：默认严格开启
    M7_STRICT_SEPARATION_OF_DUTIES: bool = True
    M7_ENABLE_DEMO_ROLE_SWITCH: bool = True

    # 安全与跨域
    JWT_SECRET_KEY: str = "dev-local-placeholder-secret"
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def storage_path(self) -> Path:
        p = Path(self.STORAGE_ROOT)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def comfy_cloud_enabled(self) -> bool:
        return not self.COMFYUI_BASE_URL.strip() and bool(self.COMFY_CLOUD_API_KEY.get_secret_value().strip())

    @property
    def dashscope_configured(self) -> bool:
        return bool(self.DASHSCOPE_API_KEY and self.DASHSCOPE_API_KEY.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
