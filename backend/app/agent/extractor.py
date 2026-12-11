"""Deterministic requirement extraction and clarification detection."""

from __future__ import annotations

import re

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


def extract_constraints(
    query: str,
    *,
    exclude_stale: bool = True,
) -> tuple[ProductConstraints, bool, list[str]]:
    """Extract structured constraints and detect if clarification is needed.

    Never invents unspecified budget, RAM, or hardware requirements.
    """
    cleaned = query.strip()
    lowered = cleaned.lower()

    max_budget_lkr: float | None = None
    budget_match = re.search(
        r"(?:under|below|max|budget|upto|up to|<=?)\s*(?:lkr|rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*(k)?",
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
    compare_requested = bool(re.search(r"\b(compare|vs|versus|difference)\b", lowered))
    use_cases = [kw for kw in _USE_CASE_KEYWORDS if kw in lowered]

    constraints = ProductConstraints(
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
    )

    has_any_signal = any(
        [
            max_budget_lkr is not None,
            min_ram_gb is not None,
            min_storage_gb is not None,
            cpu_brand is not None,
            gpu_type is not None,
            manufacturer is not None,
            bool(use_cases),
            compare_requested,
        ]
    )

    if not has_any_signal:
        questions = [
            "What is your maximum budget in LKR (for example, under 300,000 LKR)?",
            "What primary use case do you have in mind (office/student, programming, business, or gaming)?",
            "Do you have minimum RAM (e.g., 8 GB or 16 GB) or storage requirements?",
        ]
        return constraints, True, questions

    return constraints, False, []
