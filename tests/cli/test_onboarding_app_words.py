"""First-run dialogs speak the app's words when Desktop answers them."""

from types import SimpleNamespace

from minni_code.cli import onboarding, settings


def test_terminal_keeps_its_words(monkeypatch):
    monkeypatch.setattr(settings, "active_reader", lambda: None)
    assert onboarding._words("change it in /settings") == "change it in /settings"
    assert onboarding._quit_label() == "Quit"


def test_the_app_says_settings_and_not_now(monkeypatch):
    monkeypatch.setattr(settings, "active_reader", lambda: SimpleNamespace(remote=True))
    assert onboarding._words("change it in /settings") == "change it in Settings"
    assert onboarding._quit_label() == "Not now"


def test_the_apps_own_drivers_get_the_apps_words(monkeypatch):
    # Desktop's control agent passes its answer functions with no
    # active reader, and the key dialog still said "Quit" and "/settings".
    from rich.console import Console

    monkeypatch.setattr(settings, "active_reader", lambda: None)
    seen = []

    def choose(title, intro, rows, current):
        seen.append((intro, [label for _, label in rows]))
        return onboarding._QUIT

    def ask_text(title, intro, current):
        return None

    choose.remote = ask_text.remote = True
    onboarding.ask_for_keys(Console(file=None, quiet=True), choose, ask_text)
    intro, labels = seen[0]
    assert "Settings changes this later." in intro and "/settings" not in intro
    # The links keep their path (one read "build.nvidia.comSettings/api-keys"); they are in
    # the steps under the paste prompt.
    assert onboarding.NVIDIA_KEYS_PAGE in onboarding._words(onboarding.NVIDIA_STEPS)
    assert onboarding.KEYS_PAGE in onboarding._words(onboarding.OPENROUTER_STEPS)
    assert "Not now" in labels and "Quit" not in labels
    # The terminal's own drivers keep the terminal's words afterwards.
    onboarding._drivers(Console(quiet=True), None, None)
    assert onboarding._quit_label() == "Quit"
