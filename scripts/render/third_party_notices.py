"""Write src/minni_code/THIRD_PARTY_NOTICES.txt: the license of every package MinniCode ships.

The Windows exe bundles Python, MinniCode's runtime dependencies and the packages they pull in,
and PyInstaller's bootloader; their licenses (MIT, BSD, PSF, MPL-2.0) require their notices to
travel with every copy. This reads them from the environment the build runs in, so the file
always matches what that build bundles: the release workflow runs it right before PyInstaller.
`minnicode --licenses` prints the file.

    python scripts/render/third_party_notices.py            # write the file
    python scripts/render/third_party_notices.py --check    # exit 1 if a shipped package is missing
"""

from __future__ import annotations

import importlib.metadata as md
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "src" / "minni_code" / "THIRD_PARTY_NOTICES.txt"
DIRECT = ("httpx", "rich", "python-dotenv", "prompt_toolkit")  # requirements.txt
LICENSE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE)", re.I)
RULE = "=" * 78


def _key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime_closure() -> list[md.Distribution]:
    """The direct dependencies and everything they require, as installed here. Extras are
    skipped; a dependency behind a platform or version marker is included when installed."""
    seen: dict[str, md.Distribution] = {}
    todo = list(DIRECT)
    while todo:
        name = todo.pop()
        if _key(name) in seen:
            continue
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        seen[_key(name)] = dist
        for req in dist.requires or []:
            if "extra ==" not in req:
                todo.append(re.split(r"[ ;<>=!~\[(]", req, maxsplit=1)[0])
    return [seen[k] for k in sorted(seen)]


def _license_id(dist: md.Distribution) -> str:
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return expression
    classifiers = [
        c.rsplit(" :: ", 1)[-1]
        for c in meta.get_all("Classifier") or []
        if c.startswith("License ::")
    ]
    if classifiers:
        return ", ".join(classifiers)
    return (meta.get("License") or "see the license text below").splitlines()[0][:80]


def _home(dist: md.Distribution) -> str:
    meta = dist.metadata
    for entry in meta.get_all("Project-URL") or []:
        label, _, url = entry.partition(",")
        if label.strip().lower() in ("source", "source code", "repository", "homepage", "home"):
            return url.strip()
    return meta.get("Home-page") or f"https://pypi.org/project/{dist.metadata['Name']}/"


def _texts(dist: md.Distribution) -> list[str]:
    texts = []
    for f in dist.files or []:
        if LICENSE_FILE.match(f.name):
            try:
                texts.append(f.read_text(encoding="utf-8").strip())
            except (OSError, UnicodeDecodeError):
                continue
    return texts


def _python_license() -> str:
    base = Path(sys.base_prefix)
    for candidate in (
        base / "LICENSE.txt",
        base / "LICENSE",
        *base.glob("lib/python3*/LICENSE.txt"),
    ):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace").strip()
    return "Python Software Foundation License Version 2: https://docs.python.org/3/license.html"


def render() -> str:
    parts = [
        "MinniCode third-party notices",
        "",
        "MinniCode ships the following open-source software. Each is used under its own license,",
        "reproduced below. MinniCode's wheel carries the packages, each with its own license",
        "files. Python and PyInstaller's bootloader, the last two here, come only with a Windows",
        "exe.",
        "",
    ]
    for dist in runtime_closure():
        name, version = dist.metadata["Name"], dist.version
        parts += [
            RULE,
            f"{name} {version}",
            f"License: {_license_id(dist)}",
            f"Source: {_home(dist)}",
            RULE,
            "",
        ]
        texts = _texts(dist)
        parts += (
            [*(t + "\n" for t in texts)]
            if texts
            else ["(no license file shipped; see the source above)", ""]
        )
        if _key(name) == "certifi":
            parts += [
                "certifi's cacert.pem is covered by the Mozilla Public License 2.0. Its unmodified",
                "source is available at https://github.com/certifi/python-certifi.",
                "",
            ]
    parts += [
        RULE,
        f"Python {sys.version_info.major}.{sys.version_info.minor} (bundled in the Windows exe)",
        "License: PSF-2.0",
        "Source: https://www.python.org/",
        RULE,
        "",
        _python_license(),
        "",
    ]
    parts += [
        RULE,
        "PyInstaller bootloader (the Windows exe only)",
        "License: GPL-2.0-or-later WITH the PyInstaller bootloader exception",
        "Source: https://github.com/pyinstaller/pyinstaller",
        RULE,
        "",
        "The exe starts through PyInstaller's bootloader. Its license carries an exception that",
        "allows it to be distributed with programs under any license, unmodified, as here.",
        "",
    ]
    return "\n".join(parts).rstrip() + "\n"


# Installed only on Python 3.10 (a marker in requirements.lock). The exe is built on a newer
# Python, so it never ships there.
NOT_IN_THE_EXE = {"exceptiongroup"}


def missing_from(text: str) -> list[str]:
    """Shipped packages the notices file does not name."""
    return [
        d.metadata["Name"]
        for d in runtime_closure()
        if d.metadata["Name"] not in NOT_IN_THE_EXE and f"\n{d.metadata['Name']} " not in text
    ]


def main(argv: list[str]) -> int:
    if "--check" in argv:
        missing = missing_from(OUT.read_text(encoding="utf-8") if OUT.exists() else "")
        if missing:
            print(
                f"{OUT.name} is missing: {', '.join(missing)}. "
                "Run: python scripts/render/third_party_notices.py"
            )
            return 1
        print(f"{OUT.name} names every shipped package.")
        return 0
    OUT.write_text(render(), encoding="utf-8", newline="\n")
    print(
        f"wrote {OUT.relative_to(ROOT)} ({len(runtime_closure())} packages + Python + PyInstaller)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
