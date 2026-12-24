"""A project's folder in MinniCode's home keeps the END of its path, so a long path still shows
the project's own name ("ti84 app" used to become c-users-<name>-appdata-local-temp-...-3e167bf1).
A folder named the old way moves once."""

import os

from minni_code.core import config


def _long_project(tmp_path):
    deep = tmp_path
    for part in ("a", "b", "c", "d", "e", "f"):
        deep = deep / (part * 10)
    project = deep / "ti84 app"
    project.mkdir(parents=True)
    return project


def test_a_long_path_keeps_the_projects_own_name(tmp_path):
    slug = config._root_slug(str(_long_project(tmp_path)))
    readable, digest = slug.rsplit("-", 1)
    assert readable.endswith("ti84-app")
    assert len(readable) <= 80 and not readable.startswith("-")
    assert len(digest) == 8


def test_a_short_path_is_named_as_before(tmp_path):
    drive = os.path.splitdrive(str(tmp_path))[0] or os.sep
    project = os.path.join(drive + os.sep, "Apps", "p")  # under 80 characters on any runner
    assert config._root_slug(project) == config._old_root_slug(project)


def test_two_long_paths_with_the_same_end_never_share_a_folder(tmp_path):
    a = _long_project(tmp_path / "one")
    b = _long_project(tmp_path / "two")
    assert config._root_slug(str(a)) != config._root_slug(str(b))


def test_a_folder_named_the_old_way_moves_once_with_its_files(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MINNI_CODE_HOME", str(home))
    project = _long_project(tmp_path / "work")
    old = home / "projects" / config._old_root_slug(str(project))
    (old / "notes").mkdir(parents=True)
    (old / "notes" / "MINNI.md").write_text("# kept\n", encoding="utf-8")
    assert old.name != config._root_slug(str(project))

    moved = config.memory_dir(str(project))
    assert moved.name == config._root_slug(str(project))
    assert (moved / "notes" / "MINNI.md").read_text(encoding="utf-8") == "# kept\n"
    assert not old.exists()
    assert config.memory_dir(str(project)) == moved  # the second call finds it in place


def test_an_existing_new_folder_is_never_written_over(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MINNI_CODE_HOME", str(home))
    project = _long_project(tmp_path / "work")
    old = home / "projects" / config._old_root_slug(str(project))
    new = home / "projects" / config._root_slug(str(project))
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    (new / "keep.txt").write_text("new", encoding="utf-8")
    assert config.memory_dir(str(project)) == new
    assert old.is_dir() and (new / "keep.txt").read_text(encoding="utf-8") == "new"
    assert os.listdir(old) == []
