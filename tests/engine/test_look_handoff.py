"""look on a model that cannot see pictures: the picture
goes to the session's free vision model and its description is the tool's result. Only that
model answers; a failure or a spent limit is said in the result. No test reaches a provider."""

import io
import json

import httpx
import pytest
from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent, attachments, look_handoff, nudges
from minni_code.llm import plan
from minni_code.llm.client import BackendError
from minni_code.llm.direct import DirectClient
from minni_code.tools import look, shell
from minni_code.tools.schemas import TOOL_SCHEMAS
from tests.cases import each_case

BLIND = "nvidia/nemotron-3-ultra-550b-a55b"
SEER = "nvidia/nemotron-3.5-super-vl-120b-a12b"
NV_HOST = "integrate.api.nvidia.com"


@pytest.fixture(autouse=True)
def _clean():
    look.take_pending()
    look_handoff.take_notes()
    yield
    look.take_pending()
    look_handoff.take_notes()


def _cfg(tmp_path, provider="nvidia", model=BLIND, **keys) -> Config:
    keys = keys or {"nvidia_api_key": "nvapi-k"}
    return Config(provider=provider, model=model, root=str(tmp_path), **keys)


def _frame(tmp_path, name="frame.png") -> str:
    pixels = bytes([10, 20, 30, 0]) * 7 + bytes([200, 100, 50, 0])
    (tmp_path / name).write_bytes(look._fit(4, 2, look.bgrx_rows(pixels, 4, 2)))
    return name


class Seer:
    """A stand-in client: records what look sent and answers as told."""

    def __init__(self, answer="A red WRONG WAY sign on a solid black box.", model=SEER):
        self.calls, self.answer, self.model = [], answer, model

    def turn(self, messages, **kw):
        self.calls.append((messages, kw))
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"message": {"role": "assistant", "content": self.answer}, "model": self.model}


def test_a_blind_model_gets_the_vision_models_description_of_the_picture(tmp_path):
    seer = Seer()
    args = {"path": _frame(tmp_path), "question": "Is the box see-through?"}
    out, failed = agent._invoke_tool(_cfg(tmp_path), "look", args, client=seer)
    assert not failed
    assert "A red WRONG WAY sign on a solid black box." in out
    assert "Nemotron 3.5 Super VL" in out and "cannot see pictures" in out
    assert out.startswith("Sent the picture frame.png.") and "next message" not in out
    assert look_handoff.CHECKED in out and look_handoff.NO_QUESTION not in out
    plain, _ = agent._invoke_tool(_cfg(tmp_path), "look", {"path": "frame.png"}, client=Seer())
    assert look_handoff.NO_QUESTION in plain and "look again with question" in plain
    messages, kw = seer.calls[0]
    assert len(seer.calls) == 1
    assert (kw["provider"], kw["model"], kw["alone"], kw["tools"]) == ("nvidia", SEER, True, None)
    sent = messages[0]["content"]
    assert attachments.IMAGE_MARKER.search(sent) and "Is the box see-through?" in sent
    # The picture itself is in the request the vision model gets.
    parts = attachments.openai_messages(messages)[0]["content"]
    assert any(p.get("type") == "image_url" for p in parts if isinstance(p, dict))
    assert attachments.model_sees_images("nvidia", SEER)
    # Nothing is left to arrive as a picture in the blind model's next message.
    assert look.take_pending() == []


def test_the_person_is_told_the_picture_went_to_the_vision_model(tmp_path):
    cfg = _cfg(tmp_path)
    out = io.StringIO()
    console = Console(file=out, width=200)
    args = {"path": _frame(tmp_path)}
    result = agent._execute_tool(console, cfg, agent.AutoApprove(), "look", args, client=Seer())
    assert "description by Nemotron 3.5 Super VL" in result
    assert "Sent the picture frame.png to Nemotron 3.5 Super VL." in out.getvalue()


def test_a_failed_description_is_said_plainly_and_is_a_failure(tmp_path):
    def check(answer, model, said, tmp_path):
        seer = Seer(answer, model)
        out, failed = agent._invoke_tool(
            _cfg(tmp_path), "look", {"path": _frame(tmp_path)}, client=seer
        )
        assert failed and out.startswith("Tool error: the picture was taken, but Nemotron 3.5")
        assert said in out and "Nothing was looked at" in out
        assert len(seer.calls) == 1  # asked once here; never another model
        assert look.take_pending() == []

    each_case(
        check,
        "answer,model,said",
        [
            (BackendError("provider error (HTTP 429): slow down", retry_after=20), SEER, "429"),
            (BackendError("rate limited", retry_after=5), SEER, "request limit was reached"),
            (BackendError("no connection", offline=True), SEER, "no connection"),
            ("", SEER, "its reply was empty"),
            ("A kart.", BLIND, f"another model answered in its place ({BLIND})"),
        ],
        tmp_path=tmp_path,
    )


