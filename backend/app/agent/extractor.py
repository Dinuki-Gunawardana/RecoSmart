"""Deterministic requirement extraction, constraint merging, and reference resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.schemas.assistant import ProductConstraints

_KNOWN_BRANDS = ("lenovo", "asus", "hp", "dell", "acer")
_USE_CASE_KEYWORDS = (
    "gaming",
    "business",
    "office",
    "student",
    "programming",
    "coding",
    "video editing",
    "rendering",
    "ultrabook",
    "lightweight",
    "portable",
    "battery",
)


@dataclass(frozen=True)
class FollowUpResolution:
    """Result of merging a new turn with previous conversation context."""

    constraints: ProductConstraints
    needs_clarification: bool
    clarification_questions: list[str]
    resolved_reference_ids: list[str]
    reference_action: Literal["none", "inspect_or_compare", "alternatives"]


def _extract_delta(
    query: str,
    *,
    exclude_stale: bool,
) -> tuple[ProductConstraints, set[str]]:
    """Extract only constraints explicitly stated in the current message."""
    lowered = query.strip().lower()
    cleared_fields: set[str] = set()

    if re.search(r"\b(start over|reset filters|new search)\b", lowered):
        cleared_fields.update(
            {
                "max_budget_lkr",
                "min_ram_gb",
                "min_storage_gb",
                "cpu_brand",
                "gpu_type",
                "manufacturer",
                "in_stock_only",
                "use_case_keywords",
            }
        )
    if re.search(r"\b(any brand|all brands|remove brand|no brand preference)\b", lowered):
        cleared_fields.add("manufacturer")
    if re.search(r"\b(any budget|no budget|remove budget)\b", lowered):
        cleared_fields.add("max_budget_lkr")
    if re.search(r"\b(any ram|remove ram)\b", lowered):
        cleared_fields.add("min_ram_gb")
    if re.search(r"\b(any storage|remove storage)\b", lowered):
        cleared_fields.add("min_storage_gb")
    if re.search(r"\b(any cpu|remove cpu)\b", lowered):
        cleared_fields.add("cpu_brand")
    if re.search(r"\b(include out of stock|any stock)\b", lowered):
        cleared_fields.add("in_stock_only")

    max_budget_lkr: float | None = None
    budget_match = re.search(
        r"(?:under|below|max|budget(?:\s+to)?|upto|up to|<=?)\s*(?:lkr|rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*(k)?",
        lowered,
    )
    if budget_match:
        raw_num = float(budget_match.group(1).replace(",", ""))
        if budget_match.group(2) == "k":
            raw_num *= 1000.0
        if raw_num > 0:
            max_budget_lkr = raw_num
    else:
        lkr_match = re.search(r"(?:lkr|rs\.?)\s*([\d,]+(?:\.\d+)?)\s*(k)?", lowered)
        if lkr_match:
            raw_num = float(lkr_match.group(1).replace(",", ""))
            if lkr_match.group(2) == "k":
                raw_num *= 1000.0
            if raw_num > 0:
                max_budget_lkr = raw_num

    min_ram_gb: int | None = None
    ram_match = re.search(r"(\d+)\s*gb\s*(?:ram|memory)?", lowered)
    if ram_match and "ssd" not in lowered[ram_match.end() : ram_match.end() + 8]:
        val = int(ram_match.group(1))
        if 1 <= val <= 512:
            min_ram_gb = val

    min_storage_gb: int | None = None
    tb_match = re.search(r"(\d+)\s*tb\s*(?:ssd|storage|nvme)?", lowered)
    if tb_match:
        min_storage_gb = int(tb_match.group(1)) * 1024
    else:
        gb_storage_match = re.search(
            r"(\d+)\s*gb\s*(?:ssd|nvme|storage|hdd)", lowered
        )
        if gb_storage_match:
            min_storage_gb = int(gb_storage_match.group(1))

    cpu_brand: str | None = None
    if re.search(r"\b(intel|core\s*i[3579]|core\s*ultra)\b", lowered):
        cpu_brand = "Intel"
    elif re.search(r"\b(amd|ryzen)\b", lowered):
        cpu_brand = "AMD"

    gpu_type: str | None = None
    if re.search(r"\b(dedicated|rtx|gtx|radeon rx|discrete gpu)\b", lowered):
        gpu_type = "dedicated"
    elif re.search(r"\bintegrated\b", lowered):
        gpu_type = "integrated"

    manufacturer: str | None = None
    for brand in _KNOWN_BRANDS:
        if re.search(rf"\b{brand}\b", lowered):
            manufacturer = brand.upper() if brand in {"hp", "asus"} else brand.capitalize()
            break

    in_stock_only = bool(re.search(r"\b(in stock|available now|in-stock)\b", lowered))
    compare_requested = bool(
        re.search(r"\b(compare|vs|versus|difference|better|more ram|lighter|cheaper)\b", lowered)
    )
    use_cases = [kw for kw in _USE_CASE_KEYWORDS if kw in lowered]

    return (
        ProductConstraints(
            max_budget_lkr=max_budget_lkr,
            min_ram_gb=min_ram_gb,
            min_storage_gb=min_storage_gb,
            cpu_brand=cpu_brand,
            gpu_type=gpu_type,  # type: ignore[arg-type]
            manufacturer=manufacturer,
            in_stock_only=in_stock_only,
            exclude_stale=exclude_stale,
            compare_requested=compare_requested,
            use_case_keywords=use_cases,
        ),
        cleared_fields,
    )


def resolve_product_references(
    query: str,
    prior_recommended_ids: list[str],
) -> tuple[list[str], Literal["none", "inspect_or_compare", "alternatives"]]:
    """Resolve ordinal or contextual product references against prior results."""
    if not prior_recommended_ids:
        return [], "none"

    lowered = query.strip().lower()
    if re.search(r"\b(alternatives?|other options?|something else)\b", lowered):
        return list(prior_recommended_ids), "alternatives"

    if re.search(r"\b(first two|those two|top two|both)\b", lowered):
        return list(prior_recommended_ids[:2]), "inspect_or_compare"

    if re.search(r"\b(first one|the first|1st|#1)\b", lowered):
        return [prior_recommended_ids[0]], "inspect_or_compare"

    if re.search(r"\b(second one|second laptop|the second|2nd|#2)\b", lowered):
        if len(prior_recommended_ids) >= 2:
            return [prior_recommended_ids[1]], "inspect_or_compare"
        return [], "none"

    if re.search(r"\b(third one|third laptop|the third|3rd|#3)\b", lowered):
        if len(prior_recommended_ids) >= 3:
            return [prior_recommended_ids[2]], "inspect_or_compare"
        return [], "none"

    if re.search(
        r"\b(which one|which has|which is|compare them|compare those|between them)\b",
        lowered,
    ):
        return list(prior_recommended_ids[:4]), "inspect_or_compare"

    return [], "none"


def merge_constraints(
    previous: ProductConstraints | None,
    query: str,
    *,
    prior_recommended_ids: list[str] | None = None,
    exclude_stale: bool = True,
) -> FollowUpResolution:
    """Deterministically merge follow-up constraints and resolve product references."""
    delta, cleared = _extract_delta(query, exclude_stale=exclude_stale)
    resolved_ids, ref_action = resolve_product_references(
        query, prior_recommended_ids or []
    )

    if previous is None or "use_case_keywords" in cleared:
        base = ProductConstraints(exclude_stale=exclude_stale)
    else:
        base = previous.model_copy(deep=True)
        for field in cleared:
            if field == "in_stock_only":
                setattr(base, field, False)
            elif field == "use_case_keywords":
                setattr(base, field, [])
            else:
                setattr(base, field, None)

    merged_use_cases = list(dict.fromkeys([*base.use_case_keywords, *delta.use_case_keywords]))
    merged = ProductConstraints(
        max_budget_lkr=(
            delta.max_budget_lkr if delta.max_budget_lkr is not None else base.max_budget_lkr
        ),
        min_ram_gb=delta.min_ram_gb if delta.min_ram_gb is not None else base.min_ram_gb,
        min_storage_gb=(
            delta.min_storage_gb if delta.min_storage_gb is not None else base.min_storage_gb
        ),
        cpu_brand=delta.cpu_brand if delta.cpu_brand is not None else base.cpu_brand,
        gpu_type=delta.gpu_type if delta.gpu_type is not None else base.gpu_type,
        manufacturer=(
            delta.manufacturer if delta.manufacturer is not None else base.manufacturer
        ),
        in_stock_only=(
            False
            if "in_stock_only" in cleared
            else (delta.in_stock_only or base.in_stock_only)
        ),
        exclude_stale=exclude_stale,
        compare_requested=delta.compare_requested,
        use_case_keywords=merged_use_cases,
    )

    has_signal = any(
        [
            merged.max_budget_lkr is not None,
            merged.min_ram_gb is not None,
            merged.min_storage_gb is not None,
            merged.cpu_brand is not None,
            merged.gpu_type is not None,
            merged.manufacturer is not None,
            bool(merged.use_case_keywords),
            merged.compare_requested,
            bool(resolved_ids),
        ]
    )

    if not has_signal:
        questions = [
            "What is your maximum budget in LKR (for example, under 300,000 LKR)?",
            "What primary use case do you have in mind (office/student, programming, business, or gaming)?",
            "Do you have minimum RAM (e.g., 8 GB or 16 GB) or storage requirements?",
        ]
        return FollowUpResolution(
            constraints=merged,
            needs_clarification=True,
            clarification_questions=questions,
            resolved_reference_ids=[],
            reference_action="none",
        )

    return FollowUpResolution(
        constraints=merged,
        needs_clarification=False,
        clarification_questions=[],
        resolved_reference_ids=resolved_ids,
        reference_action=ref_action,
    )


def extract_constraints(
    query: str,
    *,
    exclude_stale: bool = True,
) -> tuple[ProductConstraints, bool, list[str]]:
    """Single-turn convenience wrapper preserved for backwards compatibility."""
    res = merge_constraints(None, query, prior_recommended_ids=[], exclude_stale=exclude_stale)
    return res.constraints, res.needs_clarification, res.clarification_questions
