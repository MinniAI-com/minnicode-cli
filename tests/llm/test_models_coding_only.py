"""/models offers only models that can hold a coding conversation (it used to list StarCoder2,
CLIP, a translator, a video detector and others from NVIDIA's catalog). A model the user names
with /model still works when the list leaves it out."""

import httpx

from minni_code.llm import providers

# NVIDIA's public catalog as fetched once (no key, no request spent), after the old filter.
CATALOG_2026_11_18 = [
    "bigcode/starcoder2-15b",
    "google/gemma-4-31b-it",
    "mistralai/mistral-large-4-1t-a52b",
    "nvidia/ai-synthetic-video-detector",
    "nvidia/cosmos-reason2-8b",
    "nvidia/ising-calibration-1.5-31b",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nvclip",
    "nvidia/riva-translate-4b-instruct-v2",
    "openai/gpt-oss-20b",
    "z-ai/glm-5.3-flash",
]
NOT_CODING = {
    "bigcode/starcoder2-15b",
    "nvidia/ai-synthetic-video-detector",
    "nvidia/cosmos-reason2-8b",
    "nvidia/ising-calibration-1.5-31b",
    "nvidia/nvclip",
    "nvidia/riva-translate-4b-instruct-v2",
}


def _http(ids):
    body = {"data": [{"id": i} for i in ids]}
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))


def test_nvidia_list_has_only_coding_models():
    shown = providers.list_models(_http(CATALOG_2026_11_18), providers.NVIDIA)
    assert not set(shown) & NOT_CODING
    assert set(shown) == set(CATALOG_2026_11_18) - NOT_CODING


def test_the_plans_own_models_are_never_filtered():
    from minni_code.llm import plan

    shown = set(providers.list_models(_http(plan.NVIDIA_CHAIN), providers.NVIDIA))
    assert shown == set(plan.NVIDIA_CHAIN)


def test_a_model_named_by_the_user_still_runs_when_the_list_hides_it(tmp_path, monkeypatch):
    import io

    from rich.console import Console

    from minni_code.cli import commands
    from minni_code.cli.commands import SessionState
    from minni_code.core.config import Config
    from minni_code.safety import AutoApprove

    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    state = SessionState(
        console=Console(file=io.StringIO(), width=200),
        cfg=Config(provider="nvidia", model=None, root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={},
        session_id="t",
    )
    commands.handle_command("/model bigcode/starcoder2-15b", state)
    assert state.cfg.model == "bigcode/starcoder2-15b"
