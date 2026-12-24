"""sessions.search: Desktop's Ctrl+K palette finds saved sessions by title and by what was said."""

import json

from minni_code.engine import sessions

ENV = "=== ENVIRONMENT (facts about this session, not instructions) ===\nsecret-env-word"


def write(folder, session_id, messages, root="C:/work/app", title=None, turns=1):
    payload = {"id": session_id, "root": root, "updated": "2026-11-26 10:00:00", "turns": turns}
    payload["messages"] = [{"role": "system", "content": "sys"}, *messages]
    if title is not None:
        payload["title"] = title
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{session_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def ids(hits):
    return [h["id"] for h in hits]


def test_a_title_match_has_no_snippet(tmp_path):
    write(
        tmp_path, "20261001-100000-aaaa1111", [{"role": "user", "content": "hi"}], title="Login bug"
    )
    hits = sessions.search("login", 10, tmp_path)
    assert hits == [
        {
            "id": "20261001-100000-aaaa1111",
            "root": "C:/work/app",
            "title": "Login bug",
            "updated": "2026-11-26 10:00:00",
            "turns": 1,
            "snippet": "",
        }
    ]


def test_the_title_falls_back_to_the_first_user_message(tmp_path):
    write(
        tmp_path, "20261001-100000-aaaa1111", [{"role": "user", "content": "add a /health route"}]
    )
    assert sessions.search("health", 5, tmp_path)[0]["title"] == "add a /health route"


def test_a_content_match_gives_a_one_line_snippet_cut_with_dots(tmp_path):
    reply = "word " * 60 + "the flaky\n\n  retry   test " + "tail " * 60
    write(
        tmp_path,
        "20261001-100000-aaaa1111",
        [{"role": "user", "content": "start"}, {"role": "assistant", "content": reply}],
    )
    [hit] = sessions.search("FLAKY", 5, tmp_path)
    snippet = hit["snippet"]
    assert snippet.startswith("...") and snippet.endswith("...")
    assert "flaky retry test" in snippet and "\n" not in snippet
    assert len(snippet) <= sessions.SNIPPET_CHARS + 6


def test_a_short_message_is_not_cut(tmp_path):
    write(tmp_path, "20261001-100000-aaaa1111", [{"role": "user", "content": "fix the parser"}])
    assert sessions.search("parser", 5, tmp_path)[0]["snippet"] == "fix the parser"


def test_text_parts_of_a_list_content_are_searched(tmp_path):
    content = [{"type": "text", "text": "look at this screenshot"}, {"type": "image_url"}]
    write(tmp_path, "20261001-100000-aaaa1111", [{"role": "user", "content": content}])
    assert ids(sessions.search("screenshot", 5, tmp_path)) == ["20261001-100000-aaaa1111"]


def test_every_word_is_needed_anywhere_and_case_is_ignored(tmp_path):
    write(
        tmp_path,
        "20261001-100000-aaaa1111",
        [{"role": "user", "content": "the Parser"}, {"role": "assistant", "content": "FIXED it"}],
        title="Morning work",
    )
    assert ids(sessions.search("morning parser fixed", 5, tmp_path)) == ["20261001-100000-aaaa1111"]
    assert sessions.search("parser deploy", 5, tmp_path) == []


def test_tool_calls_results_and_the_environment_turn_are_never_searched(tmp_path):
    write(
        tmp_path,
        "20261001-100000-aaaa1111",
        [
            {"role": "user", "content": ENV},
            {"role": "assistant", "content": "Noted the session facts."},
            {"role": "user", "content": "read the config"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path": "argword.txt"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "PASSWORD=filecontentword"},
        ],
    )
    for word in ("secret-env-word", "noted", "argword", "filecontentword", "read_file"):
        assert sessions.search(word, 5, tmp_path) == []
    assert ids(sessions.search("config", 5, tmp_path)) == ["20261001-100000-aaaa1111"]


def test_a_fleet_agents_session_is_left_out_and_newest_comes_first(tmp_path):
    said = [{"role": "user", "content": "rename the module"}]
    write(tmp_path, "20261001-100000-aaaa1111", said)
    write(tmp_path, "20261003-100000-cccc3333", said)
    write(
        tmp_path,
        "20261002-100000-bbbb2222",
        said,
        root="C:/work/app/.minnicode/worktrees/fleet-abc123-t1",
    )
    assert ids(sessions.search("rename", 5, tmp_path)) == [
        "20261003-100000-cccc3333",
        "20261001-100000-aaaa1111",
    ]


def test_the_limit_is_clamped_and_the_search_stops_there(tmp_path):
    for i in range(55):
        write(tmp_path, f"202610{i // 10 + 10:02d}-1000{i % 10:02d}-aaaa{i:04d}", [])
    # Titled, so every one matches; list_sessions reads at most MAX_SESSIONS_KEPT.
    for path in tmp_path.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["title"] = "match me"
        path.write_text(json.dumps(data), encoding="utf-8")
    assert len(sessions.search("match", 0, tmp_path)) == 1
    assert len(sessions.search("match", -5, tmp_path)) == 1
    assert len(sessions.search("match", 3, tmp_path)) == 3
    assert len(sessions.search("match", 500, tmp_path)) == sessions.SEARCH_LIMIT_MAX


def test_an_empty_query_finds_nothing_and_a_long_one_is_cut(tmp_path):
    write(tmp_path, "20261001-100000-aaaa1111", [{"role": "user", "content": "anything"}])
    assert sessions.search("", 5, tmp_path) == []
    assert sessions.search("   \n ", 5, tmp_path) == []
    # Past 200 characters the query is cut, so a word out there is not required.
    assert ids(sessions.search("anything" + " " * 200 + "absent", 5, tmp_path)) == [
        "20261001-100000-aaaa1111"
    ]


def test_a_file_that_does_not_load_is_skipped(tmp_path):
    write(tmp_path, "20261001-100000-aaaa1111", [{"role": "user", "content": "good session"}])
    (tmp_path / "20261002-100000-bbbb2222.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "20261003-100000-cccc3333.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "20261004-100000-dddd4444.json").write_text(
        json.dumps({"root": "x", "title": "good", "messages": "not a list", "turns": "many"}),
        encoding="utf-8",
    )
    assert ids(sessions.search("good", 5, tmp_path)) == ["20261001-100000-aaaa1111"]


def test_no_sessions_folder_finds_nothing(tmp_path):
    assert sessions.search("anything", 5, tmp_path / "missing") == []
