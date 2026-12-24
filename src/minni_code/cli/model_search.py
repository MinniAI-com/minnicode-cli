"""Finding a model by a word: `/model DeepSeek` shows every available DeepSeek model, the slash
menu completes as it is typed, and a paid model asks for a confirmation before it is used.

Every NVIDIA and OpenRouter model is listed for everyone (`DirectClient.every_model`; NVIDIA's
plainly non-chat models left out), plus Anthropic's with an Anthropic key and the local
model when one is set up. Each is a `Row`: provider, id, a note ("no tool calls", "not chat"),
its price per 1M tokens from OpenRouter's catalog (None when free) and its context window (the
catalog's, else the daily limits cache, `llm/limits.py`). Free and cheap models come first. The
list is read once a session (`catalog`), never per keystroke: the slash menu completes
`/model <words>` from it while it is there and starts the read in the background the first time
`/model ` is typed (`cached`). With a provider's catalog unreachable, its built-in models
(`plan.NVIDIA_CHAIN`, `plan.OPENROUTER_CHAIN`) stand in and the list says it is partial; it is
read again after `RETRY_S`.

`/model <words>` is a search (`resolve`): an exact id is taken (the session's own provider
first), one match is taken, several open the picker, and a full id that is not in the list (it
has a `/` or `:`) is still taken as typed on the session's provider. Switching (`apply`) asks
once before a paid model or an unlisted OpenRouter id that is not ':free' (`priced`,
`confirm_paid`; never switched to unasked: not by auto mode, --yes, a saved rule or a
proposal), warns about a model that cannot call tools, and a model of another
provider switches to that provider after the same check as /provider. The fallback chains stay
the free built-in ones (`llm/plan.py`, `agent._is_free_model`). A -p run started with a paid
--model is the person's own pick: it runs, with one line naming the price (`paid_line`).
"""

import re
import threading
import time
from typing import NamedTuple, Optional

from minni_code import extensions
from minni_code.llm import anthropic_api

PROVIDER_NAMES = {
    "nvidia": "NVIDIA",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic",
    "claude": "Claude",
    "local": "Local model",
    "pro": "MinniCode Pro",
}
_ORDER = {"nvidia": 0, "openrouter": 1, "claude": 2, "local": 3, "pro": 4, "anthropic": 5}
RETRY_S = 60.0  # a partial list (a catalog that could not be read) is read again after this
UNKNOWN_PRICE = (-1.0, -1.0)
NOT_LISTED = "not listed"
PAID_TITLE = "This model is paid"


class Row(NamedTuple):
    provider: str
    id: str
    note: str = ""
    price: Optional[tuple] = None  # (in, out) dollars per 1M tokens; None when free
    window: Optional[int] = None  # context window in tokens, when known


_lock = threading.Lock()
_cache: dict = {}  # id(client) -> (rows, partial, read at)
_reading: set = set()


def _built_in() -> dict:
    from minni_code.llm import plan

    return {"nvidia": plan.NVIDIA_CHAIN, "openrouter": plan.OPENROUTER_CHAIN}


def _read(client) -> tuple:
    """(rows, partial). A provider whose catalog gave nothing is filled from its built-in
    chain, and the list is then partial."""
    every = getattr(client, "every_model", None)
    if every is None:
        return [], False
    try:
        raw = list(every() or [])
    except Exception:  # an offline catalog never breaks /model or typing
        raw = []
    rows = {}
    for item in raw:
        try:
            row = Row(*item)
        except TypeError:
            continue
        if row.id:
            rows[(row.provider, row.id)] = row
    partial = False
    for provider, chain in _built_in().items():
        if not any(p == provider for p, _ in rows):
            partial = True
            for model in chain:
                rows[(provider, model)] = Row(provider, model, "built-in")
    limits = getattr(client, "limits", None)
    out = []
    for row in rows.values():
        if row.window is None and limits is not None:
            try:
                row = row._replace(window=limits.window(row.provider, row.id))
            except Exception:  # a limits cache problem only drops the tag
                pass
        out.append(row)
    return sorted(out, key=_order), partial


def _order(row: Row) -> tuple:
    """Free first, then by price (in plus out), then provider, then id."""
    paid = row.price is not None
    if not paid:
        cost = 0.0
    elif row.price == UNKNOWN_PRICE:
        cost = float("inf")
    else:
        cost = float(row.price[0]) + float(row.price[1])
    return (paid, cost, _ORDER.get(row.provider, 9), row.id)


def _fresh(entry) -> bool:
    rows, partial, at = entry
    return not partial or time.monotonic() - at < RETRY_S


def catalog(client) -> list:
    """Every model for this session, read once (a partial list again after RETRY_S)."""
    key = id(client)
    with _lock:
        entry = _cache.get(key)
        if entry and _fresh(entry):
            return entry[0]
    rows, partial = _read(client)
    with _lock:
        if rows:
            _cache[key] = (rows, partial, time.monotonic())
    return rows


def partial(client) -> bool:
    """Whether the list read for this client is missing a provider's catalog."""
    with _lock:
        entry = _cache.get(id(client))
    return bool(entry and entry[1])


def cached(client) -> list:
    """The list if it has been read; else [] and a read starts in the background, once."""
    key = id(client)
    with _lock:
        entry = _cache.get(key)
        if entry and _fresh(entry):
            return entry[0]
        if key in _reading:
            return entry[0] if entry else []
        _reading.add(key)

    def read():
        try:
            catalog(client)
        finally:
            with _lock:
                _reading.discard(key)

    threading.Thread(target=read, name="model-catalog", daemon=True).start()
    return entry[0] if entry else []


