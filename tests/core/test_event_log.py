"""The local event log and `minnicode report`: what went wrong is kept on the
user's machine, never sent, never holds a prompt, a reply or a key, and one command bundles it
for a support request."""

import io
import json
import os
import sys
from pathlib import Path

import pytest
from rich.console import Console

from minni_code import VERSION_LONG, __version__
from minni_code.cli import ui
from minni_code.core import eventlog
from minni_code.core.config import user_home_dir
from minni_code.support import report
from tests.cases import each_case


def _events():
    path = user_home_dir() / "logs" / eventlog.FILE_NAME
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_an_event_is_one_json_line_with_time_version_and_kind():
    eventlog.record("update", "Updated to 0.8.6", outcome="updated", to="0.8.6")
    (event,) = _events()
    assert event["kind"] == "update" and event["v"] == __version__
    assert event["message"] == "Updated to 0.8.6"
    assert event["outcome"] == "updated" and event["to"] == "0.8.6"
    assert event["at"].endswith("Z")


def test_keys_tokens_and_the_profile_path_never_reach_the_log():
    home = str(Path.home())
    eventlog.record(
        "error",
        f"key nvapi-SECRETsecret123 and sk-or-v1-abcdef987 failed; Bearer tok123456 at {home}\\x",
    )
    text = (user_home_dir() / "logs" / eventlog.FILE_NAME).read_text(encoding="utf-8")
    assert "SECRETsecret123" not in text and "abcdef987" not in text and "tok123456" not in text
    assert home.replace("\\", "\\\\") not in text and "~" in text


GOOGLE_KEY = "AIza" + "Sy" + "B1c2D3e4F5g6H7i8J9k0L1m2N3o4P5q6R"  # 39 characters, as Google's
JWT = ".".join(
    ("eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiIxMjM0NTY3ODkwIn0", "dBjftJeZ4CVPmB92K27uhbUJU1p1r")
)


def test_a_google_key_and_a_jwt_never_reach_the_log():
    assert len(GOOGLE_KEY) == 39
    eventlog.record("error", f"maps failed with key={GOOGLE_KEY}; session {JWT} expired")
    (event,) = _events()
    assert "SyB1c2D3" not in event["message"] and "dBjftJeZ4" not in event["message"]
    assert event["message"].count("[redacted]") == 2


def test_ordinary_long_strings_are_not_taken_for_keys():
    import base64
    import hashlib

    asset = base64.b64encode(bytes(range(256)) * 8).decode()
    urlsafe = base64.urlsafe_b64encode(hashlib.sha512(b"asset").digest() * 4).decode()
    digest = hashlib.sha256(b"x").hexdigest()
    for text in (
        f"data:image/png;base64,{asset}",
        urlsafe,
        f"commit {digest}",
        "eyJ is how a JSON object starts in base64; v1.2.3.4 and a.b.c are not tokens",
    ):
        assert eventlog.scrub(text, 100_000) == text


def test_a_long_message_is_cut_and_control_characters_go():
    eventlog.record("error", "\x1b[31mred\x1b[0m " + "x" * 2000 + "\nsecond line")
    (event,) = _events()
    assert "\x1b" not in event["message"] and "\n" not in event["message"]
    assert len(event["message"]) <= eventlog.MAX_MESSAGE


def test_hidden_characters_go_whole_and_a_line_break_is_marked():
    zero_width, bidi, isolate = chr(0x200B), chr(0x202E), chr(0x2066)
    key = "nvapi-" + "Q7abC" * 4 + zero_width + "Q7abC" * 5
    out = eventlog.scrub(f"a{bidi}b{isolate}c key {key}\r\n  next line\x07end")
    assert out == "abc key nvapi-[redacted] | next line end"


# Each splits a word yet draws nothing: a soft hyphen, a grapheme joiner, Hangul and Mongolian
# fillers and separators, a tag character, a musical format character.
SPLITTERS = (0xAD, 0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180E, 0x180F, 0x3164, 0xFFA0)
SPLITTERS += (0x1D173, 0x1D17A, 0xE0041, 0xFFF9, 0x2061, 0x206A)


def _case_test_every_invisible_character_goes_so_a_split_key_or_name_is_whole(splitter):
    split = chr(splitter)
    key = "nvapi-" + "Q7abC" * 4 + split + "Q7abC" * 5
    out = eventlog.scrub(f"Quasar{split}Billing broke with key {key}")
    assert out == "QuasarBilling broke with key nvapi-[redacted]"
    assert split not in out


def test_every_invisible_character_goes_so_a_split_key_or_name_is_whole():
    each_case(
        _case_test_every_invisible_character_goes_so_a_split_key_or_name_is_whole,
        "splitter",
        SPLITTERS,
    )


