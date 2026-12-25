"""
Content enhancement guardrails.

Enforces factual integrity checks after AI generation:
- Verifies that prices, quantities, measurements, and key factual tokens from
  the original text were not silently dropped.
- Flags newly invented prices, currencies, condition claims, or availability
  claims that did not appear in the original product information.
"""

import re
from typing import Any

PRICE_RE = re.compile(r"(?:[$€£₦¥]\s?\d+(?:[.,]\d{1,2})?|\b\d+(?:[.,]\d{1,2})?\s?(?:USD|EUR|GBP|NGN|CAD|AUD)\b)", re.IGNORECASE)
MEASURE_RE = re.compile(r"\b\d+(?:\.\d+)?\s?(?:cm|mm|m|in|inch|inches|ft|kg|g|lb|lbs|oz|ml|l|gb|tb|mb|mah|w|hz|mp|fps)\b", re.IGNORECASE)
CONDITION_TERMS = {
    "brand new", "new in box", "sealed", "unopened", "mint", "like new",
    "refurbished", "used", "pre-owned", "preowned", "open box", "deadstock",
}
AVAILABILITY_TERMS = {
    "in stock", "limited stock", "only 1 left", "sold out", "pre-order",
    "preorder", "free shipping", "same-day delivery", "worldwide shipping",
    "ships today", "discount", "clearance", "on sale",
}


def _normalize_set(matches: list[str]) -> set[str]:
    return {re.sub(r"\s+", " ", m.strip().lower()) for m in matches if m.strip()}


def verify_factual_preservation(
    original_title: str,
    original_description: str,
    improved_title: str,
    improved_description: str,
    improved_caption_long: str,
    mode: str,
) -> list[dict[str, Any]]:
    """Return structured guardrail notes comparing original vs. generated text."""
    notes: list[dict[str, Any]] = []

    orig_text = f"{original_title}\n{original_description}".strip()
    new_text = f"{improved_title}\n{improved_description}\n{improved_caption_long}".strip()
    orig_lower = orig_text.lower()
    new_lower = new_text.lower()

    # 1. Check for newly invented prices
    orig_prices = _normalize_set(PRICE_RE.findall(orig_text))
    new_prices = _normalize_set(PRICE_RE.findall(new_text))
    invented_prices = sorted(new_prices - orig_prices)
    if invented_prices:
        notes.append({
            "type": "invented_price",
            "severity": "high",
            "message": f"Generated text introduced price(s) not in the original data: {', '.join(invented_prices)}. Remove unless verified.",
        })

    # 2. Check for dropped original prices (when improving existing content)
    if mode in ("improve_existing", "generate_everything") and orig_prices:
        dropped_prices = sorted(orig_prices - new_prices)
        if dropped_prices:
            notes.append({
                "type": "dropped_price",
                "severity": "medium",
                "message": f"Original price(s) missing in generated copy: {', '.join(dropped_prices)}.",
            })

    # 3. Check for newly invented specs/measurements
    orig_measures = _normalize_set(MEASURE_RE.findall(orig_text))
    new_measures = _normalize_set(MEASURE_RE.findall(new_text))
    invented_measures = sorted(new_measures - orig_measures)
    if invented_measures:
        notes.append({
            "type": "unverified_spec",
            "severity": "high",
            "message": f"Generated text added measurement/spec(s) not confirmed in original: {', '.join(invented_measures)}. Verify before approving.",
        })

    # 4. Check for dropped original specs/measurements
    if mode in ("improve_existing", "generate_everything") and orig_measures:
        dropped_measures = sorted(orig_measures - new_measures)
        if dropped_measures:
            notes.append({
                "type": "dropped_spec",
                "severity": "medium",
                "message": f"Original specification(s) not carried over: {', '.join(dropped_measures)}.",
            })

    # 5. Check for unverified condition claims
    new_conditions = sorted(t for t in CONDITION_TERMS if t in new_lower and t not in orig_lower)
    if new_conditions:
        notes.append({
            "type": "unverified_condition",
            "severity": "high",
            "message": f"Possible unverified condition claim(s) added: {', '.join(new_conditions)}.",
        })

    # 6. Check for unverified availability / shipping / promo claims
    new_availability = sorted(t for t in AVAILABILITY_TERMS if t in new_lower and t not in orig_lower)
    if new_availability:
        notes.append({
            "type": "unverified_availability",
            "severity": "medium",
            "message": f"Possible unverified availability/shipping/promo claim(s) added: {', '.join(new_availability)}.",
        })

    return notes
