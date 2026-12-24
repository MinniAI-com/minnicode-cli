"""Per-model profiles: how MinniCode should work on one model or family.

`<home>/profiles/<name>.json`, the user's only (profiles are user level):

    {"match": ["*kimi*", "moonshotai/*"],
     "identity": "# TONE +\\nOne tool call per message, then wait for its result."}

`match` is a list of globs on the model's id (case folded); `identity` is identity.md's format
(custom/levels.py) and is applied after the user's identity.md and before the project's. The
first profile, by file name, whose glob matches the model the session starts on is used, and it
is kept until /clear or a new session, even after /model (so the system prompt stays the same
and its cache holds). MinniCode ships no profiles: what each model needs is to be measured
first.
"""

from __future__ import annotations

import fnmatch
import json
import os
from dataclasses import dataclass
from typing import Optional

FOLDER = "profiles"
CAP_CHARS = 4_000


@dataclass
class Profile:
    name: str
    path: str
    match: tuple = ()
    identity: str = ""
    problem: str = ""


def folder() -> str:
    from minni_code.core.config import user_home_dir

    return str(user_home_dir() / FOLDER)


def load(path: str) -> Profile:
    name = os.path.basename(path)[:-5]
    found = Profile(name, path)
    try:
        if os.path.islink(path):
            raise OSError("a link")
        with open(path, encoding="utf-8") as f:
            raw = f.read(CAP_CHARS + 1)
        if len(raw) > CAP_CHARS:
            found.problem = f"skipped: longer than {CAP_CHARS:,} characters"
            return found
        data = json.loads(raw)
    except (OSError, ValueError) as e:
        found.problem = f"skipped: {e}"
        return found
    if not isinstance(data, dict):
        found.problem = "skipped: a profile is a JSON object"
        return found
    match = data.get("match")
    match = [match] if isinstance(match, str) else match
    if not isinstance(match, list) or not all(isinstance(m, str) and m for m in match):
        found.problem = 'skipped: "match" is a list of model id patterns'
        return found
    found.match = tuple(m.strip().lower() for m in match)
    identity = data.get("identity", "")
    if not isinstance(identity, str):
        found.problem = 'skipped: "identity" is identity.md text'
        return found
    found.identity = identity
    return found


def find() -> list:
    where = folder()
    if not os.path.isdir(where) or os.path.islink(where):
        return []
    return [
        load(os.path.join(where, entry))
        for entry in sorted(os.listdir(where))
        if entry.endswith(".json") and os.path.isfile(os.path.join(where, entry))
    ]


def for_model(model: str) -> Optional[Profile]:
    """The first usable profile whose pattern matches this model id, or None."""
    model = str(model or "").strip().lower()
    if not model:
        return None
    for profile in find():
        if profile.problem:
            continue
        if any(fnmatch.fnmatchcase(model, pattern) for pattern in profile.match):
            return profile
    return None
