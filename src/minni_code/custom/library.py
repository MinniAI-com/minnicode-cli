"""The user's own library files: one JSON file each, built-ins shipped with MinniCode and never
written or deleted, the user's own in MinniCode's home. Nothing is ever read from a project, so a
cloned repository cannot bring one with it. `Kind` is one sort of file (custom/agents.py is the
terminal's); the checks on a name and a text field are shared by every sort."""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from minni_code.core import atomic

MAX_FILE_BYTES = 64_000
TITLE_CHARS = 80
ABOUT_CHARS = 300
NAME_CHARS = 40
NAME = re.compile(rf"[a-z0-9][a-z0-9-]{{0,{NAME_CHARS - 1}}}")  # fullmatch only
# Names Windows will not give a file, whatever follows them.
RESERVED = {"con", "prn", "aux", "nul"} | {f"{d}{n}" for d in ("com", "lpt") for n in range(10)}
NAME_RULE = "a name of lowercase letters, digits and dashes, at most 40, starting with one of those"
UNSAVABLE = (
    "the {word} holds a broken character that cannot be saved (a lone surrogate); retype the text "
    "you pasted"
)
# Archived items (the Agents tab's right-click menu): a folder inside the
# user's own, so no list, picker or fleet reads them, and Restore puts the file back unchanged.
ARCHIVE_FOLDER = "archived"


def _blank(value: str) -> bool:
    """Nothing that shows: whitespace, controls and format characters such as U+FEFF and U+200B,
    which Python's strip() keeps and the editor's trim() partly removes."""
    return all(c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in value)