def forget() -> None:
    with _lock:
        _cache.clear()


def _fold(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "./:" else " " for ch in str(text or "").lower())


def _rows(rows) -> list:
    return [r if isinstance(r, Row) else Row(*r) for r in rows]


def matches(query: str, rows) -> list:
    """Rows whose id (or provider name) holds every word of `query`, case and separators
    ignored ("deepseek v4" finds deepseek/deepseek-v4.1-flash; "nvidia qwen" finds NVIDIA's
    Qwen models). Ids whose name, after the maker's slash, starts with the first word come
    first; then free before paid and cheap before dear (`_order`)."""
    words = [w for w in _fold(query).split() if w]
    rows = _rows(rows)
    if not words:
        return sorted(rows, key=_order)

    def text(row) -> str:
        return _fold(f"{row.id} {row.provider} {PROVIDER_NAMES.get(row.provider, '')}")

    found = [r for r in rows if all(w in text(r) for w in words)]

    def rank(row) -> tuple:
        name = _fold(row.id.rsplit("/", 1)[-1])
        return (
            not name.startswith(words[0]),
            not _fold(row.id).startswith(words[0]),
            *_order(row),
        )

    return sorted(found, key=rank)


def _usd(value: float) -> str:
    if value >= 10:
        return f"{value:.0f}"
    if value >= 1:
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{value:.3g}"


def price_label(row) -> str:
    """The picker's price words: "free", "$0.27 in / $1.1 out per 1M", "paid, price not
    listed"; Claude runs on the user's own plan, the local model on their computer."""
    row = row if isinstance(row, Row) else Row(*row)
    if row.provider == "claude":
        source = extensions.keys()
        return source.claude_price if source.claude_key() else "your Claude plan"
    if row.provider == "local":
        return "on this computer"
    if row.provider == "pro":
        return "your MinniCode Pro plan"
    if row.price is None:
        return "free"
    if row.price == UNKNOWN_PRICE:
        return "paid, price not listed"
    return f"${_usd(row.price[0])} in / ${_usd(row.price[1])} out per 1M"


def needs_prices(calls, provider: str) -> bool:
    """Whether a call was to a model that may be paid, so the catalog is worth reading."""
    return any(_call_route(c, provider)[0] == "openrouter" and not _free_id(c) for c in calls)


def _call_route(call: dict, provider: str) -> tuple:
    return str(call.get("provider") or provider or ""), str(call.get("model") or "")


def _free_id(call: dict) -> bool:
    return str(call.get("model") or "").endswith(":free")


def session_cost(calls, rows, provider: str) -> Optional[int]:
    """What the calls (client.call_record each) cost, in millionths of a US dollar, at
    OpenRouter's listed prices, and at Anthropic's for the person's own Anthropic key.
    NVIDIA, a :free model and the local model cost nothing. None when a price is not known: a
    Claude plan has no per-call price, and a paid model may not be in the list yet. Cache
    discounts are not counted, so a paid session's figure is at most what it says."""
    prices = {(r.provider, r.id): r.price for r in rows}
    total = 0.0
    for call in calls:
        where, model = _call_route(call, provider)
        if where in ("nvidia", "local") or _free_id(call):
            continue
        if where == "anthropic":
            cost = anthropic_api.cost(call)
            if cost is None:
                return None
            total += cost
            continue
        if where != "openrouter" or (where, model) not in prices:
            return None
        price = prices[(where, model)]
        if price is None:
            continue
        if price == UNKNOWN_PRICE:
            return None
        total += int(call.get("input_tokens") or 0) * price[0]
        total += int(call.get("output_tokens") or 0) * price[1]
    return round(total)  # dollars per 1M tokens times tokens is millionths of a dollar


def window_label(window: Optional[int]) -> str:
    if not window:
        return ""
    if window >= 1_000_000:
        return f"{window / 1_000_000:.3g}M context"
    return f"{round(window / 1000)}k context"


def describe(row, needs_key: bool = False) -> str:
    row = row if isinstance(row, Row) else Row(*row)
    parts = [PROVIDER_NAMES.get(row.provider, row.provider), price_label(row)]
    if needs_key:  # beside the provider, so a narrow window never cuts it off
        parts.insert(1, NEEDS_KEY)
    parts += [p for p in (window_label(row.window), row.note) if p and p != "built-in"]
    return ", ".join(parts)


def resolve(query: str, rows, provider: str) -> tuple:
    """(picked (provider, id) or None, the matching rows): what `/model <query>` does."""
    query = str(query or "").strip()
    rows = _rows(rows)
    # "sonnet" is Anthropic's newest Sonnet, not a choice between all of them.
    alias = anthropic_api.ALIASES.get(query.lower().removeprefix("claude").strip(" -"))
    if alias and provider == "anthropic" and find_row(rows, provider, alias):
        query = alias
        rows = [r for r in rows if r.provider == provider]
    # An OpenRouter alias's "~" is part of its id; a name without it still means that model
    # (otherwise "deepseek/deepseek-flash-latest" matches two models).
    exact = [r for r in rows if r.id == query] or [
        r for r in rows if r.id.lstrip("~") == query.lstrip("~")
    ]
    if exact:
        # The free copy first, then this session's provider: "/model nvidia/nemotron-3-ultra-..."
        # from an OpenRouter session must not take OpenRouter's paid copy of that id and ask to
        # pay when NVIDIA serves it free.
        row = sorted(exact, key=lambda r: (r.price is not None, r.provider != provider))[0]
        return (row.provider, row.id), exact
    found = matches(query, rows)
    if len(found) == 1:
        return (found[0].provider, found[0].id), found
    if not found and (not rows or "/" in query or ":" in query):
        return (provider, query), []  # any id the provider serves
    return None, found


