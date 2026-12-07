from sqlalchemy.ext.asyncio import AsyncSession

from .m0_catalog import seed_m0_catalog_data
from .m1_customer_service import seed_m1_customer_service_data
from .m2_m3_bi import seed_m2_m3_bi_data
from .m4_selection import seed_m4_selection_data
from .m5_m6_supply import seed_m5_sales_history, seed_m6_supply_data
from .m7_content import seed_m7_content_data
from .m8_org import seed_m8_org_data


async def ensure_seed_data(session: AsyncSession, org_id: str = "org_demo") -> None:
    from app.core.config import get_settings

    if not get_settings().M7_ENABLE_DEMO_DATA:
        return

    await seed_m7_content_data(session, org_id)
    await seed_m8_org_data(session, org_id)
    sales_profiles = await seed_m0_catalog_data(session, org_id)
    await seed_m5_sales_history(session, org_id, sales_profiles)
    await seed_m1_customer_service_data(session, org_id)
    await seed_m2_m3_bi_data(session, org_id)
    await seed_m4_selection_data(session, org_id)
    await seed_m6_supply_data(session, org_id)
    await session.commit()
