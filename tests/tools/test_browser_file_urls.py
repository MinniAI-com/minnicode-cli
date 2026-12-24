r"""A browser given a page of the project by a relative path gets a file:/// URL (a model
ran chrome.exe "leafs-site\index.html" and Chrome said the site can't be
reached)."""

import os
import pathlib

import pytest

from minni_code.tools import shell
from tests.cases import each_case


@pytest.fixture
def site(tmp_path):
    (tmp_path / "leafs-site").mkdir()
    page = tmp_path / "leafs-site" / "index.html"
    page.write_text("<h1>Leafs</h1>", encoding="utf-8")
    return tmp_path, pathlib.Path(page).as_uri()


CHROME = r'"C:\Program Files\Google\Chrome\Application\chrome.exe"'


def _case_test_a_relative_page_given_to_a_browser_becomes_a_file_url(site, program, path):
    root, url = site
    if "\\" in path and os.name != "nt":
        pytest.skip("a backslash is not a folder separator off Windows")
    command, note = shell.browser_file_urls(str(root), f"{program} {path}")
    assert command == f'{program} "{url}"'
    assert url in note and "web address" in note


def test_a_relative_page_given_to_a_browser_becomes_a_file_url(site):
    each_case(
        _case_test_a_relative_page_given_to_a_browser_becomes_a_file_url,
        "program",
        [
            CHROME if os.name == "nt" else "google-chrome",
            "firefox",
            "msedge" if os.name == "nt" else "chromium",
        ],
        "path",
        [r'"leafs-site\index.html"', "leafs-site/index.html"],
        site=site,
    )


def _case_test_anything_else_is_left_as_written(site, command):
    root, _ = site
    assert shell.browser_file_urls(str(root), command) == (command, "")


def test_anything_else_is_left_as_written(site):
    each_case(
        _case_test_anything_else_is_left_as_written,
        "command",
        [
            "firefox https://example.com/leafs-site/index.html",  # a URL stays a URL
            "firefox --new-window",  # options stay
            "firefox missing.html",  # no such file: as written
            "python leafs-site/index.html",  # not a browser
            "firefox leafs-site/index.html && echo done",  # a chain is left to the shell
        ],
        site=site,
    )


def test_a_full_path_is_left_as_written(site):
    root, _ = site
    full = str(root / "leafs-site" / "index.html")
    command = f'firefox "{full}"'
    assert shell.browser_file_urls(str(root), command) == (command, "")


def test_run_shell_runs_the_url_and_tells_the_model(site, monkeypatch):
    root, url = site
    ran = []
    monkeypatch.setattr(shell, "check_command", lambda workdir, command: None)
    monkeypatch.setattr(
        shell,
        "_run_process",
        lambda command, workdir, timeout: ran.append(command) or (0, "", "done"),
    )
    out = shell.run_shell(str(root), "firefox leafs-site/index.html")
    assert ran == [f'firefox "{url}"']
    assert out.startswith(f"(opened leafs-site/index.html as {url}")
