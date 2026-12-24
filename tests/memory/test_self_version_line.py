"""Asked to look at its own source, the model read an older checkout and said 0.18.1 while 0.19.1
ran. The ENVIRONMENT turn now names the running version and its package folder; the system prompt
does not change."""

import os

import minni_code
from minni_code.core.config import Config
from minni_code.memory import loader


def test_the_environment_turn_names_the_running_version_not_the_folder(tmp_path):
    block = loader.environment_block(Config(provider="nvidia", model=None, root=str(tmp_path)))
    package = os.path.dirname(os.path.abspath(minni_code.__file__))
    line = next(ln for ln in block.splitlines() if ln.startswith("minnicode: "))
    assert minni_code.__version__ in line
    assert "not another checkout" in line and 'minnicode_state "setup"' in line
    # Named in every session, the folder drew the model into MinniCode's source for a question
    # about the person's own project (agentic test set on Haiku).
    assert package not in block


def test_setup_names_the_running_copy(tmp_path):
    from minni_code.tools import help_tools

    package = os.path.dirname(os.path.abspath(minni_code.__file__))
    text = help_tools.setup_text(Config(provider="nvidia", model=None, root=str(tmp_path)))
    assert f"MinniCode's own code, the copy running now: {package}" in text


def test_the_system_prompt_does_not_carry_it(tmp_path):
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    assert "this session runs MinniCode" not in loader.load_system_prompt(cfg)
