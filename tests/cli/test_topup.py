"""/topup: MinniCode Pro's top-up credit is bought on minniai.com, so the command only opens the
account page, and asks for the sign-in first."""

import io

from rich.console import Console

from minni_code import account
from minni_code.cli.commands import SessionState, handle_command
from minni_code.cli.input import COMMAND_HINTS, SLASH_COMMANDS
from minni_code.core.config import Config
from minni_code.llm import pro
from minni_code.safety import AutoApprove
from tests.cases import each_case


def _state(tmp_path):
    return SessionState(
        console=Console(file=io.StringIO(), force_terminal=False, width=200),
        cfg=Config(provider="openrouter", model=None, root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


def _flat(state) -> str:
    return " ".join(state.console.file.getvalue().split())


def test_topup_is_in_the_menu():
    assert "/topup" in SLASH_COMMANDS and COMMAND_HINTS["/topup"]


def test_signed_out_asks_for_the_sign_in_and_opens_nothing(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(account, "saved", lambda: None)
    monkeypatch.setattr(account, "_open_browser", lambda url: opened.append(url) or True)
    state = _state(tmp_path)
    handle_command("/topup", state)
    assert opened == []
    assert _flat(state) == " ".join(pro.TOPUP_SIGN_IN.split())


def test_signed_in_opens_the_account_page(tmp_path, monkeypatch):
    def case(browser, words, tmp_path, monkeypatch):
        opened = []
        monkeypatch.setattr(account, "saved", lambda: {"email": "a@b.c", "refresh_token": "r"})
        monkeypatch.setattr(account, "_open_browser", lambda url: opened.append(url) or browser)
        state = _state(tmp_path)
        handle_command("/topup", state)
        assert opened == [pro.account_url()]
        assert _flat(state) == " ".join(words.format(url=pro.account_url()).split())

    each_case(
        case,
        "browser, words",
        [(True, pro.TOPUP_OPENED), (False, pro.TOPUP_ADDRESS)],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
