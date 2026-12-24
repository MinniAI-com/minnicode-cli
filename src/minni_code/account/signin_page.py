"""The page a browser shows at the end of a Google sign-in, in the Minni look: the plain
ground, a raised card with a 1px hairline and 8px corners, the brain mark, a status, a tight
heading and the next step. Dark by default, with the dark logo: the values are minniai.com's
dark tokens, written inline, so the page loads no stylesheet, no font and no image from
anywhere; the logo (the site's dark-theme minni-logo.webp) is inlined below.

One file, two copies, kept identical: this one (served by MinniCode's one-request listener on
127.0.0.1, account.py) and the account service's copy for its own Google pages.
"""

from html import escape

_STYLE = (
    ":root{color-scheme:dark;--bg:#1a1714;--bg-2:#23201c;--text:#f5f0e8;--muted:#c9c2b8;"
    "--dim:#9c948a;--accent:#8c7dff;--accent-text:#b3a9ff;--line:#332e29;"
    "--line-strong:#45403a;--ok:#5fd39a;--ok-text:#5fd39a;--ok-wash:#10231a;--warn:#f0a94b;"
    "--warn-text:#f0b35a;--warn-wash:#2a1f0e}"
    "*{box-sizing:border-box}"
    "body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;"
    "padding:24px 16px;color:var(--text);"
    "background:var(--bg);"
    "font:16px/1.5 Geist,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}"
    "main{width:min(480px,100%);background:var(--bg-2);border:1px solid var(--line);"
    "border-radius:8px;padding:40px}"
    ".brand{display:flex;align-items:center;gap:10px;margin:0 0 40px;font-size:14px;"
    "font-weight:600;color:var(--muted)}"
    ".brand img{height:22px;width:auto}"
    ".status{display:inline-flex;align-items:center;gap:8px;margin:0 0 20px;padding:4px 12px;"
    "border-radius:999px;font-size:14px;font-weight:600;background:var(--ok-wash);"
    "color:var(--ok-text)}"
    ".status i{width:8px;height:8px;border-radius:50%;background:var(--ok)}"
    ".bad .status{background:var(--warn-wash);color:var(--warn-text)}"
    ".bad .status i{background:var(--warn)}"
    "h1{margin:0 0 16px;font-size:40px;font-weight:600;letter-spacing:-.055em;line-height:1}"
    "h1 em{font-style:normal;color:var(--accent-text)}"
    ".lead{margin:0 0 32px;font-size:20px;line-height:1.4;color:var(--dim)}"
    ".lead strong{font-weight:400;color:var(--text);overflow-wrap:anywhere}"
    ".next{display:flex;gap:16px;margin:0;padding:16px 0;border-top:1px solid var(--line);"
    "border-bottom:1px solid var(--line);color:var(--muted)}"
    ".next b{flex:none;width:48px;font-size:14px;font-weight:600;color:var(--text);"
    "padding-top:1px}"
    "footer{display:flex;justify-content:space-between;gap:16px;margin-top:24px;"
    "font-size:14px;color:var(--dim)}"
    "a{color:var(--accent-text);font-weight:600;text-decoration:none}"
    "a:hover{text-decoration:underline}"
    "a:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:2px}"
    "@media (max-width:480px){main{padding:28px 24px}h1{font-size:32px}.lead{font-size:18px}}"
)


def render(ok: bool, heading: str, lead: str, next_step: str, status: str) -> str:
    """The whole page. `heading` (with at most one <em> phrase, the lavender one) and `lead`
    are markup: the caller escapes anything in them that came from outside. `next_step` and
    `status` are escaped here; an empty `next_step` leaves the Next row out."""
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{escape(status)} · Minni AI</title><style>{_STYLE}</style>"
        f"<main class={'ok' if ok else 'bad'}>"
        f"<p class=brand><img src='data:image/webp;base64,{LOGO_WEBP}' alt=''>Minni AI</p>"
        f"<p class=status><i></i>{escape(status)}</p>"
        f"<h1>{heading}</h1><p class=lead>{lead}</p>"
        + (f"<p class=next><b>Next</b><span>{escape(next_step)}</span></p>" if next_step else "")
        + "<footer><span>You can close this tab.</span>"
        "<a href='https://minniai.com'>minniai.com</a></footer></main>"
    )


def signed_in(email: str) -> str:
    return render(
        True,
        "Welcome to <em>MinniCode</em>.",
        f"Your account is <strong>{escape(email)}</strong>.",
        "Go back to MinniCode. It is ready for your first task.",
        "Signed in",
    )


def not_signed_in(reason: str) -> str:
    return render(
        False,
        "The sign-in did not finish.",
        escape(reason),
        "Go back to MinniCode and choose Continue with Google again, or sign in with email.",
        "Not signed in",
    )


# minniai.com's minni-logo.webp (8,850 bytes, the dark theme's), base64.
LOGO_WEBP = (
    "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"
    "JeUJT7bYfsFwQm7kZ4AAAAAA"
)
