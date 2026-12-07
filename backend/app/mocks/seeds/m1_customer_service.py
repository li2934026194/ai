from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.m1_cs.models import M1AftersalesTicket, M1CsSession, M1FaqEntry

from ..catalogs import get_mock_faq


async def seed_m1_customer_service_data(session: AsyncSession, org_id: str) -> None:
    # 6. M1 FAQ / 会话 / 售后工单
    for sku in ("SKU-00704", "BAG-108", "FAN-203"):
        mf = get_mock_faq(org_id, sku)
        fid = f"faq_{org_id}_{sku}"
        if not await session.get(M1FaqEntry, fid):
            session.add(
                M1FaqEntry(
                    faq_id=fid,
                    org_id=org_id,
                    sku=sku,
                    pain_points_json=mf.pain_points,
                    faq_pairs_json=mf.faq_pairs,
                )
            )

    cs_id = f"cs_seed1_{org_id}"
    if not await session.get(M1CsSession, cs_id):
        session.add(
            M1CsSession(
                session_id=cs_id,
                org_id=org_id,
                sku="SKU-00704",
                buyer_name="Emily R.",
                channel="Amazon Buyer Msg",
                question="Does this mini sealer work with regular chip bags or only textured vacuum bags?",
                reply="",
                is_mock=True,
                status="OPEN",
            )
        )

    tkt_id = f"tkt_seed1_{org_id}"
    if not await session.get(M1AftersalesTicket, tkt_id):
        session.add(
            M1AftersalesTicket(
                ticket_id=tkt_id,
                org_id=org_id,
                sku="FAN-203",
                order_ref="SHP-661-0021934",
                platform="Shopee TH",
                issue_type="充电线缺失补发退款",
                refund_usd=6.5,
                evidence_note="买家上传开箱照片，盒内缺少 USB-C 线",
                status="PENDING_APPROVAL",
                submitter_id="usr_cs",
            )
        )

