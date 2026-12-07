"""Deterministic copy drafts and explicit rejection of unbound single-image jobs."""

from app.contracts.product_catalog_contract import ProductFactSnapshot
from app.contracts.voice_faq_contract import VoiceFaqSnapshot
from app.core.exceptions import M7Error
from app.modules.m7_content.adapters.base import CopyVariant, GeneratedImageSlot, GeneratorAdapter
from app.modules.m7_content.domain.content_strategy import WorkflowTemplateContentStrategy


class CatalogueDraftAdapter(GeneratorAdapter):
    """Compatibility adapter for fact-based drafts and legacy single-slot routes."""

    async def generate_copy_variants(
        self,
        product: ProductFactSnapshot,
        faq: VoiceFaqSnapshot,
        *,
        slot: str,
        platform: str,
        lang: str,
        must_terms: list[str],
    ) -> list[CopyVariant]:
        return WorkflowTemplateContentStrategy().generate(
            product,
            faq,
            slot=slot,
            lang=lang,
            must_terms=must_terms,
        )

    async def generate_slot_image(
        self,
        product: ProductFactSnapshot,
        *,
        slot_idx: int,
        style: str,
        aspect: str,
        avoid_terms: list[str],
        selling_points: list[str],
        custom_instruction: str = "",
        ai_person_flag: bool = False,
    ) -> GeneratedImageSlot:
        raise M7Error(
            "M7-5031",
            "单图重绘尚未接入保留商品参考图的 ComfyUI 工作流；请先使用已发布的套图工作流",
            http_status=503,
        )
