from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.exceptions import build_envelope
from app.core.tenant import OrgContext, get_org_context
from app.modules.m7_content.schemas import (
    CertRenewReq,
    ComplianceCheckReq,
    PackageApproveReq,
    RuleMatrixUpdateReq,
    normalize_platform,
)

from .dependencies import _trace, compliance_svc

router = APIRouter()

@router.get("/compliance/matrix")
async def get_compliance_matrix(
    request: Request,
    sku: str | None = Query(default=None),
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await compliance_svc.get_matrix(session, org_id=org_ctx.org_id, sku=sku)
    return build_envelope(data=data, trace_id=_trace(request))


# 18. PUT /compliance/matrix/{rule_id}

@router.put("/compliance/matrix/{rule_id}")
async def update_compliance_matrix(
    request: Request,
    rule_id: str,
    req: RuleMatrixUpdateReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:rule:maintain")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await compliance_svc.update_rule(
        session,
        org_id=org_ctx.org_id,
        rule_id=rule_id,
        req=req,
        actor=actor,
        trace_id=_trace(request),
    )
    return build_envelope(message="规则矩阵已更新", data=data, trace_id=_trace(request))


# 19. POST /certs/renew

@router.post("/certs/renew")
async def renew_cert(
    request: Request,
    req: CertRenewReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:rule:maintain")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await compliance_svc.renew_cert(
        session, org_id=org_ctx.org_id, req=req, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(message="资质台账已更新", data=data, trace_id=_trace(request))


# 20. POST /compliance/check

@router.post("/compliance/check")
async def run_compliance_check(
    request: Request,
    req: ComplianceCheckReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:compliance:run")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await compliance_svc.run_5_checks(
        session, org_id=org_ctx.org_id, req=req, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(message="已完成 5 项上架合规检查", data=data, trace_id=_trace(request))


# 21. GET /packages/{sku}/summary

@router.get("/packages/{sku}/summary")
async def get_package_summary(
    request: Request,
    sku: str,
    platform: str = Query(default="amazon_us"),
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    plat = normalize_platform(platform)
    data = await compliance_svc.get_package_summary(
        session, org_id=org_ctx.org_id, sku=sku, platform=plat
    )
    return build_envelope(data=data, trace_id=_trace(request))


# 22a. POST /packages/approve

@router.post("/packages/approve")
async def approve_package(
    request: Request,
    req: PackageApproveReq,
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:publish:approve")),
    session: AsyncSession = Depends(get_db_session),
):
    data = await compliance_svc.approve_package(
        session, org_id=org_ctx.org_id, req=req, actor=actor, trace_id=_trace(request)
    )
    return build_envelope(message="发布包审批已生效", data=data, trace_id=_trace(request))


# 22b. GET /packages/{sku}/export

@router.get("/packages/{sku}/export")
async def export_package(
    sku: str,
    request: Request,
    platform: str = Query(default="amazon_us"),
    format: Literal["zip", "html"] = Query(default="zip"),
    org_ctx: OrgContext = Depends(get_org_context),
    actor: ActorContext = Depends(require_perm("m7:package:export")),
    session: AsyncSession = Depends(get_db_session),
):
    plat = normalize_platform(platform)
    content, media_type, filename = await compliance_svc.export_package(
        session,
        org_id=org_ctx.org_id,
        sku=sku,
        platform=plat,
        fmt=format,
        actor=actor,
        trace_id=_trace(request),
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# 二进制媒体读回流（PNG / MP4）