def find_row(rows, provider: str, model: str) -> Optional[Row]:
    return next((r for r in rows if (r.provider, r.id) == (provider, model)), None)


def _named(query: str, rows) -> Optional[Row]:
    """The first row whose name is exactly what was typed, without its maker: the list for
    `/model deepseek-v4-pro` would otherwise open on the session's V4.1 Flash, so Enter would
    keep it."""
    name = "-".join(str(query or "").lower().split())
    return next((r for r in rows if r.id.lower().rpartition("/")[2] == name), None)


def pick(state, query: str) -> Optional[tuple]:
    """`/model <query>`: (provider, id) to switch to, or None when nothing was picked (the
    picker closed with Esc, or no match). Prints why when nothing matches."""
    from minni_code.cli import ui
    from minni_code.cli.ui import clean

    cfg = state.cfg
    rows = catalog(state.client)
    wanted, rest = split_provider(query, rows)
    if wanted:
        # "/model openrouter <id>" or "<name> on openrouter": that provider's copy, never the
        # free copy on the other one.
        theirs = [r for r in _rows(rows) if r.provider == wanted]
        chosen, found = resolve(rest, theirs, wanted)
        if chosen or found:
            query, rows = rest, theirs
    if not wanted or not (chosen or found):
        rows = usable_first(cfg, rows)
        chosen, found = resolve(query, rows, cfg.provider)
        found = usable_first(cfg, found)
    if chosen:
        return chosen
    if not found:
        ui.print_error(
            state.console,
            f"No model matches '{query}'. /settings > Model lists them all; "
            "/model <full id> takes any id.",
        )
        return None
    return choose_row(
        state,
        f"Models matching '{clean(query)}'",
        f"{len(found)} found. Free and cheap first; type to narrow it.",
        found,
        start=_named(query, found),
    )


def intro(state, count: int) -> str:
    """The picker's line under its title, saying when the list is partial."""
    text = f"{count} models, free and cheap first. Type to filter."
    if partial(state.client):
        text += " Offline: a catalog could not be read, so only built-in models stand in for it."
    return text


NEEDS_KEY = "needs a key"
NEEDS_KEY_HOW = " A row that needs a key: /models adds one."


def not_set_up(cfg) -> set:
    """The providers a picked row could not run on now, so a model of a provider with no key is
    marked in the list, not only after it is picked. A key source
    plugged in is asked when a key is first needed, so NVIDIA and OpenRouter count as set up."""
    from minni_code.core import config as config_module

    ready = set(config_module.available_of(cfg))
    if extensions.keys().enabled():
        ready |= {"nvidia", "openrouter"}
    return {p for p in ("nvidia", "openrouter", "anthropic", "local") if p not in ready}


def usable_first(cfg, rows) -> list:
    """With MinniCode Pro in use, rows of a provider with no key go after the ones that can run:
    otherwise `/model kimi-k3.1` puts NVIDIA's copy first, so Enter says "No NVIDIA key yet" to
    somebody who has that model on Pro. Otherwise the order is unchanged."""
    from minni_code.core import config as config_module

    rows = _rows(rows)
    if "pro" not in config_module.available_of(cfg):
        return rows
    missing = not_set_up(cfg)
    return sorted(rows, key=lambda r: r.provider in missing)


def choose_row(
    state,
    title: str,
    intro_text: str,
    rows,
    extra: Optional[list] = None,
    choose=None,
    start: Optional[Row] = None,
):
    """The picker over `rows`; (provider, id), "" for an `extra` row's value, or None. `choose`
    is the caller's driver (/settings' own, or a proposal's scripted one); else the terminal's. The
    list opens on `start`, else on the session's model."""
    from minni_code.cli import settings

    rows = _rows(rows)
    if choose is None:
        choose, _ = settings.pick_drivers(state.console)
    width = max((len(r.id) for r in rows), default=0) + 3
    options = list(extra or [])
    cfg = state.cfg
    missing = not_set_up(cfg)
    options += [
        (
            f"{r.provider} {r.id}",
            f"{r.id:<{width}}{describe(r, r.provider in missing)}",
        )
        for r in rows
    ]
    if any(r.provider in missing for r in rows):
        intro_text += NEEDS_KEY_HOW
    current = f"{cfg.provider} {cfg.model}" if cfg.model else ""
    if start is not None:
        current = f"{start.provider} {start.id}"
    picked = settings._pick_value(choose, title, intro_text, options, current)
    if picked is None:
        return None
    if picked == "":
        return ""
    provider, _, model = str(picked).partition(" ")
    return provider, model


def find(state, provider: str, model: Optional[str]) -> Optional[Row]:
    """The listed row for a model, if the session's list has it (no new read)."""
    with _lock:
        entry = _cache.get(id(state.client))
    for row in entry[0] if entry else []:
        if row.provider == provider and row.id == model:
            return row
    return None


