from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.m7_content.models import M7CertRecord, M7ComplianceRule, M7WorkflowRegistry


PLATFORMS: tuple[str, ...] = ("amazon_us", "shopee_th", "tiktok_us")
CATEGORIES: tuple[str, ...] = (
    "kitchen_appliance",
    "bags_travel",
    "3c_accessories",
    "beauty_skincare",
)

PLATFORM_LIMITS: dict[str, dict[str, int]] = {
    "amazon_us": {"title_max_chars": 200, "bullet_max_chars": 500, "search_terms_max_bytes": 250},
    "tiktok_us": {"title_max_chars": 150, "bullet_max_chars": 400, "search_terms_max_bytes": 250},
    "shopee_th": {"title_max_chars": 120, "bullet_max_chars": 350, "search_terms_max_bytes": 250},
}

CATEGORY_CERTS: dict[str, dict[str, list[str]]] = {
    "kitchen_appliance": {
        "amazon_us": ["UL", "FCC"],
        "tiktok_us": ["UL", "FCC", "TIKTOK_CREATOR_AUTH"],
        "shopee_th": ["TISI"],
    },
    "bags_travel": {
        "amazon_us": [],
        "tiktok_us": ["TIKTOK_CREATOR_AUTH"],
        "shopee_th": [],
    },
    "3c_accessories": {
        "amazon_us": ["FCC", "UN38_3"],
        "tiktok_us": ["FCC", "TIKTOK_CREATOR_AUTH"],
        "shopee_th": ["NBTC"],
    },
    "beauty_skincare": {
        "amazon_us": ["FDA_COSMETIC_REG"],
        "tiktok_us": ["FDA_COSMETIC_REG", "TIKTOK_CREATOR_AUTH"],
        "shopee_th": ["TH_FDA"],
    },
}

DEFAULT_LEXICON_BY_CAT: dict[str, dict[str, list[str]]] = {
    "kitchen_appliance": {
        "must": ["CrossPilot Lab", "BPA-Free", "USB-C"],
        "ban": ["100% Best", "No.1", "Guaranteed", "Free Gift"],
        "trademark": ["Dyson", "Ziploc", "Velcro", "Teflon", "Thermos"],
        "regulatory": ["FDA Approved", "Sterilize", "Cure", "Medical Grade", "Waterproof"],
    },
    "bags_travel": {
        "must": ["CrossPilot Lab", "Lightweight"],
        "ban": ["100% Best", "Indestructible", "Free Gift"],
        "trademark": ["Velcro", "Samsonite", "Teflon", "Cordura"],
        "regulatory": ["Waterproof", "Fireproof", "Medical Grade"],
    },
    "3c_accessories": {
        "must": ["CrossPilot Lab", "Fast Charge"],
        "ban": ["100% Best", "Never Breaks", "No.1"],
        "trademark": ["MagSafe", "Apple", "Velcro", "Thermos"],
        "regulatory": ["Waterproof", "FDA Approved", "Medical Grade"],
    },
    "beauty_skincare": {
        "must": ["CrossPilot Lab", "Hydrating"],
        "ban": ["Miracle Cure", "100% Effective", "No.1"],
        "trademark": ["Botox", "Vaseline", "Velcro"],
        "regulatory": ["FDA Approved", "Cure", "Treat Acne", "Medical Grade", "Sterilize"],
    },
}


