"""DirectClient: MinniCode's only model client. The user's keys go from their disk
straight to NVIDIA, OpenRouter and Anthropic (llm/providers.py's fixed hosts); nothing goes
through Minni. The retry, backoff, budget and counting rules
are the base MinniClient's; this class supplies the transport.
"""

import contextlib
import os
import re
import threading
import time
from typing import TYPE_CHECKING, Optional

from minni_code import extensions
from minni_code.core import child_agent
from minni_code.llm import anthropic_api, claudecli, providers
from minni_code.llm import plan as plan_mod
from minni_code.llm.client import BackendError, MinniClient

if TYPE_CHECKING:
    import httpx


def _http() -> "httpx.Client":
    import httpx

    return httpx.Client(
        timeout=httpx.Timeout(providers.UPSTREAM_TIMEOUT_S, connect=providers.CONNECT_TIMEOUT_S)
    )


class _LazyHttp:
    """The client's httpx.Client, made on its first use. Making it at once cost every session
    start httpx's import and an SSL context (about 0.25 s of an app's start);
    `minnicode serve` makes it on a thread after ready (DirectClient.warm). Every
    attribute is the real client's."""

    def __init__(self) -> None:
        self._client = None
        self._lock = threading.Lock()

    def client(self) -> "httpx.Client":
        if self._client is None:
            with self._lock:
                if self._client is None:
                    self._client = _http()
        return self._client

    def __getattr__(self, name):
        if name.startswith("__") or name in ("_client", "_lock"):  # copy, pickle, half-built
            raise AttributeError(name)
        return getattr(self.client(), name)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()


def _error(e: Exception) -> BackendError:
    """The plan's outcome as the BackendError the loop reads: a block carries when its
    key frees up; a failure carries the provider's status in its text."""
    if isinstance(e, plan_mod.Blocked):
        return BackendError(e.detail, retry_after=e.retry_after)
    # The plan's own retryable verdict is carried: dropped, a free model's HTTP 500 after its
    # stream began (retryable to the plan, not on the client's status list) ended the whole
    # task on the first hiccup. A model that is
    # gone (404, 410) is not retried here: the loop switches model on it.
    detail = getattr(e, "detail", str(e))
    gone = re.search(r"\(HTTP (?:404|410)\)", str(detail)) is not None
    return BackendError(
        detail,
        retry_after=getattr(e, "retry_after_s", None),
        offline=getattr(e, "offline", False),
        overflow=getattr(e, "overflow", False),
        context_limit=getattr(e, "context_limit", None),
        retryable=bool(getattr(e, "retryable", False)) and not gone,
        cause=getattr(e, "cause", None),
        reason=getattr(e, "reason", None),
        partial=getattr(e, "partial", None),
    )


NO_KEY = "No {name} key is saved, so nothing was sent. /models adds one."


UNREAD_KEY = (
    "Your {name} key is saved, but MinniCode could not read it ({why}), so nothing was sent. "
    "Start MinniCode again and click Allow when macOS asks, or /models to replace the key."
)


def no_key_text(provider: Optional[str]) -> str:
    from minni_code.core import keys

    name = {"nvidia": "NVIDIA", "openrouter": "OpenRouter", "anthropic": "Anthropic"}.get(
        provider or "", "NVIDIA or OpenRouter"
    )
    why = keys.UNREAD.get(f"{provider}_api_key")
    if why:  # saved, refused or not answered this run
        return UNREAD_KEY.format(name=name, why=why.rstrip("."))
    return NO_KEY.format(name=name)


