from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ActorContext, require_perm
from app.core.database import get_db_session
from app.core.tenant import OrgContext, get_org_context

from .dependencies import compliance_svc

router = APIRouter()

@router.get("/media/{media_id}")
async def stream_media(
    media_id: str,
    org_ctx: OrgContext = Depends(get_org_context),
    _actor: ActorContext = Depends(require_perm("m7:content:read")),
    session: AsyncSession = Depends(get_db_session),
):
    data, mime = await compliance_svc.read_media_binary(
        session, org_id=org_ctx.org_id, media_id=media_id
    )
    return Response(content=data, media_type=mime)