def test_every_format_character_python_knows_is_hidden():
    import unicodedata

    missed = [
        hex(c)
        for c in range(sys.maxunicode + 1)
        if unicodedata.category(chr(c)) == "Cf" and not eventlog.HIDDEN.match(chr(c))
    ]
    assert missed == []


def test_only_plain_fields_are_kept():
    eventlog.record("update", "x", to="0.8.6", messages=[{"role": "user", "content": "secret"}])
    (event,) = _events()
    assert "messages" not in event and "secret" not in json.dumps(event)


def test_the_log_rotates_at_its_size_cap(monkeypatch):
    monkeypatch.setattr(eventlog, "MAX_BYTES", 400)
    for i in range(30):
        eventlog.record("error", f"event {i}")
    logs = user_home_dir() / "logs"
    assert (logs / eventlog.ROTATED_NAME).exists()
    assert os.path.getsize(logs / eventlog.FILE_NAME) <= 400 + 200
    recent = eventlog.recent(5)
    assert [e["message"] for e in recent] == [f"event {i}" for i in range(25, 30)]


def test_a_log_that_cannot_be_written_never_raises(monkeypatch, tmp_path):
    # A folder under a file can be made on no OS. (Z:/... was a missing drive on Windows only:
    # elsewhere it is a relative folder, written into wherever the tests ran.)
    blocker = tmp_path / "a-file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(eventlog, "_logs_dir", lambda: blocker / "logs")
    eventlog.record("error", "x")  # nothing raised
    assert not (blocker / "logs").exists()


def test_every_error_shown_on_screen_is_recorded():
    console = Console(file=io.StringIO(), force_terminal=False)
    ui.print_error(console, "Could not save the session: disk full")
    assert _events()[-1]["kind"] == "error"
    assert _events()[-1]["message"] == "Could not save the session: disk full"


def test_a_turn_records_its_failure_but_never_the_prompt(tmp_path):
    from minni_code.core.config import Config
    from minni_code.engine import agent as agent_mod
    from minni_code.llm.client import BackendError, MinniClient
    from minni_code.safety import AutoApprove

    class Failing(MinniClient):
        def turn_stream(self, *a, **kw):
            raise BackendError("nvidia provider error (HTTP 400)")
            yield  # pragma: no cover

    console = Console(file=io.StringIO(), force_terminal=False)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    agent_mod.run_turn(
        console,
        cfg,
        Failing(),
        AutoApprove(),
        [{"role": "system", "content": "sys"}],
        {"input_tokens": 0, "output_tokens": 0},
        "PRIVATE-PROMPT-TEXT about my-secret-project",
    )
    text = (user_home_dir() / "logs" / eventlog.FILE_NAME).read_text(encoding="utf-8")
    assert "HTTP 400" in text
    assert "PRIVATE-PROMPT-TEXT" not in text and "my-secret-project" not in text


# ---- minnicode report ------------------------------------------------------------------------


def _write_config(data):
    home = user_home_dir()
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps(data), encoding="utf-8")


def test_the_report_bundles_what_support_needs_and_no_key(capsys):
    _write_config({"nvidia_api_key": "nvapi-REALKEYrealkey123", "compact_at_tokens": 40000})
    eventlog.record("error", "Cannot reach NVIDIA or OpenRouter.")
    logs = user_home_dir() / "logs"
    (logs / "crash-20261014-120000-0001.txt").write_text("Traceback ... RuntimeError: boom")
    assert report.main([]) == 0
    out = capsys.readouterr().out
    (path,) = list(logs.glob("report-*.txt"))
    assert str(path) in out and "nothing was sent" in out.lower()
    text = path.read_text(encoding="utf-8")
    assert f"MinniCode {VERSION_LONG}" in text and sys.platform in text
    assert "NVIDIA key: set" in text and "OpenRouter key: not set" in text
    assert "REALKEYrealkey123" not in text
    assert "compact_at_tokens: 40000" in text
    assert "Cannot reach NVIDIA or OpenRouter." in text
    assert "RuntimeError: boom" in text


def test_the_report_works_on_a_fresh_install_with_nothing_logged(capsys):
    assert report.main([]) == 0
    text = next((user_home_dir() / "logs").glob("report-*.txt")).read_text(encoding="utf-8")
    assert "no events recorded" in text and "no crash reports" in text


def test_the_cli_runs_report_before_any_key_or_session(monkeypatch):
    import minni_code.__main__ as main_mod

    called = []
    monkeypatch.setattr(report, "main", lambda argv: called.append(argv) or 0)
    monkeypatch.setattr(sys, "argv", ["minnicode", "report"])
    monkeypatch.setattr(main_mod, "require_a_key", lambda *a, **k: pytest.fail("asked for a key"))
    with pytest.raises(SystemExit) as e:
        main_mod.main()
    assert e.value.code == 0 and called == [[]]
