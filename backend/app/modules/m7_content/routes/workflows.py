import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.exceptions import M7Error, build_envelope
from app.core.tenant import OrgContext, get_org_context
from app.modules.m7_content.models import M7GenerationJob, M7WorkflowRegistry
from app.modules.m7_content.schemas import WorkflowPublishReq

from .dependencies import _trace, visual_svc

router = APIRouter()

@router.post("/workflows", status_code=201)
async def publish_workflow(req: WorkflowPublishReq, request: Request,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:rule:maintain")),
    session: AsyncSession = Depends(get_db_session)):
    if not req.api_graph:
        raise M7Error("M7-4221", "ComfyUI 工作流发布必须提供 API 格式工作流图", http_status=422)
    required = {
        "MAIN_IMAGE": {"reference_image"},
        "IMAGE_EDIT": {"reference_image", "image", "mask"},
        "SHORT_VIDEO": {f"image_{idx}" for idx in range(5)},
        "VIDEO_SEGMENT": {"image"},
    }[req.purpose]
    visual_svc.client.prepare_workflow(
        req.api_graph,
        "",
        require_prompt=True,
        required_placeholders=required,
    )
    wf = M7WorkflowRegistry(workflow_id=f"wf_{uuid.uuid4().hex[:20]}", org_id=org_ctx.org_id,
        purpose=req.purpose, version=req.version, adapter_type="COMFYUI", status="PUBLISHED",
        config_json={"api_graph": req.api_graph, "published_by": actor.user_id})
    session.add(wf)
    await write_audit_event(
        session,
        org_id=org_ctx.org_id,
        action="COMFYUI_WORKFLOW_PUBLISHED",
        actor_id=actor.user_id,
        actor_role=actor.role,
        ok=True,
        sentence_zh=f"{actor.display_name} 发布了 {req.purpose} ComfyUI 工作流 v{req.version}",
        payload={"workflow_id": wf.workflow_id, "purpose": req.purpose, "version": req.version},
        trace_id=_trace(request),
    )
    await session.commit()
    return build_envelope(data={"workflow_id": wf.workflow_id, "version": wf.version}, trace_id=_trace(request))

@router.get("/jobs")
async def list_jobs(request: Request, sku: str | None = Query(default=None),
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session)):
    query = select(M7GenerationJob).where(M7GenerationJob.org_id == org_ctx.org_id)
    if sku: query = query.where(M7GenerationJob.sku == sku)
    rows = (await session.scalars(query.order_by(M7GenerationJob.created_at.desc()).limit(50))).all()
    return build_envelope(data={"items": [visual_svc.result(row) for row in rows]}, trace_id=_trace(request))


def _trace(request: Request) -> str:
    return getattr(request.state, "trace_id", "")


def _idemp(val: str | None) -> str:
    return val.strip() if val and val.strip() else f"auto_{uuid.uuid4().hex[:16]}"


# 1. GET /products/available