def priced(state, provider: str, model: Optional[str]) -> Optional[Row]:
    """The row confirm_paid judges: the listed one, else for an OpenRouter id the list lacks
    (offline, or a variant such as ':nitro') a row with an unknown price, since only a ':free'
    id is known to be free (so `openai/gpt-5:nitro` never switches unasked). NVIDIA
    serves every model free (providers.every_model), so an unlisted NVIDIA id stays free."""
    row = find(state, provider, model)
    if row is None and provider == "openrouter" and model and not model.endswith(":free"):
        return Row(provider, model, NOT_LISTED, UNKNOWN_PRICE)
    if row is None and provider == "anthropic":  # every model there is paid
        return Row(provider, model or "", "", anthropic_api.price(model) or UNKNOWN_PRICE)
    return row


def paid_words(row: Row) -> str:
    if row.provider == "anthropic":
        if row.price == UNKNOWN_PRICE:
            return f"{row.id} is paid, price not known here: Anthropic bills your account."
        return (
            f"{row.id} is paid: about ${_usd(row.price[0])} in / ${_usd(row.price[1])} out per 1M "
            "tokens, billed to your Anthropic account."
        )
    if row.note == NOT_LISTED:
        return f"{row.id} is not in OpenRouter's list, so its price is unknown: it may be paid."
    if row.price == UNKNOWN_PRICE:
        return f"{row.id} is paid, price not listed (OpenRouter pricing)."
    return (
        f"{row.id} is paid: about ${_usd(row.price[0])} in / ${_usd(row.price[1])} out per 1M "
        "tokens (OpenRouter pricing)."
    )


def confirm_paid(state, row: Optional[Row], choose=None) -> bool:
    """True when the model may be switched to: free, no row, or the person said yes. A paid
    model asks once a session; a yes is remembered for that model only. Enter declines (No is
    the first choice). The question is the person's own menu, so no approval mode, auto mode,
    --yes or saved rule answers it; a proposal's scripted driver declines it
    (fix_tools._Scripted)."""
    from minni_code.core import config as config_module

    if row is None or row.price is None or row.provider not in config_module.KEY_PROVIDERS:
        return True
    # Kept on the session's config, so /model and the switch_model tool share one yes.
    holder = getattr(state, "cfg", None) or state
    agreed = getattr(holder, "paid_models_ok", None)
    if agreed is None:
        agreed = set()
        holder.paid_models_ok = agreed
    if row.id in agreed:
        return True
    from minni_code.cli import settings

    if choose is None:
        choose, _ = settings.pick_drivers(state.console)
    answer = settings._pick_value(
        choose,
        PAID_TITLE,
        paid_words(row) + " Switch?",
        [("no", "No, keep the current model"), ("yes", "Yes, switch to it")],
        "no",
    )
    if answer != "yes":
        return False
    agreed.add(row.id)
    return True


def apply(state, provider: str, model: Optional[str], choose=None) -> bool:
    """Switch the session to `model` on `provider`. A paid model asks first (confirm_paid);
    another provider needs what /provider needs (a key, Claude Code signed in, a local model).
    False, with the reason printed, when it does not switch."""
    from minni_code.cli import ui
    from minni_code.cli.ui import clean
    from minni_code.core import config as config_module

    cfg = state.cfg
    if provider not in PROVIDER_NAMES:
        ui.print_error(state.console, f"Unknown provider {provider}.")
        return False
    row = priced(state, provider, model)
    if not confirm_paid(state, row, choose):
        state.console.print(f"[dim]Kept {clean(cfg.model or 'the provider default')}.[/dim]")
        return False
    before = (cfg.provider, cfg.model)
    if provider != cfg.provider:
        if provider == "claude":
            from minni_code.cli import commands

            if not commands._claude_ready(state.console, cfg):
                return False
        elif provider == "pro":
            from minni_code.llm import pro

            if not pro.signed_in():
                ui.print_error(state.console, pro.SIGN_IN)
                return False
        elif provider == "local":
            if not (cfg.local_port and cfg.local_model):
                ui.print_error(
                    state.console, "No local model is set up yet: /models, This computer."
                )
                return False
        else:
            if not config_module.ready_key(cfg, state.client, provider):
                ui.print_error(
                    state.console, f"No {PROVIDER_NAMES[provider]} key yet: /models adds one."
                )
                return False
        cfg.provider = provider
    cfg.model = model or None
    if (cfg.provider, cfg.model) != before:
        # Kept until the new model answers once: a refusal on its first reply goes back to
        # this one (agent.switch_back).
        cfg.switched_from = getattr(cfg, "switched_from", None) or before
    if row is not None and "no tool calls" in row.note:
        state.console.print(
            f"[yellow]{clean(row.id)} cannot call tools: it can answer, but cannot read or "
            "change files or run commands in this session.[/yellow]"
        )
    return True


def every_listed(found) -> str:
    """Every row of `found`, grouped by provider (OpenRouter split free and paid), one line each,
    with no cap (with a cap of ten, free first, all ten rows could be NVIDIA's and OpenRouter's
    hundreds would never show)."""
    groups: dict = {}
    for r in _rows(found):
        label = PROVIDER_NAMES.get(r.provider, r.provider)
        if r.provider == "openrouter":
            label += ", paid" if r.price is not None else ", free"
        groups.setdefault(label, []).append(r)
    out = []
    for label, group in groups.items():
        out.append(f"{label} ({len(group)}):")
        for r in group:
            # A cost on every line.
            tags = [price_label(r)]
            tags += [t for t in (window_label(r.window), r.note) if t and t != "built-in"]
            out.append(f"- {r.id}" + (f": {', '.join(tags)}" if tags else ""))
    return "\n".join(out)


