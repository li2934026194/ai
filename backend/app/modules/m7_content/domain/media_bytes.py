"""Database media is authoritative; file reads are legacy compatibility only."""
import hashlib

from app.core.exceptions import M7Error
from app.core.storage import detect_magic_mime


def validate_media(data: bytes, *, kind: str) -> tuple[str, int, str]:
    mime = detect_magic_mime(data)
    allowed = {"image/png", "image/jpeg", "image/webp"} if kind == "IMAGE" else {"video/mp4"}
    if not data or mime not in allowed:
        raise M7Error("M7-4241", "生成输出为空或媒体类型与任务用途不匹配", http_status=424)
    if kind == "IMAGE":
        import io
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data)) as image:
                image.verify()
        except Exception as exc:
            raise M7Error("M7-4241", "图片无法解码", http_status=424) from exc
    return mime, len(data), hashlib.sha256(data).hexdigest()


def read_media(media, storage) -> bytes:
    data = media.file_data if media.file_data is not None else storage.read_bytes(media.storage_key)
    mime, size, sha = validate_media(data, kind=media.media_kind)
    if (mime, size, sha) != (media.mime_type, media.file_size, media.sha256):
        raise M7Error("M7-4242", "媒体大小、类型或 SHA256 校验失败", http_status=424)
    return data


def media_exists(media, storage) -> bool:
    try:
        return bool(read_media(media, storage))
    except M7Error:
        return False