def test_openrouter_uses_its_free_vision_model_and_a_local_model_is_still_refused(tmp_path):
    seer = Seer(model="nvidia/nemotron-3.5-super-vl:free")
    cfg = _cfg(tmp_path, "openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free")
    cfg.openrouter_api_key = "sk-or-k"
    out, failed = agent._invoke_tool(cfg, "look", {"path": _frame(tmp_path)}, client=seer)
    assert not failed and seer.calls[0][1]["model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert look_handoff.SEERS["openrouter"][0].endswith(":free")  # never a paid copy

    def refused(provider, model, key, tmp_path):
        seer = Seer()
        cfg = Config(provider=provider, model=model, root=str(tmp_path), nvidia_api_key=key)
        out, failed = agent._invoke_tool(cfg, "look", {"path": "frame.png"}, client=seer)
        assert failed and out == agent.LOOK_BLIND and seer.calls == []

    each_case(
        refused,
        "provider,model,key",
        [("local", "qwen", "nvapi-k"), ("nvidia", BLIND, "")],  # the second: no key for it
        tmp_path=tmp_path,
    )


def test_a_model_that_sees_gets_the_picture_itself(tmp_path):
    seer = Seer()
    cfg = _cfg(tmp_path, model=SEER)
    args = {"path": _frame(tmp_path), "question": "ignored"}
    out, failed = agent._invoke_tool(cfg, "look", args, client=seer)
    assert not failed and "next message" in out and seer.calls == []
    assert len(look.take_pending()) == 1


def test_no_window_or_a_flat_colour_asks_nobody(tmp_path, monkeypatch):
    monkeypatch.setattr(look.sys, "platform", "win32")
    monkeypatch.setitem(shell._BACKGROUND, 7, {"command": "game"})
    monkeypatch.setattr(look, "process_tree", lambda pid: {pid})
    monkeypatch.setattr(look, "capture", lambda hwnd: (4, 2, [bytes(12)] * 2))  # all black
    for window, said in ((None, "has no window open yet"), ((1, "Game"), "gave one flat colour")):
        monkeypatch.setattr(look, "largest_window", lambda pids, window=window: window)
        seer = Seer()
        out, failed = agent._invoke_tool(_cfg(tmp_path), "look", {"pid": 7}, client=seer)
        assert said in out and not failed and seer.calls == []


def test_looks_schema_takes_a_question():
    schema = next(t["function"] for t in TOOL_SCHEMAS if t["function"]["name"] == "look")
    assert "question" in schema["parameters"]["properties"]
    assert "description of it" in schema["description"]


def test_the_look_nudges_reach_a_blind_model_that_has_a_vision_model(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "background_processes", lambda: [])
    stats = {"files_changed_this_turn": True}
    reply = {"content": "Done. I did not look at the screen."}
    assert nudges._can_look(_cfg(tmp_path))
    assert agent._look_at_a_frame_due(_cfg(tmp_path), stats, reply)
    local = Config(provider="local", model="qwen", root=str(tmp_path))
    assert not nudges._can_look(local)
    assert not agent._look_at_a_frame_due(local, stats, reply)
    monkeypatch.setattr(shell, "background_processes", lambda: [{"pid": 9}])
    monkeypatch.setattr(look, "has_window", lambda pid: True)
    assert agent._look_due(_cfg(tmp_path), stats, {"content": "The box is drawn now."})
    assert not agent._look_due(local, stats, {"content": "The box is drawn now."})


def _answer(text):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 3},
        },
    )


def _direct(handler) -> DirectClient:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return DirectClient(
        nvidia_api_key="nvapi-k", openrouter_api_key="sk-or-k", http=http, sleep=lambda s: None
    )


def test_through_the_real_client_only_the_vision_model_is_asked(tmp_path):
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append((request.url.host, body["model"], body))
        return _answer("A grey road and a red kart.")

    out, failed = agent._invoke_tool(
        _cfg(tmp_path), "look", {"path": _frame(tmp_path)}, client=_direct(handler)
    )
    assert not failed and "A grey road and a red kart." in out
    assert [(host, model) for host, model, _ in asked] == [(NV_HOST, SEER)]
    content = asked[0][2]["messages"][0]["content"]
    assert any(p.get("type") == "image_url" for p in content)
    assert "tools" not in asked[0][2] or not asked[0][2]["tools"]


def test_a_vision_model_that_fails_is_never_replaced_by_the_next_model(tmp_path):
    def check(status, said, tmp_path):
        asked = []

        def handler(request):
            asked.append((request.url.host, json.loads(request.content)["model"]))
            return httpx.Response(status, json={"error": {"message": "no"}})

        out, failed = agent._invoke_tool(
            _cfg(tmp_path), "look", {"path": _frame(tmp_path)}, client=_direct(handler)
        )
        assert failed and "gave no description" in out and said in out
        assert asked == [(NV_HOST, SEER)]  # once, and never the chain's other models

    each_case(check, "status,said", [(429, "429"), (500, "no"), (404, "no")], tmp_path=tmp_path)


def test_alone_keeps_one_candidate_of_the_plan():
    c = _direct(lambda request: _answer("x"))
    whole = c._plan({"provider": "nvidia", "model": SEER})
    assert len(whole) > 1 and whole[0].model == SEER
    only = c._plan({"provider": "nvidia", "model": SEER, "alone": True})
    assert [(x.spec.name, x.model) for x in only] == [("nvidia", SEER)]
    assert SEER in plan.NVIDIA_CHAIN
