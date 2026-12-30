"""The input goes on in the next row before a word that does not fit in this one.

prompt_toolkit fills a row to its last column and cuts the word that stands there in two. It lets a
program change how a line is shown and keeps the text itself as it was typed, so blanks are shown up
to the end of the row and the word begins the next one. The cursor follows, and what is sent, copied
into the history or edited has none of those blanks.

A word that is longer than a whole row (a path, an address) is cut as before, and so is a text
without spaces in Chinese or Japanese, which may break anywhere.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Callable


@lru_cache(maxsize=4096)
def _width(char: str) -> int:
    from prompt_toolkit.layout.screen import Char

    return Char(char).width  # as it is drawn: a tab is `^I`


def blanks(chars: list[str], room: Callable[[int], int]) -> list[tuple[int, int]]:
    """(before which character, how many) for the blanks that end a row early. `room`: how many
    columns the text has in the first row of the line, the second, and so on."""
    widths = [_width(c) for c in chars]
    added: list[tuple[int, int]] = []
    row, left, begun, i = 0, room(0), False, 0
    while i < len(chars):
        end = i + 1
        if _in_a_word(chars[i], widths[i]):
            while end < len(chars) and _in_a_word(chars[end], widths[end]):
                end += 1
            # One column more, for the cursor behind it: a word never moves when a space is typed.
            needs = sum(widths[i:end]) + 1
            if needs > left and begun and needs <= room(row + 1):
                added += [(i, left)] if left else []
                row, begun = row + 1, False
                left = room(row)
        for width in widths[i:end]:
            if width > left:
                row += 1
                left = room(row)
            left -= width
        begun, i = True, end
    return added


def _in_a_word(char: str, width: int) -> bool:
    return not char.isspace() and width < 2


def processor():
    """For PromptSession(input_processors=[...])."""
    from prompt_toolkit.formatted_text.utils import fragment_list_width
    from prompt_toolkit.layout.processors import Processor, Transformation
    from prompt_toolkit.layout.utils import explode_text_fragments

    class WholeWords(Processor):
        def apply_transformation(self, line):
            before = _shown_before(line.buffer_control)

            def room(row: int) -> int:
                return line.width - fragment_list_width(before(line.lineno, row) if before else [])

            fragments = explode_text_fragments(line.fragments)
            if min(room(0), room(1)) < 2:  # a window with no room for words
                return Transformation(fragments)
            added = blanks([f[1] for f in fragments], room)
            shown, at = [], 0
            for n, count in added:
                shown += [*fragments[at:n], *[("", " ")] * count]
                at = n

            def to_shown(i: int) -> int:
                return i + sum(count for n, count in added if n <= i)

            def to_typed(i: int) -> int:
                for n, count in reversed(added):
                    if to_shown(n) - count <= i:
                        return max(n, i - (to_shown(n) - n))
                return i

            return Transformation([*shown, *fragments[at:]], to_shown, to_typed)

    return WholeWords()


def _shown_before(control):
    """What the window shows before each row of a line: the prompt's mark before the first one."""
    from prompt_toolkit.application import get_app

    for window in get_app().layout.find_all_windows():
        if window.content is control:
            return window.get_line_prefix
    return None