# Above this many matches the model gets a summary and the person sees the list on screen
# (every model is about 6,900 tokens in the conversation, each time it is asked for).
MODEL_TEXT_MAX = 20


# Words in a question about models that never name one ("what free models are available from
# nvidia api?" can reach list_models as "free NVIDIA models available list" and match nothing).
_ASKING = frozenset(
    "what which are is there any all available list show me give models model ones options "
    "can i do does have has offer offers provide provides api apis endpoint endpoints the a an "
    "from on of for in at by with to you your my".split()
)


_SAID_PROVIDERS = {"nvidia": "nvidia", "nvda": "nvidia", "openrouter": "openrouter"}
_SUBSCRIPTION = frozenset({"sub", "subscription", "plan"})
_CLAUDE_FAMILY = frozenset({"haiku", "sonnet", "opus", "fable"})
_ASKS_TO_SWITCH = re.compile(r"\b(?:switch|change|use|move|go)\b", re.IGNORECASE)


def _claude_said(query: str, said: str, rows) -> str:
    """The provider that runs Claude for this person: "anthropic" on their own Anthropic key, else
    "claude", or "". When the model's words or the person's say "claude" and name no other provider,
    and Claude is set up: then the Claude provider's model is meant ("switch to claude sonnet"
    is the Claude row, not OpenRouter's anthropic/claude-sonnet ids beside it). OpenRouter's
    copies count only when the person names OpenRouter. A Claude model's name counts as "claude"
    too ("switch to sonnet 5.5" is not OpenRouter's paid anthropic/claude-sonnet-5.5)."""
    words = set(_fold(f"{query} {said}").split())
    if not words & ({"claude", "anthropic"} | _CLAUDE_FAMILY) or words & set(_SAID_PROVIDERS):
        return ""
    listed = {r.provider for r in _rows(rows)}
    return next((p for p in ("anthropic", "claude") if p in listed), "")


def _claude_offered() -> bool:
    from minni_code.core import config as config_module

    return config_module.claude_offered()


def provider_said(said: str) -> str:
    """The one provider the person's own message names ("switch to minimax llm from nvidia"),
    or "" when it names none or both."""
    words = set(_fold(said).split())
    named = {_SAID_PROVIDERS[w] for w in words if w in _SAID_PROVIDERS}
    if (
        "claude" in words and words & _SUBSCRIPTION and _claude_offered()
    ):  # "my own claude subscription"
        named.add("claude")
    return named.pop() if len(named) == 1 else ""


def provider_wanted(said: str, now: str) -> str:
    """provider_said, and when the message names both hosted providers while the session is on
    one of them, the other: a correction or a move ("you switched to it on nvidia, i said
    openrouter")."""
    one = provider_said(said)
    if one:
        return one
    named = {_SAID_PROVIDERS[w] for w in set(_fold(said).split()) if w in _SAID_PROVIDERS}
    if len(named) == 2 and now in named:
        return (named - {now}).pop()
    return ""


def _same_id(a: str, b: str) -> bool:
    return a.lstrip("~") == b.lstrip("~")


def copy_on(rows, provider: str, model: str) -> Optional[Row]:
    """The row for `model` on `provider`, when that provider lists the same id."""
    for r in _rows(rows):
        if r.provider == provider and _same_id(r.id, model or ""):
            return r
    return None


def also_on(rows, provider: str, model: Optional[str]) -> str:
    """One sentence naming the other providers that list this same id, with free or paid, or "".
    A model on two providers goes to the free copy, so this says that the other exists."""
    others = [r for r in _rows(rows) if r.provider != provider and model and _same_id(r.id, model)]
    if not others:
        return ""
    parts = [
        f"{PROVIDER_NAMES.get(r.provider, r.provider)} "
        f"({'your plan' if r.provider == 'pro' else 'paid' if r.price is not None else 'free'})"
        for r in others
    ]
    return f"{' and '.join(parts)} also has this model."


def split_provider(query: str, rows) -> tuple:
    """(provider, the rest) when `query` names one provider beside a model: "openrouter
    moonshotai/kimi-k3.1-pro", "kimi-k3.1 on openrouter", or the id written
    "openrouter/moonshotai/kimi-k3.1-pro". ("", query) when it names none, or when the whole
    query is itself a listed id ("nvidia/nemotron-3-ultra-550b-a55b")."""
    query = " ".join(str(query or "").split())
    rows = _rows(rows)
    if any(_same_id(r.id, query) for r in rows):
        return "", query
    head, _, rest = query.partition("/")
    if head.lower() in PROVIDER_NAMES and rest and copy_on(rows, head.lower(), rest):
        return head.lower(), rest
    words = query.split()
    said = dict(_SAID_PROVIDERS)
    if any(r.provider == "anthropic" for r in rows):
        said["anthropic"] = "anthropic"
    named = [w for w in words if said.get(_fold(w).strip())]
    if len({said[_fold(w).strip()] for w in named}) != 1:
        return "", query
    rest_words = [
        w for w in words if w not in named and _fold(w).strip() not in ("on", "via", "from")
    ]
    if not rest_words:
        return "", query
    return said[_fold(named[0]).strip()], " ".join(rest_words)


