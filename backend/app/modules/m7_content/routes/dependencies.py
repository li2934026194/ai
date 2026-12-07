import uuid

from fastapi import Request

from app.modules.m7_content.services.compliance_service import ComplianceService
from app.modules.m7_content.services.copy_service import CopyService
from app.modules.m7_content.services.image_service import ImageService
from app.modules.m7_content.services.video_aplus_service import VideoAplusService
from app.modules.m7_content.services.visual_service import VisualService

copy_svc = CopyService()
image_svc = ImageService()
video_aplus_svc = VideoAplusService()
compliance_svc = ComplianceService()
visual_svc = VisualService()


def _trace(request: Request) -> str:
    return getattr(request.state, "trace_id", "")


def _idemp(value: str | None) -> str:
    return value.strip() if value and value.strip() else f"auto_{uuid.uuid4().hex[:16]}"
