"""A live walk of the dev terminal: what the screen showed that it should not. Each test names its
item."""

# The walk's tests are split by what each one protects; the rest:
#  tests/cli/test_terminal_walk.py, tests/engine/test_terminal_walk.py,
#  tests/llm/test_terminal_walk.py, tests/tools/test_terminal_walk.py

# --- 5, 7, 8, 11: facts the model needs -----------------------------------------------------


def test_the_environment_names_model_and_folder_facts():
    from minni_code.memory import loader

    # /model only for "how do I change models"; a named model switches.
    assert "how to change models, name /model" in loader.MODELS_LINE
    assert "glob **/<name>" in loader.FOLDERS_LINE and "not a model" in loader.FOLDERS_LINE
