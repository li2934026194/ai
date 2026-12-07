from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.exceptions import build_envelope
from app.core.tenant import OrgContext, get_org_context
from app.modules.m7_content.schemas import CopyEditReq, CopyGenerateReq, CopyScanReq

from .dependencies import _idemp, _trace, copy_svc

router = APIRouter()

@router.post("/copy/generate")
async def generate_copy(
    request: Request,
    req: CopyGenerateReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
    x_idempotency_key: str | None = Header(default=None),
):
    data = await copy_svc.generate_copy(
        session,
        org_id=org_ctx.org_id,
        req=req,
        actor=actor,
        idempotency_key=_idemp(x_idempotency_key),
        trace_id=_trace(request),
    )
    return build_envelope(message="成功生成 3 组文案草稿", data=data, trace_id=_trace(request))


# 3. POST /copy/scan

@router.post("/copy/jobs/{job_id}/polish")
async def polish_copy(job_id: str, request: Request,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session)):
    data = await copy_svc.polish_job(session, org_id=org_ctx.org_id, job_id=job_id, actor=actor, trace_id=_trace(request))
    return build_envelope(message="文案模型润色完成，待人工复核", data=data, trace_id=_trace(request))

@router.post("/copy/assets/{asset_id}/translate-preview")
async def translate_copy_preview(
    asset_id: str, request: Request,
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    from sqlalchemy import select
    from app.core.exceptions import M7Error
    from app.modules.m7_content.models import M7GenerationAsset
    from app.modules.m7_content.adapters.text_model_polisher import translate_preview
    asset = await session.scalar(select(M7GenerationAsset).where(
        M7GenerationAsset.org_id == org_ctx.org_id,
        M7GenerationAsset.asset_id == asset_id,
        M7GenerationAsset.deleted_at.is_(None),
    ))
    if not asset or asset.asset_slot not in ("copy_title", "copy_bullets", "copy_desc", "copy_kw"):
        raise M7Error("M7-4041", "文案素材不存在", http_status=404)
    text = (asset.content_json or {}).get("text", "")
    if not text:
        raise M7Error("M7-4221", "文案内容为空", http_status=422)
    translation = await translate_preview(text)
    return build_envelope(data={"asset_id": asset.asset_id, "version": asset.version, "translation_zh": translation}, trace_id=_trace(request))

@router.get("/copy/candidates")
async def latest_copy_candidates(
    request: Request, sku: str, platform: str = "amazon_us",
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    from sqlalchemy import select
    from app.modules.m7_content.models import M7GenerationAsset, M7GenerationJob
    from app.modules.m7_content.schemas import CORE_COPY_SLOTS
    jobs = (await session.scalars(
        select(M7GenerationJob).where(
            M7GenerationJob.org_id == org_ctx.org_id,
            M7GenerationJob.sku == sku,
            M7GenerationJob.platform == platform,
            M7GenerationJob.job_type == "COPY",
            M7GenerationJob.status == "SUCCEEDED",
        ).order_by(M7GenerationJob.created_at.desc()).limit(100)
    )).all()
    slots = {}
    for job in jobs:
        slot = (job.params_json or {}).get("asset_slot")
        if slot not in CORE_COPY_SLOTS or slot in slots:
            continue
        assets = (await session.scalars(
            select(M7GenerationAsset).where(
                M7GenerationAsset.org_id == org_ctx.org_id,
                M7GenerationAsset.job_id == job.job_id,
                M7GenerationAsset.deleted_at.is_(None),
            ).order_by(M7GenerationAsset.variant_idx).limit(3)
        )).all()
        if len(assets) == 3 and all(asset.edit_status == "AI_POLISHED" for asset in assets):
            from app.modules.m7_content.services.copy_service import _asset_to_dict
            slots[slot] = [_asset_to_dict(asset) for asset in assets]
        if len(slots) == len(CORE_COPY_SLOTS):
            break
    return build_envelope(data={"slots": slots}, trace_id=_trace(request))


@router.post("/copy/scan")
async def scan_copy(
    request: Request,
    req: CopyScanReq,
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await copy_svc.scan_copy(session, org_id=org_ctx.org_id, req=req)
    return build_envelope(data=data, trace_id=_trace(request))


# 4. POST /copy/assets/{asset_id}/select

@router.post("/copy/assets/{asset_id}/select")
async def select_copy_asset(
    request: Request,
    asset_id: str,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await copy_svc.select_asset(
        session, org_id=org_ctx.org_id, asset_id=asset_id, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(message="已采纳写入交付清单", data=data, trace_id=_trace(request))


# 5. PUT /copy/assets/{asset_id}

@router.put("/copy/assets/{asset_id}")
async def edit_copy_asset(
    request: Request,
    asset_id: str,
    req: CopyEditReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await copy_svc.edit_asset(
        session,
        org_id=org_ctx.org_id,
        asset_id=asset_id,
        req=req,
        actor=actor,
        trace_id=_trace(request),
    )
    return build_envelope(message="文案微调已保存（原稿已保留）", data=data, trace_id=_trace(request))


# 6. POST /copy/assets/{asset_id}/restore

@router.post("/copy/assets/{asset_id}/restore")
async def restore_copy_asset(
    request: Request,
    asset_id: str,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:content:edit")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await copy_svc.restore_asset(
        session, org_id=org_ctx.org_id, asset_id=asset_id, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(message="已一键还原 AI 原稿", data=data, trace_id=_trace(request))


# 7. POST /images/batch
