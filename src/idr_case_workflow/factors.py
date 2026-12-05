"""Permitted and prohibited factors for an IDR offer rationale.

The IDR entity must consider the QPA. It may consider the permitted factors below
if a party submits them. It must not consider usual and customary charges, the
amount that would have been billed absent the protections, or public-payor rates.
This tool treats billed charges conservatively as the same kind of information.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import EvidenceItem

PERMITTED: dict[str, str] = {
    "training_experience_quality": "Provider training, experience, quality and outcomes",
    "market_share": "Market share in the region (provider or plan)",
    "acuity_complexity": "Patient acuity or complexity of the service",
    "teaching_case_mix": "Teaching status, case mix and scope of services (facilities only)",
    "good_faith_contracting": (
        "Good-faith network contracting efforts and contracted rates over the previous 4 plan years"
    ),
    "other_credible": "Other credible information related to the offer",
}
FACILITY_ONLY = frozenset({"teaching_case_mix"})

PROHIBITED: dict[str, str] = {
    "usual_customary": "usual and customary charges are a prohibited factor",
    "billed_charges": (
        "billed charges (the amount that would have been billed without the "
        "protections) are treated as prohibited"
    ),
    "public_payor_rates": (
        "public-payor rates (Medicare, Medicaid, CHIP, TRICARE, VA) are a prohibited factor"
    ),
}

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"usual(,)?\s+(and\s+)?customary|\bUCR\b", re.I), "usual_customary"),
    (
        re.compile(
            r"\bbilled\b|\bbilling\s+rate|charge\s?master|\bfull\s+charges?\b|"
            r"\blist\s+price|would\s+have\s+(been\s+)?(charged|billed)",
            re.I,
        ),
        "billed_charges",
    ),
    (
        re.compile(
            r"\bmedicare\b|\bmedicaid\b|\bCHIP\b|\btricare\b|\bVA\s+(rate|fee|schedule)|"
            r"veterans\s+affairs|public[- ]pay[eo]r",
            re.I,
        ),
        "public_payor_rates",
    ),
)


@dataclass(frozen=True)
class Finding:
    matched: str
    factor: str
    reason: str


def check_text(text: str) -> list[Finding]:
    """Find every mention of a prohibited factor in ``text``."""
    out: list[Finding] = []
    for pattern, factor in _PATTERNS:
        for match in pattern.finditer(text):
            out.append(Finding(match.group(0), factor, PROHIBITED[factor]))
    return out


@dataclass(frozen=True)
class NotUsable:
    item: EvidenceItem
    reason: str


def classify_evidence(
    items: tuple[EvidenceItem, ...] | list[EvidenceItem], is_facility: bool = False
) -> tuple[list[EvidenceItem], list[NotUsable]]:
    """Split evidence into items usable in the rationale and NOT USABLE items."""
    usable: list[EvidenceItem] = []
    blocked: list[NotUsable] = []
    for item in items:
        if item.factor in PROHIBITED:
            blocked.append(NotUsable(item, f"NOT USABLE: {PROHIBITED[item.factor]}."))
            continue
        if item.factor not in PERMITTED:
            blocked.append(NotUsable(item, f"NOT USABLE: unknown factor {item.factor!r}."))
            continue
        if item.factor in FACILITY_ONLY and not is_facility:
            blocked.append(
                NotUsable(
                    item,
                    "NOT USABLE: facility-only factor; not applicable to a professional group.",
                )
            )
            continue
        hits = check_text(item.text)
        if hits:
            blocked.append(
                NotUsable(item, f"NOT USABLE: text mentions {hits[0].matched!r}; {hits[0].reason}.")
            )
            continue
        usable.append(item)
    return usable, blocked
