from minni_code.tools import search


def test_search_never_greps_secret_file_contents(tmp_path):
    (tmp_path / ".env").write_text("TOKEN=abc123\n")
    (tmp_path / "app.py").write_text("TOKEN = 'abc123'\n")

    out = search.search_files(str(tmp_path), glob="*", pattern="abc123")

    assert "app.py:1:" in out
    assert ".env" not in out


def test_search_still_lists_secret_filenames_without_pattern(tmp_path):
    (tmp_path / ".env").write_text("TOKEN=abc123\n")

    out = search.search_files(str(tmp_path), glob=".env")

    assert out.strip() == ".env"  # the name is not a secret; the contents are