def list_query(args: dict, said: str = "") -> str:
    """list_models' arguments as one query browse() reads: its words, then the provider and
    free filters, so a question about free models gets only the free ones. A provider the
    person's own message names counts when the model left it out ("switch to minimax llm from
    nvidia" lists no OpenRouter models)."""
    parts = [" ".join(str(args.get("words") or "").split())]
    provider = str(args.get("provider") or "").strip().lower()
    if provider not in PROVIDER_NAMES:
        provider = provider_said(said)
    if provider in PROVIDER_NAMES:
        parts.append(provider)
    if args.get("free") is True:
        parts.append("free")
    elif args.get("free") is False:
        parts.append("paid")
    return " ".join(p for p in parts if p)


def browse(query: str, rows) -> list:
    """list_models' search, as a person asks: "free" keeps the free models and "paid" the paid
    ones, question words are dropped, and so is any word no model holds while the rest still
    match ("available"), and one provider's name keeps that provider's models; then matches()
    as /model searches. /model keeps its strict search."""
    rows = _rows(rows)
    words = [w for w in _fold(query).split() if w]
    if "free" in words:
        rows = [r for r in rows if r.price is None and r.provider != "pro"]
    if "paid" in words:
        rows = [r for r in rows if r.price is not None]
    providers = {_fold(k).strip() for k in PROVIDER_NAMES} & set(words)
    if len(providers) == 1:  # "from nvidia api": that provider's models, not every maker's
        only = providers.pop()
        rows = [r for r in rows if _fold(r.provider).strip() == only]
        words = [w for w in words if w != only]
    named = [w for w in words if w not in ("free", "paid") and w not in _ASKING]
    kept: list = []
    for word in named:
        if matches(" ".join(kept + [word]), rows):
            kept.append(word)
    if named and not kept:
        return []  # only words no model holds: no match, never the whole list
    return matches(" ".join(kept), rows)


def one_match_note(query: str, rows, said: str) -> str:
    """When the person asked to switch and exactly one model matches: say so, so the model
    switches instead of asking which one. Their request naming it is the confirmation switch_model
    waits for."""
    found = _rows(browse(query, rows))
    if len(found) != 1 or not _ASKS_TO_SWITCH.search(said or ""):
        return ""
    return (
        f"\nExactly one model matches and the person asked to switch: call switch_model with "
        f"{found[0].id} now, without asking which one."
    )


def for_model(query: str, rows) -> str:
    """What list_models gives the model: the whole list_result when it is short, else a summary
    with the counts. switch_model searches the same cached catalog, so the model never needs
    the long list to switch."""
    found = browse(query, rows)
    if len(found) <= MODEL_TEXT_MAX:
        return list_result(query, rows)
    counts = {}
    for r in _rows(found):
        label = PROVIDER_NAMES.get(r.provider, r.provider)
        if r.provider == "openrouter":
            label += " paid" if r.price is not None else " free"
        counts[label] = counts.get(label, 0) + 1
    split = ", ".join(f"{label} {n}" for label, n in counts.items())
    from minni_code.cli.ui import clean

    what = f"match '{clean(query)}'" if query else "are in the live catalog"
    return (
        f"{len(found)} models {what} ({split}), each with its cost, shown to the person on "
        "their screen; not repeated here. Nothing switched. Do not list them again: ask the "
        "person which one they want, or call list_models with narrower words to compare a few. "
        "Once they name or confirm one, switch_model with their words or its id switches; it "
        "searches the same list."
    )


def list_result(query: str, rows) -> str:
    """list_models (and switch_model with list true, from older sessions): every matching model
    from the live catalog, nothing switched, so the model answers from the catalog rather than
    from its own memory of which models exist and which key they need."""
    from minni_code.cli.ui import clean

    # OpenRouter's ':batch' ids are cheapest; they go last.
    found = sorted(_rows(browse(query, rows)), key=lambda r: r.id.endswith(":batch"))
    partial = "" if rows else " The catalog could not be read, so this list is partial."
    if not found:
        return (
            f"No model in the catalog matches '{clean(query)}'.{partial} Try fewer or other "
            "words."
        )
    what = f"match '{clean(query)}'" if query else "are"
    return (
        f"{len(found)} models {what} in the live catalog, all listed. Nothing switched."
        f"{partial} Show the person what they asked for; once they name or confirm one, "
        "switch_model with its full id switches, and the provider's key or route is checked "
        "then:\n"
        f"{every_listed(found)}"
    )


# Words in a switch request that never name a model.
_FILLER = frozenset(
    "a an and the to my me our your i please now use using switch change go back on with "
    "via sub subscription plan model for of from into over instead".split()
)


def _plain_words(query: str, rows, provider: str) -> Optional[tuple]:
    """switch_model's words as a person says them ("switch to opus using my claude sub" can
    reach the tool as the whole phrase and match nothing). Words no model holds are dropped ("using
    my ... sub"), and a provider's bare name ("go back to Claude") is that provider's default model,
    as /provider picks it. None when neither helps; /model keeps its strict search."""
    from minni_code.core import config as config_module

    rows = _rows(rows)
    words = [w for w in _fold(query).split() if w]
    kept: list = []
    for word in words:  # a word stays only while some model still holds every kept word
        if word not in _FILLER and matches(" ".join(kept + [word]), rows):
            kept.append(word)
    chosen, found = None, []
    if kept and len(kept) < len(words):
        chosen, found = resolve(" ".join(kept), rows, provider)
        if chosen:
            return chosen, found
    names = {_fold(k).strip(): k for k in PROVIDER_NAMES} | {
        _fold(v).strip(): k for k, v in PROVIDER_NAMES.items()
    }
    named = names.get(" ".join(kept or words))
    default = config_module.DEFAULT_MODELS.get(named or "")
    if named and default and any(r.provider == named for r in rows):
        return (named, default), [r for r in rows if r.provider == named]
    return (None, found) if found else None  # several left: the list, for the person


