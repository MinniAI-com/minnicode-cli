"""The local model from nothing: install Ollama, start it, download a model that fits.
A stand-in machine plays the computer, so nothing here installs, starts or downloads."""

import io
import json

import httpx
import pytest
from rich.console import Console

from minni_code.cli import onboarding, settings
from minni_code.install import local_setup
from tests.cases import each_case

BIG, SMALL = local_setup.BIG_MODEL[0], local_setup.SMALL_MODEL[0]


class FakeMachine:
    """A computer with or without Ollama, a running server and models."""

    def __init__(self, installed=False, running=False, models=(), winget=True, vram=12282):
        self.installed, self.running, self.have = installed, running, list(models)
        self.winget, self.vram = winget, vram
        self.did = []
        self.install_works = self.start_works = self.pull_works = self.copy_works = True

    def find_ollama(self):
        return "C:/Ollama/ollama.exe" if self.installed else None

    def has_winget(self):
        return self.winget

    def recommended(self):
        return local_setup.recommend(self.vram, 32000, "Windows")

    def install(self):
        self.did.append("install")
        self.installed = self.install_works
        return (True, "Ollama is installed.") if self.install_works else (False, "winget: no")

    def start(self, path):
        self.did.append("start")
        self.running = self.start_works
        return self.start_works

    def pull(self, model, say):
        self.did.append(f"pull {model}")
        say("50% of 9.0 GB")
        if self.pull_works:
            self.have.append(model)
        return (True, "") if self.pull_works else (False, "the download stopped: ReadTimeout")

    def make_copy(self, model):
        self.did.append(f"copy {model}")
        if not self.copy_works:
            return None
        self.have.append(local_setup.copy_name(model))
        return local_setup.copy_name(model)

    def probe(self, port):
        return list(self.have) if self.running and port == local_setup.OLLAMA_PORT else None


class Menu:
    """Answers the menus in order and keeps what each one offered."""

    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, title, text, rows, default=None):
        self.seen.append((title, text, [value for value, _ in rows], [label for _, label in rows]))
        return self.answers.pop(0) if self.answers else None


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def _run(machine, answers, opener=None, monkeypatch=None):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    menu = Menu(answers)
    picked = onboarding.setup_local(
        console, menu, lambda *a: "", probe=machine.probe, machine=machine
    )
    return picked, menu, console.file.getvalue()


def test_from_nothing_to_a_working_model_in_three_choices(user_cfg):
    # No Ollama at all: install it (a yes first), it is started, the model is downloaded,
    # MinniCode's 32k copy is what gets saved.
    machine = FakeMachine()
    picked, menu, said = _run(machine, [onboarding._INSTALL, onboarding._YES, onboarding._PULL])
    copy = local_setup.copy_name(BIG)
    assert picked == (11434, copy)
    assert machine.did == ["install", "start", f"pull {BIG}", f"copy {BIG}"]
    assert json.loads(user_cfg.read_text()) == {"local_port": 11434, "local_model": copy}
    first = menu.seen[0]
    assert first[1] == onboarding.LOCAL_NEEDS_OLLAMA and first[2][0] == onboarding._INSTALL
    assert "winget install Ollama.Ollama" in menu.seen[1][1]  # what will run, before the yes
    assert "50% of 9.0 GB" in said
    assert "OLLAMA_CONTEXT_LENGTH" not in said  # the copy has its context: no homework


def test_nothing_is_installed_without_the_yes(user_cfg):
    machine = FakeMachine()
    picked, menu, _ = _run(machine, [onboarding._INSTALL, onboarding._QUIT, onboarding._QUIT])
    assert picked is None and machine.did == [] and not user_cfg.exists()
    assert menu.seen[1][2] == [onboarding._YES, onboarding._QUIT]


def test_without_winget_the_download_page_is_given_and_nothing_is_run(user_cfg):
    machine = FakeMachine(winget=False)
    picked, menu, said = _run(machine, [onboarding._INSTALL, onboarding._QUIT])
    assert picked is None and machine.did == []
    assert menu.seen[0][3][0] == "Open the Ollama download page"
    assert local_setup.DOWNLOAD_PAGE in said and "Look again" in said


