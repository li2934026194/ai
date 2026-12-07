from fastapi import APIRouter, Body, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.exceptions import build_envelope
from app.core.tenant import OrgContext, get_org_context
from app.modules.m7_content.schemas import (
    AplusGenerateReq,
    VideoGenerateReq,
    VideoSegmentEditReq,
    normalize_platform,
)

from .dependencies import _idemp, _trace, video_aplus_svc, visual_svc

router = APIRouter()

@router.post("/videos/generate", status_code=202)
async def generate_video(
    request: Request,
    req: VideoGenerateReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await visual_svc.submit(
        session,
        org_id=org_ctx.org_id,
        req=req,
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
        video=True,
    )
    return build_envelope(message="短视频任务已提交，等待真实生成结果", data=data, trace_id=_trace(request))


# 14. PUT /videos/segments/{seg_idx}

@router.put("/videos/segments/{seg_idx}")
async def edit_video_segment(
    request: Request,
    seg_idx: int,
    req: VideoSegmentEditReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await video_aplus_svc.edit_segment(
        session,
        org_id=org_ctx.org_id,
        seg_idx=seg_idx,
        req=req,
        actor=actor,
        trace_id=_trace(request),
    )
    return build_envelope(message="分镜配置已更新", data=data, trace_id=_trace(request))


# 15. POST /videos/segments/{seg_idx}/regenerate

@router.post("/videos/segments/{seg_idx}/regenerate", status_code=202)
async def regenerate_video_segment(
    request: Request,
    seg_idx: int,
    sku: str = Body(..., embed=True),
    platform: str = Body(default="amazon_us", embed=True),
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await visual_svc.submit_video_segment_edit(
        session,
        org_id=org_ctx.org_id,
        seg_idx=seg_idx,
        sku=sku,
        platform=normalize_platform(platform),
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
    )
    return build_envelope(message=f"第 {seg_idx + 1} 段分镜重做任务已提交", data=data, trace_id=_trace(request))


# 16. POST /aplus/generate

@router.post("/aplus/generate")
async def generate_aplus(
    request: Request,
    req: AplusGenerateReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await video_aplus_svc.generate_aplus(
        session,
        org_id=org_ctx.org_id,
        req=req,
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
    )
    return build_envelope(message="A+ 图文详情长页组装完成", data=data, trace_id=_trace(request))


# 17. GET /compliance/matrix
