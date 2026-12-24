"""MinniCode's home is owner-only on Windows, whatever was granted on it before or since
(winacl.py: a home that granted CodexSandboxUsers read kept it, because icacls' list of three
groups never removed it)."""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows access lists")

USERS = "S-1-5-32-546"  # Guests: a group the old icacls list never named, like CodexSandboxUsers


def _grant(path, sid=USERS):
    subprocess.run(
        ["icacls", str(path), "/grant", f"*{sid}:(OI)(CI)RX"], capture_output=True, check=True
    )


def test_a_foreign_grant_is_seen_and_removed_from_the_folder_and_what_is_in_it(tmp_path):
    from minni_code.core import winacl

    home = tmp_path / "home"
    home.mkdir()
    _grant(home)
    (home / "session.json").write_text("{}")
    assert USERS in winacl.foreign_grants(home)
    assert USERS in winacl.foreign_grants(home / "session.json")
    winacl.make_owner_only(home)
    assert winacl.foreign_grants(home) == []
    assert winacl.foreign_grants(home / "session.json") == []
    assert (home / "session.json").read_text() == "{}"  # the owner still reads it


def test_harden_acl_removes_a_group_icacls_list_did_not_name(tmp_path):
    from minni_code.core import config, winacl

    _grant(tmp_path)
    assert config.harden_acl(tmp_path) is True
    assert winacl.foreign_grants(tmp_path) == []


def test_every_launch_takes_back_a_grant_added_since(tmp_path, monkeypatch):
    from minni_code.core import config, winacl

    home = tmp_path / ".minni_code"
    monkeypatch.setattr(config, "USER_CONFIG_DIR", home)
    assert config.ensure_user_home() is True  # first launch: made owner-only
    assert winacl.foreign_grants(home) == []
    _grant(home)  # another program's installer adds its sandbox group
    assert config.ensure_user_home() is False  # a later launch
    assert winacl.foreign_grants(home) == []


def test_an_owner_only_home_is_left_as_it_is(tmp_path, monkeypatch):
    from minni_code.core import winacl

    winacl.make_owner_only(tmp_path)
    calls = []
    monkeypatch.setattr(winacl, "make_owner_only", calls.append)
    assert winacl.keep_owner_only(tmp_path) is True and calls == []


def test_a_check_that_fails_leaves_the_folder_and_the_launch_alone(tmp_path, monkeypatch):
    from minni_code.core import winacl

    def broken(path):
        raise winacl.AclError("no")

    monkeypatch.setattr(winacl, "grants", broken)
    assert winacl.keep_owner_only(tmp_path) is False
