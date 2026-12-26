"""What MinniCode itself makes in a project's .minnicode/ is on fs.OPEN_IN_MINNICODE_DIR. Any other
folder there may be another program's, and MinniCode writes nothing in it (test_record_writes.py):
a new folder of MinniCode's own that is not on the list could not be written by its own tools."""

import ast
import json
import re
import subprocess
from pathlib import Path

import minni_code
from minni_code.custom import agents, skills
from minni_code.custom.plugins import copied
from minni_code.memory import compile as compile_mod
from minni_code.tools import customize_tools, fs
from minni_code.workspace import worktrees

MEMORY = "# Project\n\n## Gotchas\n" + "- pytest on Windows is slow (2026-10-13)\n" * 60


def test_everything_minnicode_makes_there_is_on_the_list(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "MINNI.md").write_text(MEMORY, encoding="utf-8")
    (root / "MINNI.local.md").write_text(MEMORY, encoding="utf-8")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)

    worktrees.create(str(root), "a task")  # /worktree and /spawn
    for layout in compile_mod.layouts("MINNI.md"):  # /memory apply --write
        plan = compile_mod.plan_split(str(root), layout)
        compile_mod.write_plan(str(root), plan, today="2026-12-26")
    customize_tools.customize(
        str(root), kind="skill", name="deploy", value="Run make.", scope="project"
    )
    # Yours, not the project's: an agent, and what a plugin's copy saves.
    agents.save_raw({"name": "looker", "title": "L", "instructions": "Look.", "tools": ["read"]})
    copied.save_agent({"name": "other", "title": "O", "instructions": "Look.", "tools": ["read"]})

    made = {path.name.lower() for path in (root / ".minnicode").iterdir()}
    assert made == fs.OPEN_IN_MINNICODE_DIR
    assert (root / skills.PROJECT_DIR / "deploy.md").is_file()


def test_every_folder_there_that_the_code_names_is_on_the_list():
    """The first test cannot make what it does not know of, so this one reads the code."""
    named = set()
    for path in Path(minni_code.__file__).parent.rglob("*.py"):
        if "_generated" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) not in docs:
                    named |= set(re.findall(r"\.minnicode[\\/]+([\w-][\w.-]*)", node.value))
    assert {name.lower() for name in named} == fs.OPEN_IN_MINNICODE_DIR, json.dumps(sorted(named))
