"""Unit tests for LangGraph requirement extraction and grounded fallback formatting."""

from __future__ import annotations

from app.agent.extractor import extract_constraints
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
