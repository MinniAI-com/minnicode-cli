"""The name to show for a model, whichever provider served it."""

from __future__ import annotations

_NAMES = {
    "nvidia/nemotron-3-ultra-550b-a55b": "Nemotron 3 Ultra",
    "nvidia/nemotron-3.5-super-vl": "Nemotron 3.5 Super VL",
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "Nemotron 3.5 Super VL",
    "nvidia/nemotron-3.5-lightning": "Nemotron 3.5 Lightning",
    "nvidia/nemotron-3.5-lightning-30b-a3b": "Nemotron 3.5 Lightning",
    # No longer offered: a saved choice or an old session may still name them.
    "mistralai/mistral-large-4-1t-a52b": "Mistral Large 4",
    "recursive/flint-v1.0": "Flint 1.0",
}


def label(model: str) -> str:
    """An unknown model shows as itself."""
    known = _NAMES.get(model.removesuffix(":free"))
    if known:
        return known
    # With its version ("Opus 5.5", not "Opus").
    from minni_code.llm import claudecli

    named = claudecli.display_name(model)
    if named != model:
        return f"Claude {named}"
    for tier in ("haiku", "sonnet", "opus"):
        if tier in model.lower():
            return f"Claude {claudecli.display_name(claudecli.CLAUDE_IDS[tier])}"
    return model
