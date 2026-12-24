"""Dead ends found by a first-time-user walk (CLI and Desktop, Claude Haiku through the user's own
Claude login, sealed MINNI_CODE_HOME). One test per fix."""

# The walk's tests are split by what each one protects; the rest:
#  tests/cli/test_first_user_walk.py, tests/tools/test_first_user_walk.py

SPLIT_STUB = """# ledgerly

## Conventions
- Money is stored as integer cents, never floats.

<!-- minnimemory:ondemand-list -->
# OnDemandMemory (recall_memory("<name>") opens one)
- gotchas: open when gotchas, test, households, zero
<!-- /minnimemory:ondemand-list -->
"""


def _prompt_with_memory(tmp_path, text):
    from minni_code.core.config import Config
    from minni_code.memory import load_system_prompt

    (tmp_path / "MINNI.md").write_text(text, encoding="utf-8")
    return load_system_prompt(Config(provider="claude", model="haiku", root=str(tmp_path)))


def test_split_project_memory_says_the_modules_hold_the_rest(tmp_path, monkeypatch):
    # Interface proof, Desktop's engine on Haiku: asked for the docker-compose
    # Postgres port (in the gotchas module), the model said "the project notes don't mention
    # it" 3 times out of 3 and never called recall_memory; with the file whole it answered.
    monkeypatch.delenv("MINNI_CONTROL_CASE", raising=False)
    prompt = _prompt_with_memory(tmp_path, SPLIT_STUB)
    header = next(line for line in prompt.splitlines() if line.startswith("PROJECT MEMORY ("))
    assert "only part of the notes" in header
    assert "recall_memory" in header


def test_an_unsplit_project_memory_header_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv("MINNI_CONTROL_CASE", raising=False)
    prompt = _prompt_with_memory(tmp_path, "# app\n\n## Commands\n- Test: `pytest -q`\n")
    header = next(line for line in prompt.splitlines() if line.startswith("PROJECT MEMORY ("))
    assert "only part of the notes" not in header