def _their_words(said: str, rows, provider: str) -> Optional[tuple]:
    """(picked (provider, id), the matching rows) for the one listed model the person's own
    message names, or None. For when the model's id does not reach it ("switch to kimi k3.1
    model from nvidia" can reach switch_model as moonshotai/kimi-k2-instruct, an id from the
    model's memory, and "change to haiku using my own claude subscription" as
    claude-3-5-haiku-20241022). Only a message asking to switch counts, a provider it names keeps
    that provider's models, and a model word must match: a provider's name alone picks nothing."""
    if not said or not _ASKS_TO_SWITCH.search(said):
        return None
    named = provider_said(said) or _claude_said("", said, rows)
    pool = [r for r in _rows(rows) if not named or r.provider == named]
    providers = {_fold(k).strip() for k in PROVIDER_NAMES} | {
        _fold(v).strip() for v in PROVIDER_NAMES.values()
    }
    kept: list = []
    for word in _fold(said).split():  # a word stays only while some model holds every kept word
        if word not in _FILLER and matches(" ".join(kept + [word]), pool):
            kept.append(word)
    if not [w for w in kept if w not in providers]:
        return None
    chosen, found = resolve(" ".join(kept), pool, named or provider)
    return (chosen, found) if chosen else None


def _unlisted(rows, provider: str, model: str) -> Optional[str]:
    """switch_model's refusal of an id the provider's live catalog does not list, or None.
    Asked for Kimi on NVIDIA, a model may send moonshotai/kimi-k2-instruct from memory; NVIDIA
    lists only moonshotai/kimi-k3.1-pro, so without this the switch "works" and every reply
    falls back to Nemotron.
    Anthropic's list is judged the same way. An offline (built-in) list, Claude and a local
    model are not judged; /model still takes any id the person types."""
    from minni_code.cli.ui import clean
    from minni_code.core import config as config_module

    if provider not in config_module.KEY_PROVIDERS:
        return None
    listed = [r for r in _rows(rows) if r.provider == provider]
    if not any(r.note != "built-in" for r in listed):
        return None

    def base(model_id: str) -> str:  # OpenRouter's variants (":nitro", ":floor") are unlisted
        model_id = model_id.lstrip("~")
        return model_id.split(":", 1)[0] if provider == "openrouter" else model_id

    if model == config_module.DEFAULT_MODELS.get(provider) or any(
        base(r.id) == base(model) for r in listed
    ):
        return None
    words = [w for w in _fold(model.rsplit("/", 1)[-1].replace("-", " ")).split() if w]
    kept: list = []
    for word in words:  # the words of its name a listed model still holds ("kimi")
        if matches(" ".join(kept + [word]), listed):
            kept.append(word)
    near = matches(" ".join(kept), listed) if kept else []
    name = PROVIDER_NAMES.get(provider, provider)
    text = (
        f"Not switched: {clean(model)} is not in {name}'s list of models now, so it would not "
        "answer. "
    )
    if not near:
        return text + "Call list_models to see what exists, then ask the person which one."
    return text + (
        "Listed models with that name. If one is what the person asked for, call switch_model "
        "with its full id; else ask them:\n"
        f"{every_listed(near)}"
    )


def _not_answering(cfg, client, model: str) -> str:
    """Why asking for `model` again will not bring it back, or "" (e.g. "Already on
    z-ai/glm-5.3-flash" while GLM, hung at NVIDIA, is skipped and another model answers every
    reply)."""
    from minni_code.cli.ui import clean

    skipped = getattr(client, "skipped_for", None)
    try:
        left = float(skipped(model)) if callable(skipped) else 0.0
    except Exception:  # what the plan remembers only adds a note
        left = 0.0
    seen = getattr(client, "answered", None) or {}
    other = seen.get("model") if seen.get("asked") == (cfg.provider, model) else None
    other = other if other and other != model else None
    if left > 0:
        minutes = max(1, round(left / 60))
        instead = f"{clean(other)} answers" if other else "the next model answers"
        return (
            f"it failed on its last try and is skipped for about {minutes} more minute"
            f"{'s' if minutes != 1 else ''}; {instead} until then. Switching again will not help: "
            "tell the person, and offer another model (list_models) or waiting."
        )
    if other:
        return (
            f"it did not answer its last call and {clean(other)} answered instead. The next "
            "reply asks it again; if it fails again, tell the person and offer another model."
        )
    return ""


