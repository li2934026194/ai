"""Check M7's official Cloud API access without submitting a generation job."""
import asyncio

from comfy_sdk import NotFound

from app.core.config import get_settings
from app.core.exceptions import M7Error
from app.modules.m7_content.adapters.comfy_cloud import cloud_client

# A 404 for an id that cannot exist proves the API key was accepted. Cloud does not
# implement ``GET /api/v2/jobs`` (it answers 501 "Comfy Cloud does not list jobs yet"),
# so listing jobs cannot be used as the read-only authentication probe.
_PROBE_ID = "00000000-0000-0000-0000-000000000000"


async def main():
    if get_settings().COMFYUI_BASE_URL.strip():
        raise SystemExit("M7 has a self-hosted URL configured. Clear COMFYUI_BASE_URL to select Cloud.")
    try:
        async with cloud_client() as client:
            for name, probe in (("assets", client.assets.get), ("jobs", client.jobs.get)):
                try:
                    await probe(_PROBE_ID)
                except NotFound:
                    print(f"{name}: authenticated (probe id not found, as expected)")
    except M7Error as exc:
        raise SystemExit(exc.message) from None
    print("Comfy Cloud v2 authenticated. No generation job submitted.")


if __name__ == "__main__":
    asyncio.run(main())