def unsavable(value) -> bool:
    """Text JSON can carry but UTF-8 cannot hold (a lone surrogate), anywhere in the file."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return True
        return False
    if isinstance(value, dict):
        return any(unsavable(k) or unsavable(v) for k, v in value.items())
    if isinstance(value, list):
        return any(unsavable(v) for v in value)
    return False


def text_problems(raw: dict, key: str, cap: int, where: str, needed: bool = True) -> list[str]:
    value = raw.get(key, "")
    if not isinstance(value, str):
        return [f"{where}{key} must be text"]
    if needed and _blank(value):
        return [f"{where}{key} is empty"]
    if value.strip() and _blank(value):
        return [f"{where}{key} holds only characters that do not show"]
    if len(value) > cap:
        return [f"{where}{key} can be at most {cap} characters"]
    if "\x00" in value:
        return [f"{where}{key} holds a NUL character"]
    return []


def name_taken(called: str, name: str, fix: str = "") -> str:
    """One sentence for a name already in use, for playbooks, agents and steps alike, saying
    why it was refused. Desktop's Agents and Steps tabs say the same before Save
    (libraryDraft.takenText)."""
    fix = fix or f"Pick another name, or open {name} to change it."
    return f"You already have {called} named {name}, and names must be unique. {fix}"


def case_fix(name: str) -> str:
    return f"{name} differs from it only in upper and lower case. Pick another name."


class LibraryError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Listed:
    """One file as `Kind.load_all` found it: its item, or why it cannot be used."""

    name: str
    builtin: bool
    item: object
    problems: tuple = ()


@dataclass(frozen=True)
class Kind:
    """One kind of file in the library: `word` names it in messages ("agent", "step");
    `problems` and `parse` check and read one file's JSON."""

    word: str
    called: str  # with its article: "an agent", "a step"
    folder: str  # the user's folder in MinniCode's home, and the built-ins' beside this module
    problems: Callable[[object], list]
    parse: Callable[[dict, bool], object]

    def builtin_dir(self) -> Path:
        # PyInstaller's one-file exe unpacks data to sys._MEIPASS (memory/loader.py does the same).
        name = f"builtin_{self.folder}"
        if getattr(sys, "frozen", False):
            return Path(sys._MEIPASS) / "minni_code" / "custom" / name
        return Path(__file__).parent / name

    def user_dir(self) -> Path:
        from minni_code.core import config

        return config.user_home_dir() / self.folder

    def name_problems(self, name) -> list[str]:
        if not isinstance(name, str) or not NAME.fullmatch(name) or name.endswith("-"):
            return [f"{self.called} needs {NAME_RULE}"]
        if name in RESERVED:
            return [f"{name} is a name Windows keeps for itself; pick another"]
        return []

    def _read(self, path: Path, builtin: bool) -> Listed:
        name = path.stem
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                return Listed(name, builtin, None, (f"the file is over {MAX_FILE_BYTES:,} bytes",))
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            return Listed(name, builtin, None, (f"the file cannot be read ({type(e).__name__})",))
        except json.JSONDecodeError as e:
            return Listed(name, builtin, None, (f"not valid JSON ({e.msg}, line {e.lineno})",))
        found = self.problems(raw)
        if not found and raw.get("name") != name:
            found = [
                f"the file is {path.name}, but the {self.word} inside is named {raw.get('name')}"
            ]
        if found:
            return Listed(name, builtin, None, tuple(found))
        return Listed(name, builtin, self.parse(raw, builtin))

    @staticmethod
    def _files(folder: Path) -> list[Path]:
        try:
            return sorted(p for p in folder.glob("*.json") if p.is_file() and not p.is_symlink())
        except OSError:
            return []

    def builtin_names(self) -> set:
        return {p.stem for p in self._files(self.builtin_dir())}

    def load_all(self) -> list[Listed]:
        """The built-ins, then the user's, each sorted by name. A broken file is listed with its
        problems and never stops the others; a user file named like a built-in is refused."""
        found = [self._read(p, True) for p in self._files(self.builtin_dir())]
        taken = {listed.name for listed in found}
        for path in self._files(self.user_dir()):
            if path.stem in taken:
                found.append(
                    Listed(
                        path.stem, False, None, (f"{path.stem} is a built-in {self.word}'s name",)
                    )
                )
            else:
                found.append(self._read(path, False))
        return found

    def find(self, name: str) -> Optional[object]:
        """The usable item of this name, or None when there is none. LibraryError when the file
        is there but has problems."""
        if self.name_problems(name):
            return None
        for listed in self.load_all():
            if listed.name == name:
                if listed.item is None:
                    raise LibraryError(list(listed.problems))
                return listed.item
        return None

    def _user_names(self) -> list[str]:
        try:
            return [
                p.name[:-5] for p in self.user_dir().iterdir() if p.name.lower().endswith(".json")
            ]
        except OSError:
            return []

    def archive_dir(self) -> Path:
        return self.user_dir() / ARCHIVE_FOLDER

    def load_archived(self) -> list[Listed]:
        """The user's archived items, sorted by name, each with its problems as load_all reads
        them."""
        return [self._read(p, False) for p in self._files(self.archive_dir())]

    def _archived_names(self) -> list[str]:
        return [p.stem for p in self._files(self.archive_dir())]

    def archive(self, name: str, used_by: list[str]) -> None:
        """Move the user's item out of every list, kept as it is. Refused for a built-in, a
        missing one and one another item names (`used_by`), as a delete is."""
        found = self.name_problems(name)
        if found:
            raise LibraryError(found)
        self.refuse_builtin(name)
        path = self.user_dir() / f"{name}.json"
        if not path.is_file():
            raise LibraryError([f"You have no {self.word} named {name}."])
        if used_by:
            raise LibraryError(
                [f"{name} is used by {', '.join(used_by)}. Change or delete those first."]
            )
        if name.casefold() in {n.casefold() for n in self._archived_names()}:
            raise LibraryError(
                [name_taken(f"an archived {self.word}", name, "Delete that one first.")]
            )
        folder = self.archive_dir()
        folder.mkdir(parents=True, exist_ok=True)
        os.replace(path, folder / f"{name}.json")

    def restore(self, name: str) -> None:
        """Put an archived item back among the user's own, never over another of its name."""
        found = self.name_problems(name)
        if found:
            raise LibraryError(found)
        path = self.archive_dir() / f"{name}.json"
        if not path.is_file():
            raise LibraryError([f"You have no archived {self.word} named {name}."])
        self.refuse_builtin(name)
        self.refuse_taken(name, overwrite=False, archived=False)
        os.replace(path, self.user_dir() / f"{name}.json")

    def refuse_builtin(self, name: str) -> None:
        if name in self.builtin_names():
            raise LibraryError(
                [
                    f"{name} is a built-in {self.word}; it cannot be changed or removed. Save a "
                    "copy under another name."
                ]
            )

    def refuse_taken(self, name: str, overwrite: bool, archived: bool = True) -> None:
        """Never over another item by accident: the user's own of the same name only with
        `overwrite`, and never one whose name differs only in case (the same file on Windows).
        No two items share a name, an archived one included."""
        folded = name.casefold()
        if archived:
            for other in self._archived_names():
                if other.casefold() == folded:
                    raise LibraryError(
                        [
                            name_taken(
                                f"an archived {self.word}",
                                other,
                                "Restore it, or pick another name.",
                            )
                        ]
                    )
        for other in sorted(self.builtin_names()) + self._user_names():
            if other == name:
                if not overwrite:
                    raise LibraryError([name_taken(self.called, name)])
            elif other.casefold() == folded:
                raise LibraryError([name_taken(self.called, other, case_fix(name))])

    def write(self, raw: dict, overwrite: bool) -> object:
        """Check `raw` again, whatever made it, and write it whole or not at all."""
        found = self.problems(raw)
        if found:
            raise LibraryError(found)
        self.refuse_builtin(raw["name"])
        self.refuse_taken(raw["name"], overwrite)
        folder = self.user_dir()
        folder.mkdir(parents=True, exist_ok=True)
        text = json.dumps(raw, indent=2, ensure_ascii=False) + "\n"
        atomic.write_bytes(folder / f"{raw['name']}.json", text.encode("utf-8"))
        return self.parse(raw, False)

    def remove(self, name: str, used_by: list[str]) -> None:
        """Delete the user's item. Refused for a built-in, a missing one, and one that another
        item names (`used_by`, each "step load" or "playbook etl"): no broken links."""
        found = self.name_problems(name)
        if found:
            raise LibraryError(found)
        self.refuse_builtin(name)
        path = self.user_dir() / f"{name}.json"
        if not path.is_file():
            path = self.archive_dir() / f"{name}.json"  # an archived one is deleted the same way
        if not path.is_file():
            raise LibraryError([f"You have no {self.word} named {name}."])
        if used_by:
            raise LibraryError(
                [f"{name} is used by {', '.join(used_by)}. Change or delete those first."]
            )
        path.unlink()