class DirectClient(MinniClient):
    def __init__(
        self,
        openrouter_api_key: str = "",
        nvidia_api_key: str = "",
        sleep=time.sleep,
        counter=None,
        http: "Optional[httpx.Client]" = None,
        clock=time.time,
        limits=None,
        local=None,
        pace_path=None,
        anthropic_api_key: str = "",
        anthropic_saved: bool = False,
    ):
        super().__init__(
            openrouter_api_key=openrouter_api_key,
            nvidia_api_key=nvidia_api_key,
            sleep=sleep,
            counter=counter,
            anthropic_api_key=anthropic_api_key,
        )
        # An Anthropic key is set up, read yet or not: Claude's models are then listed.
        self.anthropic_saved = anthropic_saved
        self._local = local  # plan.Local: the user's own model server, or None
        self._http = http or _LazyHttp()
        self.limits = limits  # llm/limits.ModelLimits: windows and reply caps, or None
        self._runner = plan_mod.Runner(self._http, clock=clock, limits=limits, pace_path=pace_path)
        self._runner.sleep = sleep  # a busy model's one wait (plan.BUSY_RETRY_S)
        self._claude = None  # claudecli.Session, made on the first claude step
        self._claude_effort = ""  # config.claude_effort, passed to every Claude call
        # A child agent of a run nobody watches: its pinned provider alone (plan.ONE_PROVIDER_ENV).
        self._one_provider = os.environ.get(plan_mod.ONE_PROVIDER_ENV) == "1"

    def warm(self) -> None:
        """Make the HTTP client now, off the caller's path, so the first message does not wait
        for it. Safe from any thread; does nothing when it is made already."""
        if isinstance(self._http, _LazyHttp):
            try:
                self._http.client()
            except Exception:  # noqa: BLE001 - the first request makes it again and says why
                pass

    def skipped_for(self, model: Optional[str]) -> float:
        """Seconds `model` is still skipped after failing (plan.Breaker), 0 when it is not."""
        return self._runner.breaker.seconds_left(model) if model else 0.0

    def _claude_session(self):
        if self._claude is None:
            self._claude = claudecli.Session()  # one Claude conversation per MinniCode session
        return self._claude

    @contextlib.contextmanager
    def side_conversation(self):
        """Calls made inside run in a Claude conversation of their own (delegate_task's
        helper), and the session's own one is put back after. Sharing it restarted Claude's
        conversation on every helper call, and the next session turn then resent the whole
        history to the plan. Other providers keep no conversation."""
        saved = self._claude
        self._claude = None
        try:
            yield
        finally:
            self._claude = saved

    def set_claude_effort(self, level: str) -> None:
        self._claude_effort = (level or "").strip().lower()

    def _claude_payload(self, payload: dict) -> dict:
        return {**payload, "claude_effort": self._claude_effort} if self._claude_effort else payload

    def set_local(self, local) -> None:
        """A local model set up or changed in /settings, effective next request."""
        self._local = local

    def set_limits(self, limits) -> None:
        self.limits = limits
        self._runner.limits = limits

    def catalog_limits(self) -> dict:
        """{model id: (context window, reply cap)} from OpenRouter's public catalog. No key is
        sent; it is the same catalog /models reads."""
        return providers.catalog_limits(self._http, providers.PROVIDERS["openrouter"])

    @staticmethod
    def _claude_cli(payload: dict) -> bool:
        """True when this step is the person's own `claude` sign-in; False when a plugged-in key
        source runs Claude on its own key (extensions.KeySource.claude_key)."""
        return payload.get("provider") == "claude" and not extensions.keys().claude_key()

    def _plan(self, payload: dict) -> list:
        if payload.get("provider") == "pro":
            from minni_code.llm import pro

            if child_agent.is_child():
                raise plan_mod.Failed(pro.ONE_SESSION, retryable=False, cause="pro_one_session")
            try:
                return plan_mod.pro_plan(payload.get("model"), pro.token())
            except pro.SignedOut as e:
                raise plan_mod.Failed(str(e), retryable=False, cause="signed_out") from e
        if payload.get("provider") == "claude":
            return extensions.keys().claude_plan(payload.get("model"))
        if payload.get("provider") == "anthropic":
            if not self._anthropic_api_key:
                raise plan_mod.Failed(no_key_text("anthropic"), retryable=False)
            return plan_mod.anthropic_plan(payload.get("model"), self._anthropic_api_key)
        plan = plan_mod.coding_plan(
            payload.get("provider"),
            payload.get("model"),
            self._openrouter_api_key,
            self._nvidia_api_key,
            self._local,
            only=self._one_provider,
        )
        if payload.get("alone"):
            plan = [
                c
                for c in plan
                if c.model == payload.get("model") and c.spec.name == payload.get("provider")
            ]
        if not plan:
            # No key for any model this session may use. Not retryable: as "provider error
            # (HTTP 503)" it was retried 30 times as a busy provider.
            raise plan_mod.Failed(no_key_text(payload.get("provider")), retryable=False)
        return plan

    def _call(self, payload: dict) -> dict:
        """What the runner sends beside the model: Claude on the person's key gets their effort."""
        call = {
            k: payload[k]
            for k in (
                "messages",
                "tools",
                "tool_choice",
                "max_tokens",
                "temperature",
                "thinking",
                "turn_id",
            )
            if k in payload
        }
        if payload.get("provider") == "anthropic":
            call["effort"] = self._claude_effort
        return call

    @staticmethod
    def _token_refused(payload: dict, e: Exception) -> bool:
        """MinniCode Pro's route refused the held access token (401): drop it, and the call is made
        once more with a new one. A second refusal is final."""
        if payload.get("provider") != "pro" or getattr(e, "cause", None) != "signed_out":
            return False
        from minni_code.llm import pro

        if not pro._token:  # no token was held: the sign-in itself is missing or ended
            return False
        pro.forget_token()
        return True

    @staticmethod
    def _pro_spent(payload: dict) -> None:
        if payload.get("provider") == "pro":
            from minni_code.llm import pro

            pro.spent()  # the status line reads the allowance again

    def _turn_once(self, payload: dict) -> dict:
        if self._claude_cli(payload):
            return claudecli.turn(self._claude_payload(payload), self._claude_session())
        for again in (True, False):
            try:
                result = self._runner.turn(self._plan(payload), **self._call(payload))
            except (plan_mod.Blocked, plan_mod.Failed) as e:
                if again and self._token_refused(payload, e):
                    continue
                raise _error(e) from e
            self._pro_spent(payload)
            return result

    def _stream_once(self, payload: dict):
        if self._claude_cli(payload):
            yield from claudecli.stream(self._claude_payload(payload), self._claude_session())
            return
        for again in (True, False):
            try:
                # A refused token is answered before the first event, so asking again never
                # repeats text already shown.
                yield from self._runner.stream(self._plan(payload), **self._call(payload))
            except (plan_mod.Blocked, plan_mod.Failed) as e:
                if again and self._token_refused(payload, e):
                    continue
                raise _error(e) from e
            self._pro_spent(payload)
            return

    def list_models(self, provider: Optional[str] = None) -> dict:
        """Each provider's public catalog, straight from the provider (no key sent)."""
        import httpx

        names = [provider] if provider else list(providers.PROVIDERS)
        if not provider and self._local is not None:
            names.append("local")
        out = {}
        if provider == "claude" or (provider is None and self._claude_listed()):
            out["claude"] = claudecli.list_models()
            names = [n for n in names if n != "claude"]
        for name in names:
            if name == "anthropic":
                rows = [row[0] for row in self._anthropic_models()]
                out[name] = {"default_model": anthropic_api.DEFAULT_MODEL, "models": rows}
                continue
            if name == "pro":
                from minni_code.llm import pro

                out[name] = {"default_model": pro.DEFAULT_MODEL, "models": list(pro.MODEL_IDS)}
                continue
            if name == "local":
                out[name] = self._local_models()
                continue
            spec = providers.PROVIDERS.get(name)
            if spec is None:
                out[name] = {"error": f"unknown provider {name}"}
                continue
            chain = plan_mod.NVIDIA_CHAIN if name == "nvidia" else plan_mod.OPENROUTER_CHAIN
            try:
                # Every OpenRouter model that can call tools, paid ones included, for everyone
                # (a paid model asks for a confirmation); the 404 fallback still moves only to
                # a free model.
                out[name] = {
                    "default_model": (plan_mod.nvidia_default() if name == "nvidia" else chain[0]),
                    "models": providers.list_models(self._http, spec, free_only=False),
                }
            except (httpx.HTTPError, providers.ProviderHTTPError, ValueError) as e:
                out[name] = {"error": str(e)}
        return {"providers": out}

    @staticmethod
    def _claude_listed() -> bool:
        from minni_code.core import config

        return bool(
            (config.CLAUDE_PLAN and claudecli.find_claude()) or extensions.keys().claude_key()
        )

    def _anthropic_models(self) -> list:
        """The models the person's Anthropic key has, asked with that key; the ones MinniCode
        knows when the key is not read yet or the list cannot be."""
        import httpx

        if not self._anthropic_api_key:
            return anthropic_api.built_in()
        try:
            rows = anthropic_api.every_model(
                self._http,
                providers.ANTHROPIC,
                self._anthropic_api_key,
                providers._CLIENT_DEFAULT,
            )
        except (httpx.HTTPError, providers.ProviderHTTPError, ValueError, AttributeError):
            rows = []
        return rows or anthropic_api.built_in()

    def every_model(self) -> list:
        """(provider, id, note, price, window) for every NVIDIA and OpenRouter model
        (providers.every_model), Anthropic's when the person has a key there, and the local model
        when one is set up (model_search: /model and /settings > Model). A provider that cannot
        be read is left out, and model_search stands its built-in models in. No key is sent, but
        Anthropic's to Anthropic, which lists its models only with one."""
        import httpx

        out = []
        for name in ("nvidia", "openrouter"):
            try:
                rows = providers.every_model(self._http, providers.PROVIDERS[name])
            except (httpx.HTTPError, providers.ProviderHTTPError, ValueError):
                continue
            out.extend((name, *row) for row in rows)
        if self._anthropic_api_key or self.anthropic_saved:
            out.extend(("anthropic", *row) for row in self._anthropic_models())
        if self._claude_listed():
            out.extend(("claude", m, "", None, None) for m in claudecli.MODELS)
        if self._local is not None and self._local.model:
            out.append(("local", self._local.model, "", None, None))
        from minni_code.llm import pro

        out.extend(("pro", m, "", None, None) for m in pro.MODEL_IDS)
        return out

    def _local_models(self) -> dict:
        import httpx

        if self._local is None:
            return {"error": "no local model set up: /settings, Local model"}
        try:
            models = providers.list_models(self._http, providers.local_spec(self._local.port))
        except (httpx.HTTPError, providers.ProviderHTTPError, ValueError) as e:
            return {"error": str(e)}
        return {"default_model": self._local.model, "models": models}
