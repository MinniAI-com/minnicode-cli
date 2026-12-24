"""The secret scan on MCP call arguments.

A call whose arguments hold something shaped like a key, token, password or private key is
refused before it is previewed, naming the argument and never the value: once sent, a secret is
the server's to keep. A user who means to give a server a credential puts it in that server's
own config as a `${NAME}` reference, not in the conversation.

Two signals: a value shaped like a known credential wherever it appears, and a non-empty string
under a key that names a credential (`password`, `api_key`, `access_token`). Key names are
matched whole, so `max_tokens`, `pageToken` and `nextToken` are ordinary arguments."""

import re
from typing import Optional

_SHAPES = re.compile(
    r"(nvapi-|sk-or-|sk-ant-|sk-)[A-Za-z0-9_\-]{8,}"
    r"|\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bglpat-[A-Za-z0-9_\-]{20,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bxox[abprs]-[A-Za-z0-9\-]{10,}"
    r"|\bAIza[0-9A-Za-z_\-]{35}"
    r"|\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]+",
)

# Key names, lowercased with `_` and `-` removed.
_SECRET_KEYS = {
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "credential",
    "credentials",
    "privatekey",
    "authorization",
    "auth",
}
_SECRET_KEY_ENDINGS = (
    "apikey",
    "secret",
    "password",
    "passwd",
    "privatekey",
    "accesstoken",
    "authtoken",
    "refreshtoken",
    "sessiontoken",
    "idtoken",
    "bearertoken",
    "clientsecret",
)


def _secret_key(key: str) -> bool:
    flat = re.sub(r"[_\-\s]", "", key).lower()
    return flat in _SECRET_KEYS or flat.endswith(_SECRET_KEY_ENDINGS)


def is_secret_name(key: str) -> bool:
    """A name that says its value is a credential (`api_key`, `--token`, `X-Auth-Token`)."""
    return _secret_key(key.lstrip("-"))


def looks_secret(value: str) -> bool:
    """A value shaped like a known credential."""
    return bool(_SHAPES.search(value))


def find_secret(value, path: str = "") -> Optional[str]:
    """The path of the first argument that holds a secret (`headers.auth`, `items[1]`), or
    None."""
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            if _secret_key(str(key)) and isinstance(item, str) and item.strip():
                return here
            found = find_secret(item, here)
            if found:
                return found
        return None
    if isinstance(value, list):
        for i, item in enumerate(value):
            found = find_secret(item, f"{path}[{i}]")
            if found:
                return found
        return None
    if isinstance(value, str) and _SHAPES.search(value):
        return path or "arguments"
    return None


_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_SECRET_LABEL = re.compile(r"\b(pass(word|wd|code)?|pwd|cvv|cvc|otp|pin)\s*[:=]", re.IGNORECASE)
_DIGIT_RUN = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def looks_like_credential(text: str) -> bool:
    """Text MinniCode never types into a web page: a key, token or private key (memory.compile.
    credential_lines), a labelled password or code, a card number (13 to 19 digits that pass the
    Luhn check) or an SSN."""
    from minni_code.memory.compile import credential_lines

    if credential_lines(text) or find_secret({"text": text}):
        return True
    if _SSN.search(text) or _SECRET_LABEL.search(text):
        return True
    for match in _DIGIT_RUN.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False
