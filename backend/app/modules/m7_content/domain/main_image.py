"""主图规范化：电商主图必须纯白底、主体占满画幅（美国站合规硬门槛）。"""
import io

import numpy as np
from PIL import Image

from app.core.exceptions import M7Error

_WHITE_FLOOR = 240  # 三个通道都不低于该值即视为背景白
_DEFAULT_SIZE = 1000
_DEFAULT_FILL = 0.88  # 主体最长边占画幅比例，略高于 85% 阈值留出余量


def normalize_main_image(
    data: bytes, *, size: int = _DEFAULT_SIZE, fill: float = _DEFAULT_FILL
) -> bytes:
    """把生成图压成纯白底、主体居中的方形主图；失败时抛错，不静默返回坏图。"""
    try:
        with Image.open(io.BytesIO(data)) as source:
            image = source.convert("RGB")
    except (OSError, ValueError) as exc:
        raise M7Error("M7-4241", "主图规范化失败：图片无法解码", http_status=424) from exc

    pixels = np.array(image)
    background = pixels.min(axis=2) >= _WHITE_FLOOR
    pixels[background] = 255
    subject = ~background
    rows = np.flatnonzero(subject.any(axis=1))
    cols = np.flatnonzero(subject.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        # 纯白图没有主体可规范化；原样返回，交给合规检查去判失败，避免吞掉真实问题。
        return data

    top, bottom = int(rows[0]), int(rows[-1]) + 1
    left, right = int(cols[0]), int(cols[-1]) + 1
    cropped = Image.fromarray(pixels[top:bottom, left:right])

    longest = max(cropped.size)
    scale = (size * fill) / longest
    resized = cropped.resize(
        (max(1, round(cropped.width * scale)), max(1, round(cropped.height * scale))),
        Image.LANCZOS,
    )
    canvas = Image.new("RGB", (size, size), (255, 255, 255))
    canvas.paste(
        resized,
        ((size - resized.width) // 2, (size - resized.height) // 2),
    )

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    result = out.getvalue()
    if not result:
        raise M7Error("M7-4241", "主图规范化失败：输出为空", http_status=424)
    return result
