from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.exceptions import build_envelope
from app.core.tenant import OrgContext, get_org_context
from app.modules.m7_content.schemas import (
    ImageBatchReq,
    ImageSlotActionReq,
    IptcVerifyReq,
    ProductReferenceUploadReq,
)

from .dependencies import _idemp, _trace, image_svc, visual_svc

router = APIRouter()


@router.post("/images/reference", status_code=status.HTTP_201_CREATED)
async def upload_product_reference(
    request: Request,
    req: ProductReferenceUploadReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await visual_svc.upload_reference(
        session,
        org_id=org_ctx.org_id,
        req=req,
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
    )
    return build_envelope(message="商品参考图已保存", data=data, trace_id=_trace(request))

@router.post("/images/batch", status_code=status.HTTP_202_ACCEPTED)
async def submit_image_batch(
    request: Request,
    req: ImageBatchReq,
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
    )
    return build_envelope(message="已提交 1+4 套图生成任务", data=data, trace_id=_trace(request))


# 8. GET /engines/status

@router.get("/engines/status")
async def get_engines_status(
    request: Request,
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await image_svc.get_engines_status(session, org_ctx.org_id)
    return build_envelope(data=data, trace_id=_trace(request))


# 9. POST /jobs/{job_id}/sync

@router.post("/jobs/{job_id}/sync")
async def sync_image_job(
    request: Request,
    job_id: str,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await visual_svc.sync(
        session, org_id=org_ctx.org_id, job_id=job_id, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(data=data, trace_id=_trace(request))


# 10. POST /images/slots/{slot_idx}/regenerate

@router.post("/images/slots/{slot_idx}/regenerate", status_code=status.HTTP_202_ACCEPTED)
async def regenerate_image_slot(
    request: Request,
    slot_idx: int,
    req: ImageSlotActionReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await visual_svc.submit_slot_edit(
        session,
        org_id=org_ctx.org_id,
        slot_idx=slot_idx,
        req=req,
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
        operation="REGENERATE",
    )
    return build_envelope(message=f"图位 img_{slot_idx} 单图重绘任务已提交", data=data, trace_id=_trace(request))


# 11. POST /images/slots/{slot_idx}/inpaint

@router.post("/images/slots/{slot_idx}/inpaint", status_code=status.HTTP_202_ACCEPTED)
async def inpaint_image_slot(
    request: Request,
    slot_idx: int,
    req: ImageSlotActionReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await visual_svc.submit_slot_edit(
        session,
        org_id=org_ctx.org_id,
        slot_idx=slot_idx,
        req=req,
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
        operation="INPAINT",
    )
    return build_envelope(message=f"图位 img_{slot_idx} 局部修改任务已提交", data=data, trace_id=_trace(request))


# 12. POST /images/iptc/verify

@router.post("/images/iptc/verify")
async def verify_iptc(
    request: Request,
    req: IptcVerifyReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:compliance:run")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await image_svc.verify_or_repair_iptc(
        session, org_id=org_ctx.org_id, req=req, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(data=data, trace_id=_trace(request))


# 13. POST /videos/generate
