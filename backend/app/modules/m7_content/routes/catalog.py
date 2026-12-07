from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.exceptions import build_envelope
from app.core.tenant import OrgContext, get_org_context

from .dependencies import _trace, copy_svc

router = APIRouter()

@router.get("/products/available")
async def get_available_products(
    request: Request,
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    items = await copy_svc.list_available_products(session, org_ctx.org_id)
    return build_envelope(data={"items": items, "total": len(items)}, trace_id=_trace(request))


# 2. POST /copy/generate
