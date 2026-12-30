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


# Letters and digits in no order, as in a real key.
_MADE = "q7Rk2VbX9mTz4LpW8sHd3NcY6fJgA5uE" * 4
_LINE = "MIIEowIBAAKCAQEAx7Rk2VbX9mTz4LpW8sHd3NcY6fJgA5uEq1B0vC8nM2kD5hS7"


def every() -> dict:
    """{what MinniCode calls it: one made-up key of that kind}. Each is put together here from
    parts, so that no scanner takes a line of this file for a real one."""
    marks = "-----{} RSA PRIVATE " + "KEY-----"
    lines = "\n".join([_LINE] * 12 + ["q7Rk2VbX9mTz4LpW8sHd=="])
    return {
        "NVIDIA key": nvidia(),
        "Anthropic key": anthropic(),
        "OpenRouter key": openrouter(),
        "API key": "s" + "k-" + _MADE[:48],
        "GitHub token": "gh" + "p_" + _MADE[:36],
        "AWS key": "AK" + "IA" + "Q7RK2VBX9MTZ4LPW",
        "Slack token": "xo" + "xb-1234567890-1234567890-" + _MADE[:24],
        "Google key": "AI" + "za" + _MADE[:35],
        "Stripe key": "s" + "k_live_" + _MADE[:40],
        "npm token": "np" + "m_" + _MADE[:36],
        "Hugging Face token": "h" + "f_" + _MADE[:34],
        "GitLab token": "gl" + "pat-" + _MADE[:20],
        "Stripe webhook secret": "wh" + "sec_" + _MADE[:32],
        "PyPI token": "py" + "pi-AgEIcHlwaS5vcmc" + _MADE[:80],
        "SendGrid key": ".".join(("S" + "G", _MADE[:22], _MADE[3:46])),
        "Groq key": "gs" + "k_" + _MADE[:52],
        "xAI key": "xa" + "i-" + _MADE[:80],
        "Docker token": "dck" + "r_pat_" + _MADE[:27],
        "DigitalOcean token": "do" + "p_v1_" + "3f786850e387550f" * 4,
        "sign-in token": ".".join(("ey" + "J" + _MADE[:30], _MADE[:60], _MADE[5:48])),
        "private key": "\n".join((marks.format("BEGIN"), lines, marks.format("END"))),
    }
