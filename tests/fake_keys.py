"""Fake model keys in each provider's real shape (keys.FORMATS), ending as asked, so a
test can still look for "ending 1234". None of them works anywhere."""

NVIDIA_TAIL = "Fake0Key_" * 8
OPENROUTER_TAIL = "0123456789abcdef" * 4


def nvidia(end: str = "0000") -> str:
    return "nvapi-" + (NVIDIA_TAIL + end)[-64:]


def openrouter(end: str = "0000") -> str:
    return "sk-or-v1-" + (OPENROUTER_TAIL + end)[-64:]


def anthropic(end: str = "0000") -> str:
    return "sk-ant-api03-" + ("Fake0Key_" * 10 + end)[-90:]


def of(provider: str, end: str = "0000") -> str:
    """A key for a provider ("nvidia", "openrouter", "anthropic") or its config name."""
    if provider.startswith("anthropic"):
        return anthropic(end)
    return nvidia(end) if provider.startswith("nvidia") else openrouter(end)
