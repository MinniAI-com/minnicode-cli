"""The prompt box puts a word that does not fit in the row on the next one, and what is typed, sent
and kept stays as it was typed (cli/whole_words.py)."""

import io
import random
import re

from minni_code.cli import input as line_input
from minni_code.cli import whole_words
from tests.cases import each_case

SENTENCE = "Build a small web page with a drawing board, a colour picker and a button that saves it"


def _typed(tmp_path, text, columns, then=""):
    """(the rows that hold the input, where the cursor is in them, what was sent) once `text` and
    then the keys of `then` are in the box of a window `columns` wide."""
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output

    seen = {}
    size = Size(rows=24, columns=columns)
    with create_pipe_input() as keys:
        out = Vt100_Output(io.StringIO(), lambda: size)
        session = line_input.build_session(tmp_path / "history", input=keys, output=out)

        def look(app):
            screen = app.renderer.last_rendered_screen
            if app.current_buffer.text != text or screen is None or seen.get("done"):
                return
            cursor = screen.get_cursor_position(app.layout.current_window)
            rows = [
                "".join(screen.data_buffer[y][x].char for x in range(columns)).rstrip()
                for y in range(screen.height)
            ]
            first = next(y for y, row in enumerate(rows) if row.startswith("> "))
            seen.update(rows=rows[first:], cursor=(cursor.y - first, cursor.x))
            if app.current_buffer.cursor_position == len(text) - then.count("\x1b[D"):
                seen["done"] = True
                keys.send_text("\r")

        session.app.after_render += look
        keys.send_text("\x1b[200~" + text + "\x1b[201~" + then)
        sent = session.prompt([("", "> ")])
    return seen["rows"], seen["cursor"], sent


def test_a_word_that_does_not_fit_begins_the_next_row(tmp_path):
    rows, cursor, sent = _typed(tmp_path, SENTENCE, 40)
    assert rows == [
        "> Build a small web page with a drawing",
        "board, a colour picker and a button",
        "that saves it",
    ]
    assert cursor == (2, len("that saves it"))
    assert sent == SENTENCE  # and none of the blanks


def test_the_cursor_is_on_the_letter_it_is_on(tmp_path):
    back = len("button that saves it")
    rows, (y, x), sent = _typed(tmp_path, SENTENCE, 40, then="\x1b[D" * back)
    assert rows[y][x:].startswith("button")
    back = len("board, a colour picker and a button that saves it")
    rows, (y, x), sent = _typed(tmp_path, SENTENCE, 40, then="\x1b[D" * back)
    assert (y, x) == (1, 0) and sent == SENTENCE


def _case_as_before(text, columns, rows, tmp_path):
    shown, _cursor, sent = _typed(tmp_path, text, columns)
    assert (shown, sent) == (rows, text)


def test_what_is_longer_than_a_row_is_cut_as_before(tmp_path):
    path = "/a/long/path/that/no/row/of/this/window/holds.txt"
    cases = [
        (path, 30, ["> " + path[:28], path[28:]]),
        ("open " + path, 30, ["> open " + path[:23], path[23:]]),
        ("\u5b57" * 20, 30, ["> " + "\u5b57" * 14, "\u5b57" * 6]),
        ("short", 30, ["> short"]),
    ]
    each_case(_case_as_before, "text, columns, rows", cases, tmp_path=tmp_path)


def test_a_word_stays_where_it_is_when_a_space_is_typed_behind_it():
    def room(_row):
        return 10

    for text in ("abcde fghi", "abcde fghi ", "abcde fghi j"):
        assert whole_words.blanks(list(text), room) == [(6, 4)], text
    assert whole_words.blanks(list("abcde fgh "), room) == []


def test_no_word_that_fits_a_row_is_ever_cut():
    """Any text at any width, put on rows as prompt_toolkit does it: to the last column."""
    pick = random.Random(1)
    parts = ["a", "bb", "ccc-ccc", "dddddddddd", " ", " ", "  ", "\u5b57", "\t"]
    for _ in range(1000):
        columns, mark = pick.randint(4, 40), pick.choice([0, 2])
        text = "".join(pick.choice(parts) for _ in range(30))

        def room(row, columns=columns, mark=mark):
            return columns - (0 if row else mark)

        added = dict(whole_words.blanks(list(text), room))
        row, left, row_of = 0, room(0), []
        for n, char in enumerate(text):
            for shown in [" "] * added.get(n, 0) + [char]:
                width = whole_words._width(shown)
                if width > left:
                    row, left = row + 1, room(row + 1)
                left -= width
            row_of.append(row)
        for word in re.finditer(r"[a-d-]+", text):
            if len(word.group()) < columns - mark:
                assert len(set(row_of[word.start() : word.end()])) == 1, (text, columns, mark)
        # Blanks are only put where a word begins.
        assert all(n and re.match("[a-d-]", text[n]) for n in added), (text, added)