def test_an_installed_ollama_that_is_not_running_is_started_without_a_question(user_cfg):
    machine = FakeMachine(installed=True, models=[BIG, local_setup.copy_name(BIG)])
    picked, menu, _ = _run(machine, [(11434, BIG)])
    assert machine.did == ["start", f"copy {BIG}"]
    assert picked == (11434, local_setup.copy_name(BIG))
    # It has the model already, and MinniCode's copy is not a second row to choose between.
    assert menu.seen[0][2][:1] == [(11434, BIG)] and onboarding._PULL not in menu.seen[0][2]
    assert (11434, local_setup.copy_name(BIG)) not in menu.seen[0][2]


def test_an_ollama_that_will_not_start_says_what_to_do_and_is_not_started_twice(user_cfg):
    machine = FakeMachine(installed=True)
    machine.start_works = False
    picked, menu, said = _run(machine, [onboarding._RETRY, onboarding._QUIT])
    assert picked is None and machine.did == ["start"]
    assert onboarding.LOCAL_NO_START in " ".join(said.split())


def test_a_running_ollama_with_other_models_still_offers_the_one_that_fits(user_cfg):
    machine = FakeMachine(installed=True, running=True, models=["llama3.3"])
    picked, menu, _ = _run(machine, [(11434, "llama3.3")])
    values, labels = menu.seen[0][2], menu.seen[0][3]
    assert values[0] == (11434, "llama3.3") and onboarding._PULL in values
    assert f"Download {BIG} for me (9 GB" in labels[values.index(onboarding._PULL)]
    # A model the person already had gets its 32k copy too: nothing for them to set.
    assert picked == (11434, "minnicode-llama3.3") and machine.did == ["copy llama3.3"]


def test_a_failed_download_saves_nothing_and_can_be_chosen_again(user_cfg):
    machine = FakeMachine(installed=True, running=True)
    machine.pull_works = False
    picked, menu, said = _run(machine, [onboarding._PULL, onboarding._QUIT])
    assert picked is None and not user_cfg.exists()
    assert "did not finish" in said and onboarding._PULL in menu.seen[1][2]


def test_when_the_copy_cannot_be_made_the_model_itself_is_saved_with_the_context_advice(
    user_cfg,
):
    machine = FakeMachine(installed=True, running=True, vram=8192)
    machine.copy_works = False
    picked, _, said = _run(machine, [onboarding._PULL])
    assert picked == (11434, SMALL)
    assert "OLLAMA_CONTEXT_LENGTH" in said


def test_a_test_that_passes_only_a_probe_gets_no_machine(user_cfg, monkeypatch):
    # The real Machine would look for, and start, the real Ollama on the test computer.
    def boom(*a, **k):
        raise AssertionError("a real Machine was made")

    monkeypatch.setattr(local_setup, "this_machine", boom)
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    menu = Menu([onboarding._QUIT])
    assert onboarding.setup_local(console, menu, lambda *a: "", probe=lambda p: None) is None
    assert menu.seen[0][1] == onboarding.LOCAL_NO_SERVER


def _case_test_the_model_offered_fits_the_computer(vram, ram, system, model):
    name, gigabytes, why = local_setup.recommend(vram, ram, system)
    assert name == model and gigabytes > 0 and why
    if vram is None and system == "Windows":
        assert "slowly" in why


def test_the_model_offered_fits_the_computer():
    each_case(
        _case_test_the_model_offered_fits_the_computer,
        "vram, ram, system, model",
        [
            (12282, 32000, "Windows", BIG),
            (8192, 32000, "Windows", SMALL),
            (None, 64000, "Windows", SMALL),  # no NVIDIA card: the small one, and it says slowly
            (None, 32000, "Darwin", BIG),
            (None, 16000, "Darwin", SMALL),
        ],
    )


def test_the_copy_is_named_once():
    assert local_setup.copy_name(BIG) == "minnicode-" + BIG
    assert local_setup.copy_name(local_setup.copy_name(BIG)) == "minnicode-" + BIG


