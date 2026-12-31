"""A command with one very long word, such as a small picture in base64, is judged at once. A
pattern that starts anew at each letter takes four times as long for twice the word, and nothing
hears Esc while one runs."""

import os
import time

from minni_code.safety import child_rules
from minni_code.tools import shell
from minni_code.tools.shell import _braces

WORDS = {
    "base64": "QUJDRA9+/x",
    "digits": "0123456789",
    "names": "a$b_c$d_e",
    "commas": "ab,cd,ef,g",
    "open braces": "{abcdefgh,",
    "paths": "ab/cd=../g",
}
LENGTH = 20_000
SECONDS = 5  # each takes well under one; before, base64 took 15 on the same computer


def test_a_long_word_is_judged_at_once(tmp_path):
    slow = {}
    for name, part in WORDS.items():
        if name == "paths" and os.name == "nt":
            continue  # 2,000 paths in one word: Windows takes 3 ms or more to look at each
        command = f"echo {(part * LENGTH)[:LENGTH]} | base64 -d > logo.png"
        started = time.monotonic()
        shell.command_escape_reason(str(tmp_path), command)
        child_rules._shell_asks(command)
        took = time.monotonic() - started
        if took > SECONDS:
            slow[name] = round(took, 1)
    assert slow == {}


def test_braces_are_still_written_out():
    rows = {
        "cat {a,b}.txt": "cat a.txt b.txt",
        "cat x{a,b}y{1,2}": "cat xay1 xay2 xby1 xby2",
        "cat {a,{b,c}}": "cat a b a,c}",
        "cat {a}": "cat {a}",
        r"cat {a\,b}": r"cat {a\,b}",
        r"cat my\ {a,b}": r"cat my\ a my\ b",
        "awk '{print $1}' a,b": "awk '{print $1}' a,b",
    }
    assert {text: _braces(text) for text in rows} == rows
