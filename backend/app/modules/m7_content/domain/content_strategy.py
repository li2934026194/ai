"""Three deterministic drafts composed only from supplied catalogue facts."""
import re

from app.modules.m7_content.adapters.base import CopyVariant

_KW_LIMIT_BYTES = 240
_KW_MAX_WORDS = 30
_KW_STOPWORDS = {
    "seller", "claim", "claims", "page", "listed", "condition", "none", "null",
    "tbd", "unknown", "sku", "asin", "model", "color", "material", "quantity",
}


def _keyword_terms(identity: str, points: list[str], spec_values: list[str]) -> str:
    """Amazon 后台搜索词：只保留拉丁字母/数字词，去重后按字节截断。"""
    tokens: list[str] = []
    for value in [identity, *points, *spec_values]:
        for chunk in re.split(r"[^a-z0-9]+", str(value).casefold()):
            if len(chunk) > 1 and chunk not in _KW_STOPWORDS:
                tokens.append(chunk)
    words: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if token in seen:
            continue
        seen.add(token)
        words.append(token)
        if len(words) >= _KW_MAX_WORDS:
            break
    text = ""
    for word in words:
        candidate = f"{text} {word}".strip()
        if len(candidate.encode("utf-8")) > _KW_LIMIT_BYTES:
            break
        text = candidate
    return text


class ContentDraftSkills:
    def generate(self, product, faq, *, slot, lang, must_terms):
        name = product.name.strip()
        brand = product.brand_name.strip()
        metadata_keys = {"asin", "sku", "source_reference", "source_observed_date", "verification_scope", "brand_note", "data_source"}
        specs = [f"{k}: {v}" for k, v in product.specs.items()
                 if k.casefold() not in metadata_keys and v is not None and str(v).strip()]
        points = [str(v).strip() for v in product.selling_points if str(v).strip()]
        identity = " ".join(x for x in [brand, name] if x)
        missing = [key for key, value in [("brand", brand), ("specifications", specs), ("selling_points", points)] if not value]
        facts = [identity, *points, *specs]
        labels = ["商品信息优先", "规格优先", "卖点优先"]
        output = []
        for idx in range(3):
            ordered = [facts, [identity, *specs, *points], [identity, *points, *specs]][idx]
            if slot == "copy_title":
                values = [identity, f"{identity} — {specs[0]}" if specs else identity,
                          f"{identity} — {points[0]}" if points else identity,
                          name]
                text = values[idx]
            elif slot == "copy_bullets":
                text = "\n".join(ordered[:5])
            elif slot in {"copy_desc", "copy_aplus_txt"}:
                text = "; ".join(ordered)
            elif slot == "copy_kw":
                spec_values = [
                    str(value) for key, value in product.specs.items()
                    if key.casefold() not in metadata_keys and value is not None and str(value).strip()
                ]
                text = _keyword_terms(identity, points, spec_values)
            elif slot == "copy_faq":
                text = "\n".join(f"Q: {p.get('q', '')}\nA: {p.get('a', '')}" for p in faq.faq_pairs)
            elif slot == "copy_warranty":
                text = str(product.specs.get("warranty") or "")
            elif slot == "copy_variant":
                text = str(product.specs.get("variant") or "")
            elif slot == "copy_attr":
                text = "; ".join(specs)
            elif slot == "copy_alt":
                text = identity
            else:
                text = identity
            review = list(missing)
            if not text:
                review.append(f"missing_{slot}_facts")
            # Required marketing terms are hints, never invented catalogue facts.
            review.extend(f"must_review:{term}" for term in must_terms if term.casefold() not in text.casefold())
            content = {"text": text, "lang": lang, "source": "catalogue_deterministic",
                       "review_flags": review, "translation_review_required": not lang.lower().startswith("zh")}
            if slot == "copy_bullets": content["bullets"] = text.splitlines()
            output.append(CopyVariant(idx, labels[idx], content))
        return output


class ContentHarness:
    def __init__(self):
        self.skills = ContentDraftSkills()

    def generate(self, product, faq, **kwargs):
        return self.skills.generate(product, faq, **kwargs)


class WorkflowTemplateContentStrategy(ContentHarness):
    """Catalogue strategy entry point; no external LLM required."""
