from fastapi import APIRouter

from .routes import catalog, compliance, copy, images, media, video, workflows

router = APIRouter(prefix="/api/v1/orgs/{org_id}/m7", tags=["M7 Content & Compliance"])

for subrouter in (
    workflows.router,
    catalog.router,
    copy.router,
    images.router,
    video.router,
    compliance.router,
    media.router,
):
    router.include_router(subrouter)
