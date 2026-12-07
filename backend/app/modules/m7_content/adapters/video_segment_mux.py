"""Replaces one generated video segment while retaining the other source frames."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m7_content.domain.media_bytes import validate_media


class VideoSegmentMux:
    async def inspect(self, data: bytes) -> dict:
        return await asyncio.to_thread(self._inspect_sync, data)

    async def concat(self, parts: list[bytes]) -> bytes:
        """Stitch storyboard segments back into one film; each part stays independently regenerable."""
        return await asyncio.to_thread(self._concat_sync, parts)

    def _concat_sync(self, parts: list[bytes]) -> bytes:
        if len(parts) < 2:
            raise M7Error("M7-4001", "至少需要两段分镜视频才能拼接", http_status=400)
        for part in parts:
            validate_media(part, kind="VIDEO")
        if not get_settings().VIDEO_ENGINE_ENABLED:
            raise M7Error("M7-5031", "视频拼接未启用", http_status=503)
        ffmpeg, ffprobe = self._tools()

        with tempfile.TemporaryDirectory(prefix="m7-concat-") as temp_dir:
            root = Path(temp_dir)
            paths = []
            for idx, data in enumerate(parts):
                path = root / f"part_{idx}.mp4"
                path.write_bytes(data)
                paths.append(path)
            first = self._probe(ffprobe, paths[0])
            width = int(first["width"]) - (int(first["width"]) % 2)
            height = int(first["height"]) - (int(first["height"]) % 2)
            if width < 2 or height < 2:
                raise M7Error("M7-4241", "分镜画面尺寸无效", http_status=424)
            filters = []
            labels = []
            for idx, path in enumerate(paths):
                meta = self._probe(ffprobe, path)
                if abs(meta["width"] / meta["height"] - width / height) > 0.01:
                    raise M7Error("M7-4241", "分镜画幅比例不一致，无法拼接", http_status=424)
                filters.append(
                    f"[{idx}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                    "fps=30,setsar=1,format=yuv420p"
                    f"[v{idx}]"
                )
                labels.append(f"[v{idx}]")
            filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0[outv]")
            output_path = root / "output.mp4"
            command = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y"]
            for path in paths:
                command.extend(["-i", str(path)])
            command.extend([
                "-filter_complex", ";".join(filters), "-map", "[outv]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-movflags", "+faststart", str(output_path),
            ])
            result = self._run_process(command, timeout=600, operation="分镜视频拼接")
            if result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
                detail = (result.stderr or "FFmpeg 未生成输出").strip()[-500:]
                raise M7Error("M7-4241", f"分镜拼接失败：{detail}", http_status=424)
            return output_path.read_bytes()

    async def replace(self, original: bytes, replacement: bytes, *, start_sec: float, duration_sec: float) -> bytes:
        return await asyncio.to_thread(
            self._replace_sync,
            original,
            replacement,
            start_sec,
            duration_sec,
        )

    def _replace_sync(self, original: bytes, replacement: bytes, start_sec: float, duration_sec: float) -> bytes:
        validate_media(original, kind="VIDEO")
        validate_media(replacement, kind="VIDEO")
        settings = get_settings()
        if not settings.VIDEO_ENGINE_ENABLED:
            raise M7Error("M7-5031", "分镜合成未启用；旧视频保持不变", http_status=503)
        ffmpeg, ffprobe = self._tools()

        with tempfile.TemporaryDirectory(prefix="m7-segment-") as temp_dir:
            root = Path(temp_dir)
            source_path = root / "source.mp4"
            segment_path = root / "replacement.mp4"
            output_path = root / "output.mp4"
            source_path.write_bytes(original)
            segment_path.write_bytes(replacement)
            source_meta = self._probe(ffprobe, source_path)
            segment_meta = self._probe(ffprobe, segment_path)
            width = int(source_meta["width"]) - (int(source_meta["width"]) % 2)
            height = int(source_meta["height"]) - (int(source_meta["height"]) % 2)
            source_duration = float(source_meta["duration"])
            segment_duration = float(segment_meta["duration"])
            if width < 2 or height < 2 or duration_sec <= 0 or start_sec < 0:
                raise M7Error("M7-4241", "源视频或分镜时间范围无效；旧视频保持不变", http_status=424)
            if start_sec + duration_sec > source_duration + 0.25:
                raise M7Error("M7-4241", "当前视频时长与分镜脚本不一致；旧视频保持不变", http_status=424)
            if abs(segment_duration - duration_sec) > 0.25:
                raise M7Error("M7-4241", "ComfyUI 分镜输出时长与目标分段不一致；旧视频保持不变", http_status=424)

            replacement_end = min(start_sec + duration_sec, source_duration)
            start = f"{start_sec:.3f}"
            end = f"{replacement_end:.3f}"
            duration = f"{duration_sec:.3f}"
            normalize = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                "fps=30,setsar=1,format=yuv420p"
            )
            filters = []
            pieces = []
            if start_sec > 0.001:
                filters.extend([
                    "[0:v]split=2[before_src][after_src]",
                    f"[before_src]trim=start=0:end={start},setpts=PTS-STARTPTS,{normalize}[before]",
                ])
                pieces.append("[before]")
                after_source = "[after_src]"
            else:
                after_source = "[0:v]"
            filters.append(
                f"[1:v]trim=duration={duration},setpts=PTS-STARTPTS,{normalize}[replacement]"
            )
            pieces.append("[replacement]")
            if source_duration - replacement_end > 0.001:
                filters.append(
                    f"{after_source}trim=start={end},setpts=PTS-STARTPTS,{normalize}[after]"
                )
                pieces.append("[after]")
            filters.append(f"{''.join(pieces)}concat=n={len(pieces)}:v=1:a=0[outv]")
            graph = ";".join(filters)
            command = [
                str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source_path), "-i", str(segment_path),
                "-filter_complex", graph, "-map", "[outv]", "-map", "0:a?",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-t", f"{source_duration:.3f}", str(output_path),
            ]
            result = self._run_process(command, timeout=600, operation="分镜视频编码")
            if result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
                detail = (result.stderr or "FFmpeg 未生成输出").strip()[-500:]
                raise M7Error("M7-4241", f"分镜拼接失败，旧视频保持不变：{detail}", http_status=424)
            output = output_path.read_bytes()
            validate_media(output, kind="VIDEO")
            return output

    def _inspect_sync(self, data: bytes) -> dict:
        validate_media(data, kind="VIDEO")
        self._tools()
        with tempfile.TemporaryDirectory(prefix="m7-video-probe-") as temp_dir:
            path = Path(temp_dir) / "video.mp4"
            path.write_bytes(data)
            result = self._probe(self._tools()[1], path)
        result["aspect_ratio"] = result["width"] / result["height"]
        return result

    @staticmethod
    def _tools() -> tuple[str, str]:
        settings = get_settings()
        ffmpeg = shutil.which(settings.FFMPEG_BIN) or (
            settings.FFMPEG_BIN if Path(settings.FFMPEG_BIN).is_file() else None
        )
        if not ffmpeg:
            raise M7Error("M7-5031", "未找到本机 FFmpeg，无法处理视频", http_status=503)
        ffmpeg_path = Path(ffmpeg)
        ffprobe_name = "ffprobe.exe" if ffmpeg_path.suffix.lower() == ".exe" else "ffprobe"
        ffprobe = shutil.which(ffprobe_name) or str(ffmpeg_path.with_name(ffprobe_name))
        if not Path(ffprobe).is_file():
            raise M7Error("M7-5031", "未找到与 FFmpeg 配套的 ffprobe，无法处理视频", http_status=503)
        return str(ffmpeg), str(ffprobe)

    @staticmethod
    def _probe(ffprobe: str, path: Path) -> dict:
        result = VideoSegmentMux._run_process(
            [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
            timeout=60,
            operation="ffprobe 视频检查",
        )
        if result.returncode != 0:
            detail = (result.stderr or "ffprobe 无法读取视频").strip()[-300:]
            raise M7Error("M7-4241", f"视频时长/尺寸读取失败：{detail}", http_status=424)
        try:
            payload = json.loads(result.stdout)
            stream = next(row for row in payload["streams"] if row.get("codec_type") == "video")
            duration = float(payload["format"]["duration"])
            width = int(stream["width"])
            height = int(stream["height"])
            if width < 2 or height < 2 or duration <= 0:
                raise ValueError("video metadata out of range")
            return {"width": width, "height": height, "duration": duration}
        except (ValueError, KeyError, StopIteration, TypeError) as exc:
            detail = (result.stderr or "ffprobe 无法读取视频").strip()[-300:]
            raise M7Error("M7-4241", f"视频时长/尺寸读取失败：{detail}", http_status=424) from exc

    @staticmethod
    def _run_process(command: list[str], *, timeout: int, operation: str):
        try:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise M7Error("M7-4241", f"{operation}超时；旧视频保持不变", http_status=424) from exc
        except OSError as exc:
            detail = str(exc).strip()[-300:]
            raise M7Error("M7-5031", f"无法启动本机媒体工具：{detail}", http_status=503) from exc