# -- Machine against a stand-in Ollama: only 127.0.0.1 is ever asked -------------------------


def _ollama(monkeypatch, handler):
    asked = []

    def serve(request):
        asked.append((request.method, str(request.url), json.loads(request.content or b"{}")))
        return handler(request)

    transport = httpx.MockTransport(serve)

    def get(url, **kw):
        return httpx.Client(transport=transport).get(url)

    def post(url, json=None, **kw):
        return httpx.Client(transport=transport).post(url, json=json)

    def stream(method, url, json=None, **kw):
        return httpx.Client(transport=transport).stream(method, url, json=json)

    monkeypatch.setattr(local_setup.httpx, "get", get)
    monkeypatch.setattr(local_setup.httpx, "post", post)
    monkeypatch.setattr(local_setup.httpx, "stream", stream)
    return asked


def test_pull_asks_only_the_local_ollama_and_reports_each_tenth_once(monkeypatch):
    gib = 10**9  # the menu's GB, so the progress and the choice agree (9 GB)
    lines = [
        {"status": "pulling manifest"},
        {"status": "pulling", "total": 9 * gib, "completed": 0},
        {"status": "pulling", "total": 9 * gib, "completed": 1 * gib},
        {"status": "pulling", "total": 9 * gib, "completed": int(1.1 * gib)},
        {"status": "pulling", "total": 9 * gib, "completed": 9 * gib},
        {"status": "pulling", "total": 1000, "completed": 1000},  # a small file: not counted
        {"status": "success"},
    ]
    body = "\n".join(json.dumps(line) for line in lines)
    asked = _ollama(monkeypatch, lambda r: httpx.Response(200, text=body))
    steps = []
    assert local_setup.Machine().pull(BIG, steps.append) == (True, "")
    assert steps == ["0% of 9.0 GB", "10% of 9.0 GB", "100% of 9.0 GB"]
    assert asked == [("POST", "http://127.0.0.1:11434/api/pull", {"model": BIG})]


def test_pull_reports_ollamas_own_error(monkeypatch):
    body = json.dumps({"error": "pull model manifest: file does not exist"})
    _ollama(monkeypatch, lambda r: httpx.Response(200, text=body))
    worked, why = local_setup.Machine().pull("no-such-model", lambda s: None)
    assert not worked and "file does not exist" in why


def test_the_copy_is_made_from_the_model_with_a_32k_context(monkeypatch):
    asked = _ollama(monkeypatch, lambda r: httpx.Response(200, json={"status": "success"}))
    monkeypatch.setattr(local_setup.Machine, "video_memory_mib", lambda self: 12282)
    assert local_setup.Machine().make_copy(SMALL) == "minnicode-" + SMALL
    method, url, body = asked[0]
    assert (method, url) == ("POST", "http://127.0.0.1:11434/api/create")
    assert body["from"] == SMALL and body["parameters"] == {"num_ctx": 32768}
    # The 14B model does not fit a 12 GB card at 32k: its copy gets 16k there.
    local_setup.Machine().make_copy(BIG)
    assert asked[1][2]["parameters"] == {"num_ctx": 16384}


def _case_test_the_context_fits_the_card(model, vram, context):
    from minni_code.llm import plan

    assert local_setup.context_for(model, vram) == context
    assert context >= plan.LOCAL_MIN_CONTEXT  # never under what MinniCode stops at


def test_the_context_fits_the_card():
    each_case(
        _case_test_the_context_fits_the_card,
        "model, vram, context",
        [
            (BIG, 12282, 16384),  # measured: 66% on the card at 32k, 84% at 16k
            (BIG, 16376, 32768),
            (BIG, 24564, 32768),
            (BIG, None, 32768),  # a Mac's shared memory: only offered with 24 GB or more
            (SMALL, 8192, 32768),
            ("llama3.3", 12282, 32768),  # a model the person chose: MinniCode does not guess
        ],
    )


def test_the_install_command_is_winget_for_ollama_and_nothing_else():
    assert local_setup.WINGET_COMMAND[:4] == ("winget", "install", "--id", "Ollama.Ollama")
    assert "--exact" in local_setup.WINGET_COMMAND