async def seed_m7_content_data(session: AsyncSession, org_id: str) -> None:
    # 1. 工作流版本注册表（幂等写入）
    workflows = [
        M7WorkflowRegistry(
            workflow_id="wf_copy_v1",
            purpose="COPYWRITING",
            version="1.0.0",
            adapter_type="CLOUD_API",
            compliance_node="lexicon_tail_v1",
            status="ACTIVE",
            config_json={"variants": 3, "provider_default": "dashscope"},
        ),
        M7WorkflowRegistry(
            workflow_id="wf_img_1plus4_v2",
            purpose="MAIN_IMAGE",
            version="2.1.0",
            adapter_type="CLOUD_API",
            compliance_node="iptc_tail_v1",
            status="ACTIVE",
            config_json={"slots": 5, "white_bg_main": True},
        ),
        M7WorkflowRegistry(
            workflow_id="wf_vid_15s_v1",
            purpose="SHORT_VIDEO",
            version="1.2.0",
            adapter_type="PILLOW_FFMPEG",
            compliance_node="ffmpeg_mp4_v1",
            status="ACTIVE",
            config_json={"duration_sec": 15, "aspect": "9:16", "segments": 3},
        ),
        M7WorkflowRegistry(
            workflow_id="wf_aplus_v1",
            purpose="APLUS",
            version="1.0.0",
            adapter_type="PILLOW_FFMPEG",
            compliance_node="html_xss_escape_v1",
            status="ACTIVE",
            config_json={"modules": 4},
        ),
    ]
    for wf in workflows:
        if not await session.get(M7WorkflowRegistry, wf.workflow_id):
            session.add(wf)

    # 2. 3 平台 × 4 类目 = 12 条合规规则矩阵种子
    for plat in PLATFORMS:
        limits = PLATFORM_LIMITS[plat]
        for cat in CATEGORIES:
            rule_id = f"rule_{org_id}_{plat}_{cat}"
            existing = await session.scalar(
                select(M7ComplianceRule).where(
                    M7ComplianceRule.org_id == org_id,
                    M7ComplianceRule.platform == plat,
                    M7ComplianceRule.category == cat,
                )
            )
            if not existing:
                session.add(
                    M7ComplianceRule(
                        rule_id=rule_id,
                        org_id=org_id,
                        platform=plat,
                        category=cat,
                        rule_version="2026.11",
                        effective_date=date.today(),
                        title_max_chars=limits["title_max_chars"],
                        bullet_max_chars=limits["bullet_max_chars"],
                        search_terms_max_bytes=limits["search_terms_max_bytes"],
                        lexicon_json=DEFAULT_LEXICON_BY_CAT[cat],
                        required_certs_json=CATEGORY_CERTS[cat][plat],
                        image_policy_json={
                            "main_white_bg": True,
                            "min_width": 1000,
                            "require_iptc_ai_label": True,
                        },
                        updated_by="system-seed",
                    )
                )

    # 3. 资质台账种子（含有效、临期与过期边界样例）
    today = date.today()
    cert_seeds = [
        ("cert_00704_ul", "SKU-00704", "UL", "UL-2026-88412", today + timedelta(days=180), "VALID"),
        ("cert_00704_fcc", "SKU-00704", "FCC", "FCC-ID-CP704", today + timedelta(days=90), "VALID"),
        ("cert_00704_tt", "SKU-00704", "TIKTOK_CREATOR_AUTH", "TT-AUTH-704", today + timedelta(days=15), "EXPIRING"),
        ("cert_bag_tt", "BAG-108", "TIKTOK_CREATOR_AUTH", "TT-AUTH-108", today + timedelta(days=120), "VALID"),
        ("cert_cos_fda", "COS-052", "FDA_COSMETIC_REG", "FDA-MoCRA-052", today - timedelta(days=1), "EXPIRED"),
        ("cert_mnt_fcc", "MNT-405", "FCC", "FCC-ID-MNT405", today + timedelta(days=240), "VALID"),
        ("cert_mnt_un", "MNT-405", "UN38_3", "UN383-MNT405", today + timedelta(days=365), "VALID"),
    ]
    for cid, sku, ctype, cno, exp, st in cert_seeds:
        full_cid = f"{cid}_{org_id}"
        if not await session.get(M7CertRecord, full_cid):
            session.add(
                M7CertRecord(
                    cert_id=full_cid,
                    org_id=org_id,
                    sku=sku,
                    cert_type=ctype,
                    cert_no=cno,
                    expire_date=exp,
                    status=st,
                )
            )

