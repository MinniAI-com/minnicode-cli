"""GitHub's hosted MCP server, in one step.

GitHub's server takes a token in the Authorization header from any app; signing in through
the browser needs an OAuth app registered per host, which MinniCode does not have. So the
entry `/mcp add github` writes uses `"auth": "github"`: each time the server starts, the token
is the one the person's GitHub CLI already holds (`gh auth token`), or, without `gh`, a personal
access token they pasted once with `/mcp login github`, kept in the system credential store
(tokens.py). The token goes only to GitHub's own MCP address: parse_spec refuses
`"auth": "github"` on any other url, so no config file can send it elsewhere.
"""

import re
import shutil
import subprocess
from typing import Optional
from urllib.parse import urlsplit

from minni_code.mcp.oauth import NeedsSignIn

URL = "https://api.githubcopilot.com/mcp/"
HOST = "api.githubcopilot.com"
STORE_KEY = "mcp-pat/github"
GH_TIMEOUT_S = 10
# The new fine-grained token page; webbrowser opens it for github_token add and /mcp login.
TOKEN_PAGE = "https://github.com/settings/personal-access-tokens/new"
# What a GitHub token looks like: classic and fine-grained personal tokens, and the OAuth and
# app tokens gh and GitHub Apps hand out.
_TOKEN = re.compile(r"^(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})$")

ENTRY = {
    "url": URL,
    "auth": "github",
    "description": (
        "GitHub: repositories, files, issues, pull requests, reviews, Actions runs and code "
        "search, as the signed-in GitHub user. Use these for any GitHub work instead of gh, "
        "curl or the GitHub API through run_shell"
    ),
    # Not the bare words "issue" or "actions": a bug report that only says "issue" would load
    # GitHub's whole tool list.
    "triggers": [
        "github",
        "github issue",
        "github issues",
        "open an issue",
        "file an issue",
        "pull request",
        "pull requests",
        "github actions",
    ],
}


def is_its_url(url: str) -> bool:
    """An address on GitHub's MCP host, or below its domain, in any case of letters."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host == "githubcopilot.com" or host.endswith(".githubcopilot.com")


def url_ok(url: str) -> bool:
    """Whether `url` is GitHub's hosted MCP server, the only place the token may go."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return parts.scheme == "https" and (parts.hostname or "").lower() == HOST and not parts.port


def looks_like_token(value: str) -> bool:
    return bool(_TOKEN.match((value or "").strip()))


def gh_token(timeout: float = GH_TIMEOUT_S) -> Optional[str]:
    """The token of the GitHub CLI's login for github.com, or None when gh is missing, not
    signed in, or slow. Never printed or logged."""
    gh = shutil.which("gh")
    if not gh:
        return None
    try:
        out = subprocess.run(
            [gh, "auth", "token", "--hostname", "github.com"],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    token = (out.stdout or "").strip()
    return token if out.returncode == 0 and looks_like_token(token) else None


def token_page() -> str:
    """Open GitHub's new-token page in the browser and return the line that says where it is;
    the link is on the clipboard too, for a browser that does not open. Best effort."""
    import webbrowser

    from minni_code.cli import clipboard

    try:
        webbrowser.open(TOKEN_PAGE, new=2)
    except Exception:
        pass  # the printed link still works
    return f"Make a token at {TOKEN_PAGE}{clipboard.note(TOKEN_PAGE)}."


def gh_logout(timeout: float = GH_TIMEOUT_S) -> str:
    """Sign the GitHub CLI out of github.com. Returns '' when it worked, else why not."""
    gh = shutil.which("gh")
    if not gh:
        return "the GitHub CLI (gh) is not installed"
    try:
        out = subprocess.run(
            [gh, "auth", "logout", "--hostname", "github.com"],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as e:
        return f"gh auth logout did not run: {e}"
    if out.returncode == 0:
        return ""
    detail = " ".join((out.stderr or out.stdout or "").split())[:300]
    return f"gh auth logout failed: {detail or 'exit ' + str(out.returncode)}"


def saved_token(store=None) -> Optional[str]:
    from minni_code.mcp import tokens

    value = (store or tokens.store()).get(STORE_KEY)
    return value if value and looks_like_token(value) else None


def save_token(token: str, store=None) -> None:
    from minni_code.mcp import tokens

    if not looks_like_token(token):
        raise ValueError(
            "that does not look like a GitHub token (ghp_..., github_pat_... or gho_...)"
        )
    (store or tokens.store()).put(STORE_KEY, token.strip())


def forget_token(store=None) -> None:
    from minni_code.mcp import tokens

    (store or tokens.store()).delete(STORE_KEY)


def source(store=None, gh=None) -> str:
    """Where the token would come from now: 'gh', 'saved' or ''."""
    if (gh or gh_token)():
        return "gh"
    if saved_token(store):
        return "saved"
    return ""


class GitHubAuth:
    """The Authorization token for GitHub's MCP server, the same shape as oauth.Auth
    (token() and refresh()), so http.HttpTransport needs nothing new. gh's login first, the
    saved token second."""

    def __init__(self, store=None, gh=None) -> None:
        self._store = store
        self._gh = gh or (lambda: gh_token())
        self._token: Optional[str] = None
        self._from = ""
        self._gh_refused = False  # GitHub said 401 to the gh login: the saved token from then on

    def token(self) -> str:
        if self._token:
            return self._token
        token = None if self._gh_refused else self._gh()
        self._from = "gh"
        if not token:
            token = saved_token(self._store)
            self._from = "saved"
        if not token:
            raise NeedsSignIn(
                "GitHub needs a token: sign in to the GitHub CLI (gh auth login), or paste a "
                "personal access token with /mcp login github"
            )
        self._token = token
        return token

    def refresh(self) -> None:
        """After a 401: read the token again; when it is the same one, GitHub refused it. A
        refused gh login falls back to the saved token, so a stale gh sign-in never blocks a
        good pasted one."""
        before, was = self._token, self._from
        self._token = None
        if self.token() == before and was == "gh":
            saved = saved_token(self._store)
            if saved and saved != before:
                self._token, self._from, self._gh_refused = saved, "saved", True
                return
        if self._token == before:
            where = "your gh login" if self._from == "gh" else "the token saved by /mcp login"
            raise NeedsSignIn(
                f"GitHub refused {where} (HTTP 401). Run gh auth login again, or paste a new "
                "token with /mcp login github"
            )
