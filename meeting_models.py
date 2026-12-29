"""Fixed, user-selectable models for private meeting work."""
from __future__ import annotations

import re

MODELS = {
    "Luna": "gpt-6-luna-900k",
    "Astra": "gpt-6.3-astra",
}
DEFAULT_ALIAS = "Luna"


def canonical(alias: str) -> str:
    if not isinstance(alias, str) or alias not in MODELS:
        raise ValueError("unknown_model")
    return MODELS[alias]


def parse_switch(text: str) -> str | None:
    """Return an allowlisted alias from a standalone Portuguese switch command."""
    if not isinstance(text, str):
        return None
    value = re.sub(r"\s+", " ", text.strip()).casefold()
    value = re.sub(r'\b(?:o )?gpt[ -]?6(?:[.,]3)? (?=luna|astra)', '', value)
    patterns = (
        r"(?:mude|troque|altere) (?:o )?modelo (?:para|por) (?:o )?(luna|astra)",
        r"(?:troque|mude|altere) para (luna|astra)(?:, por favor)?",
        r"(?:volte|retorne) para (?:o )?(luna|astra)",
        r"(?:use|escolha) (?:o )?modelo (?:luna|astra)",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern + r"[.!?]*", value)
        if match:
            return match.group(1).capitalize()
    return None
