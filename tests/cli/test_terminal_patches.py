"""The terminal's patches to prompt_toolkit go on when it loads, whenever that is."""

import subprocess
import sys


def test_the_terminal_patches_still_go_on_when_prompt_toolkit_loads():
    probe = (
        "import minni_code.cli.input, sys\n"
        "assert 'prompt_toolkit' not in sys.modules\n"
        "from prompt_toolkit.application import Application\n"
        "from prompt_toolkit.renderer import Renderer\n"
        "assert Application.cpr_not_supported_callback(object()) is None\n"
        "assert Renderer.request_absolute_cursor_position.__module__ == 'minni_code.cli.input'\n"
        "print('ok')\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=120, check=True
    )
    assert out.stdout.strip() == "ok"
