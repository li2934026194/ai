import pytest
from pydantic import ValidationError
from sqlalchemy import select, func
from app.modules.m0_catalog.models import M0Product
from app.modules.m0_catalog.schemas import ProductCreateReq
from app.modules.m7_content.services.copy_service import CopyService
from scripts.import_public_m7_products import import_products
from tests.test_m7_teacher_alignment import aligned_ctx

def test_public_source_requires_reference_and_keeps_unknown_prices():
    with pytest.raises(ValidationError):
        ProductCreateReq(sku="PUBLIC", name="公开商品", data_source="OPEN_PUBLIC")
    req = ProductCreateReq(sku="PUBLIC", name="公开商品", data_source="OPEN_PUBLIC",
        source_reference="https://www.amazon.com/dp/B014VBI5MS")
    assert req.sale_price_usd is None and req.unit_cost_usd is None

@pytest.mark.asyncio
async def test_import_idempotent_preserves_existing_and_api_source(aligned_ctx):
    client, factory = aligned_ctx
    async with factory() as session:
        first = await import_products(session, "test-org")
        assert len(first["added"]) == 5
        again = await import_products(session, "test-org")
        assert len(again["skipped"]) == 5 and not again["added"]
        assert await session.scalar(select(func.count()).select_from(M0Product)) == 6
        public = await session.scalar(select(M0Product).where(M0Product.sku == "AMZ-B014VBI5MS"))
        assert public.data_source == "OPEN_PUBLIC" and public.brand_name == "Amazon Essentials"
        assert public.sale_price_usd is None and public.unit_cost_usd is None
    result = await client.get("/api/v1/orgs/test-org/m7/products/available", headers={"X-Actor-Role":"creator"})
    assert result.status_code == 200
    items = [p for p in result.json()["data"]["items"] if p["data_source"] == "OPEN_PUBLIC"]
    assert len(items) == 5 and all(p["generation_ready"] for p in items)
    generated = await client.post("/api/v1/orgs/test-org/m7/copy/generate",
        headers={"X-Actor-Role":"creator", "X-Idempotency-Key":"public-copy"},
        json={"sku":"AMZ-B014VBI5MS", "lang":"zh-CN"})
    assert generated.status_code == 200, generated.text
    assert len(generated.json()["data"]["variants"]) == 3
