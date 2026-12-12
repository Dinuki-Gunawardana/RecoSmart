"""Unit tests for LangGraph requirement extraction and grounded fallback formatting."""

from __future__ import annotations

from app.agent.extractor import (
    extract_constraints,
    merge_constraints,
    resolve_product_references,
)
from app.agent.graph import _format_fallback_answer, _validate_and_render_llm_answer
from app.schemas.assistant import ProductConstraints


def test_extract_constraints_parses_budget_ram_storage_and_brands() -> None:
    constraints, needs_clarification, questions = extract_constraints(
        "Compare Lenovo Intel laptops with 16GB RAM and 512GB SSD under 350,000 LKR in stock"
    )
    assert needs_clarification is False
    assert questions == []
    assert constraints.max_budget_lkr == 350000.0
    assert constraints.min_ram_gb == 16
    assert constraints.min_storage_gb == 512
    assert constraints.cpu_brand == "Intel"
    assert constraints.manufacturer == "Lenovo"
    assert constraints.in_stock_only is True
    assert constraints.compare_requested is True


def test_extract_constraints_requests_clarification_for_vague_query() -> None:
    constraints, needs_clarification, questions = extract_constraints(
        "Please recommend a good laptop for me"
    )
    assert needs_clarification is True
    assert len(questions) >= 2
    assert constraints.max_budget_lkr is None
    assert constraints.min_ram_gb is None


def test_format_fallback_answer_handles_no_match_honestly() -> None:
    c = ProductConstraints(max_budget_lkr=150000.0, in_stock_only=True)
    text = _format_fallback_answer(c, [], None, [])
    assert "No verified laptop configurations matched" in text
    assert "150,000" in text
    assert "in_stock" in text


def test_validate_and_render_llm_answer_rejects_unsupported_claims() -> None:
    c = ProductConstraints(min_ram_gb=16, max_budget_lkr=350000.0)
    recs = [
        {
            "configuration_id": "cfg-1",
            "canonical_name": "ASUS TUF Gaming F15",
            "verification_status": "verified",
            "verified_specs": {"ram_gb": 16, "storage_gb": 512},
            "offers": [
                {
                    "price_amount": 320000.0,
                    "currency": "LKR",
                    "availability_status": "in_stock",
                }
            ],
            "lowest_fresh_price_lkr": 320000.0,
        }
    ]
    # Attempt unsupported 32GB RAM, LKR 250,000 price, and out of stock claims
    bad_llm_text = (
        "This laptop has 32GB RAM, costs LKR 250,000, and is currently out of stock."
    )
    rendered = _validate_and_render_llm_answer(bad_llm_text, c, recs, None, [])
    assert "Unsupported or unverified LLM claims were replaced" in rendered
    assert "Unsupported RAM claim: 32GB" in rendered
    assert "Unsupported price claim: LKR 250,000" in rendered
    assert "Unsupported availability claim: out of stock" in rendered
    assert "16GB RAM" in rendered
    assert "LKR 320,000" in rendered

    # Consistent LLM explanation is preserved
    good_llm_text = (
        "The ASUS TUF Gaming F15 offers 16GB RAM at LKR 320,000 and is in stock."
    )
    assert _validate_and_render_llm_answer(good_llm_text, c, recs, None, []) == good_llm_text


def test_merge_constraints_preserves_and_updates_selectively() -> None:
    first, _, _ = extract_constraints("Show me Lenovo laptops with 16GB RAM under LKR 250,000")
    # Update only budget
    res_budget = merge_constraints(first, "Increase my budget to LKR 280,000")
    assert res_budget.needs_clarification is False
    assert res_budget.constraints.max_budget_lkr == 280000.0
    assert res_budget.constraints.min_ram_gb == 16
    assert res_budget.constraints.manufacturer == "Lenovo"

    # Explicit removal of brand preserves budget and RAM
    res_unbrand = merge_constraints(res_budget.constraints, "Any brand is fine")
    assert res_unbrand.constraints.manufacturer is None
    assert res_unbrand.constraints.max_budget_lkr == 280000.0
    assert res_unbrand.constraints.min_ram_gb == 16


def test_resolve_product_references_handles_ordinals_and_comparisons() -> None:
    prior = ["id-1", "id-2", "id-3"]
    assert resolve_product_references("Compare the first two", prior) == (
        ["id-1", "id-2"],
        "inspect_or_compare",
    )
    assert resolve_product_references("Tell me about the second laptop", prior) == (
        ["id-2"],
        "inspect_or_compare",
    )
    assert resolve_product_references("Which one has better RAM?", prior) == (
        ["id-1", "id-2", "id-3"],
        "inspect_or_compare",
    )
    assert resolve_product_references("Show me alternatives", prior) == (
        ["id-1", "id-2", "id-3"],
        "alternatives",
    )