def switch_tool(console, cfg, client, args: dict, can_ask: bool = True, said: str = "") -> str:
    """The switch_model tool, so the model can switch models when the person asks in the chat:
    `/model <words>` for the model. One match
    switches; several come back as a list for the model to pick from or ask about; a paid model
    asks the person first (confirm_paid: their own menu, no approval mode answers it), and with
    nobody to ask (`can_ask` False: a -p run) it is refused. The result says what happened."""
    from types import SimpleNamespace

    from minni_code.cli.ui import clean

    query = " ".join(str((args or {}).get("model") or "").split())
    provider = str((args or {}).get("provider") or "").strip().lower()
    provider = provider if provider in PROVIDER_NAMES else ""
    if not provider and query:
        # "openrouter/moonshotai/kimi-k3.1-pro" or "kimi k3.1 on openrouter" as the model wrote it
        # (not refused as "not in NVIDIA's list").
        provider, query = split_provider(query, catalog(client))
    if (args or {}).get("list") is True:
        # No words lists the start of the whole catalog (a model may send list true alone).
        return list_result(query, catalog(client))
    if not query:
        return (
            "Tool error: switch_model needs the model the person named or confirmed; a "
            'provider\'s name alone ("claude") is its default model. This session is on '
            f"{clean(cfg.model or 'the default model')} ({cfg.provider}): if that is what they "
            "asked for, nothing needs switching. To see what exists, call list_models (words "
            "optional) and ask the person which one."
        )
    if query.lower() == "default":
        cfg.model = None
        return f"Switched to the default model of {cfg.provider}. The next reply uses it."
    state = SimpleNamespace(cfg=cfg, client=client, console=console)
    rows = catalog(client)
    chosen, found = resolve(query, rows, provider or cfg.provider)
    named = provider or provider_wanted(said, cfg.provider) or _claude_said(query, said, rows)
    if not chosen and len(found) > 1 and named:
        # Several match, and the person named a provider ("switch to minimax from nvidia": five
        # match, one on NVIDIA): that provider's one match is the pick.
        theirs = [r for r in _rows(found) if r.provider == named]
        ids = {r.id for r in theirs}
        # A variant of a listed model (OpenRouter's ":batch") is not a second model.
        theirs = [r for r in theirs if ":" not in r.id or r.id.split(":", 1)[0] not in ids]
        if len(theirs) == 1:
            chosen, found = (named, theirs[0].id), theirs
    if not chosen and rows:
        chosen, found = _plain_words(query, rows, provider or cfg.provider) or (chosen, found)
    if chosen and named and chosen[0] != named and copy_on(rows, named, chosen[1]):
        # The same id is on the provider that was asked for: that copy, not the free one or
        # this session's ("lets switch to kimi on openrouter" goes to OpenRouter's copy, not
        # NVIDIA's).
        chosen = (named, copy_on(rows, named, chosen[1]).id)
    if rows and (
        not chosen or _unlisted(rows, *chosen) is not None or (named and chosen[0] != named)
    ):
        # The model's words missed what the person asked for (an id from its memory, or
        # another provider's copy): their own message decides when it names one model.
        chosen, found = _their_words(said, rows, cfg.provider) or (chosen, found)
    if not chosen:
        if not found:
            # The words may name a key source's route, as the status line does, not a model.
            has_claude = any(r.provider == "claude" for r in _rows(rows))
            route = extensions.keys().not_a_model(f"{query} {said}", has_claude)
            if route:
                return route
            return (
                f"No model matches '{clean(query)}'. Not switched. Ask the person for another "
                "name, or call switch_model with a full model id."
            )
        return (
            f"{len(found)} models match '{clean(query)}'. Not switched yet. Call switch_model "
            "again with one full id from this list, or ask the person which one:\n"
            f"{every_listed(found)}"
        )
    new_provider, model = chosen
    unlisted = _unlisted(rows, new_provider, model)
    if unlisted is not None:
        return unlisted
    row = priced(state, new_provider, model)
    if not can_ask and row is not None and row.price is not None:
        return (
            f"Not switched: {paid_words(row)} A paid model needs the person's yes, and this run "
            "cannot ask. They can start it with --model, or run minnicode and ask there."
        )
    before = (cfg.provider, cfg.model)
    if not apply(state, new_provider, model):
        return (
            f"Not switched to {clean(model)}: the person kept the current model, or "
            f"{PROVIDER_NAMES.get(new_provider, new_provider)} is not set up (the reason is on "
            "their screen). Carry on with the current model or ask them."
        )
    # No "model set to" line here: it would print between the tool's name and its result; the
    # result below is drawn under the call and the status line shows it.
    quiet = _not_answering(cfg, client, model)
    other = also_on(rows, cfg.provider, model)
    if other:  # so a wrong copy is corrected in one call, not three
        other = f" {other} If the person asked for that one, call switch_model again with provider."
    if (cfg.provider, cfg.model) == before:
        if quiet:
            return f"Already set to {clean(model)} ({cfg.provider}), but {quiet}{other}"
        return f"Already on {clean(model)} ({cfg.provider}). Nothing changed.{other}"
    if quiet:
        return f"Switched to {clean(model)} ({cfg.provider}), but {quiet}{other}"
    return f"Switched to {clean(model)} ({cfg.provider}). The next reply uses it.{other}"


def paid_line(provider: str, model: Optional[str], http=None) -> str:
    """For a -p run started with a paid --model (the person's own explicit pick, so it runs
    without a question): one line naming the price, or "" for a free or unlisted model. Reads
    OpenRouter's public catalog once, 5 s at most; never raises."""
    if provider == "anthropic" and model:
        full = anthropic_api.full_id(model)
        row = Row(provider, full, "", anthropic_api.price(full) or UNKNOWN_PRICE)
        return f"Running on a paid model. {paid_words(row)}"
    if provider != "openrouter" or not model:
        return ""
    import httpx

    from minni_code.llm import providers

    try:
        client = http or httpx.Client(timeout=5.0)
        rows = providers.every_model(client, providers.PROVIDERS["openrouter"], timeout=5.0)
    except Exception:  # an unreadable catalog says nothing
        return ""
    for item in rows:
        row = Row("openrouter", *item)
        if row.id == model and row.price is not None:
            return f"Running on a paid model. {paid_words(row)}"
    return ""
