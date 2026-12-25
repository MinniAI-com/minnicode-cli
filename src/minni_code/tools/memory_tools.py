"""
recall_memory / save_memory: the two tools that let the model use its own
saved memories (src/minni_code/memory/memorydir.py). Neither takes a path argument --
`name` is validated as a slug before it ever becomes a filesystem path, so
the usual jail (tools/fs.py::_resolve) doesn't apply here; assert_allowed_root
is still checked directly, the same defense in depth every other tool gets.
"""

from typing import Optional

from minni_code.memory import memorydir
from minni_code.tools.fs import ToolError, assert_allowed_root


def _own_topic(name: str):
    """MinniCode's own OnDemandMemory file by name (editing, git, ...), or None. The index in
    AlwaysOnMemory lists them as "editing.md: ...", so a model asks for them by that name;
    without this, recall_memory("editing.md") fails as an invalid memory name and spends
    one of the user's model requests."""
    from minni_code.memory import control, loader

    if control.pre_interface():
        return None
    files = {d.file for d in loader.ON_DEMAND}
    return loader.on_demand_text(f"{name}.md") if f"{name}.md" in files else None


def recall_memory(root: str, name: str) -> str:
    """A saved memory by name; failing that, a project OnDemandMemory module by name.
    No schema change: same tool, second source."""
    assert_allowed_root(root)
    name = str(name or "").strip()
    if name.lower().endswith(".md"):
        name = name[:-3]
    own = _own_topic(name)
    if own is not None:
        return own
    try:
        text = memorydir.read_memory(root, name)
    except ToolError as missing:
        from minni_code.memory import control, routes

        if control.pre_interface():  # the control case has no project modules to fall back to
            raise

        text = routes.recall_module(root, str(name or "").strip())
        if text:
            return text
        names = routes.module_names(root)
        if names:
            raise ToolError(f"{missing}; project modules: {', '.join(names)}") from None
        raise
    from minni_code.memory import usage

    slug = memorydir.validate_slug(name)
    project = memorydir.on_demand_dir(root, "project") / f"{slug}.md"
    usage.recalled(root, slug, "project" if project.is_file() else "user")
    try:
        meta, _ = memorydir.parse_memory_file(text)
    except ToolError:
        return text
    # Code weighs an old or outside-tainted memory, so a model that skims frontmatter need not.
    return memorydir.whose_words(meta) + text + memorydir.recall_note(meta)


def save_memory(
    root: str,
    name: str,
    description: str,
    type: str = "note",
    content: str = "",
    triggers: list = None,
    scope: str = "project",
) -> str:
    """The model's tool: its arguments bind here, so none can carry an origin. Run with no
    origin it records none (a file that reads "source unknown"); agent._invoke_tool runs
    save_memory_from with the session's instead."""
    return save_memory_from(
        None, memorydir.DEFAULT_LEVEL, root, name, description, type, content, triggers, scope
    )


def save_memory_from(
    origin: Optional[memorydir.Origin],
    level: str,
    root: str,
    name: str,
    description: str,
    type: str = "note",
    content: str = "",
    triggers: list = None,
    scope: str = "project",
) -> str:
    """save_memory with MinniCode's record of where it came from (agent._invoke_tool). Not an
    executor: the model's arguments bind to save_memory, which takes no origin."""
    assert_allowed_root(root)
    return memorydir.write_memory(
        root, name, description, type, content, triggers, scope=scope, origin=origin, level=level
    )


def save_refusal(
    root: str, name="", scope: str = "project", description="", content="", asked="", **_rest
) -> Optional[str]:
    """Why the model's save_memory with these arguments will be refused as not its to make
    (memorydir.model_save_refusal: a memory the person saved, a name saved only in the other
    tier, or a changed name that is taken), or as one the next start would put away at once
    (memorydir.files_gone_refusal), or None. For the turn loop, which answers such a call before
    any approval is asked, and for the preview; write_memory makes the same checks when it
    runs. `asked`: the person's own words this turn (save_check.request_in)."""
    from datetime import datetime, timezone

    from minni_code.memory import memory_sources

    level = memory_sources.level()
    try:
        refusal = memorydir.model_save_refusal(root, name, scope, level, asked)
    except ToolError:  # a bad name or scope: write_memory says which
        return None
    if refusal or asked:
        return refusal
    meta = memorydir.origin_fields(
        memorydir.Origin(by="model"), level, {}, datetime.now(timezone.utc)
    )
    return memorydir.files_gone_refusal(
        root, scope, meta, f"{str(description or '').strip()}\n{content or ''}"
    )


def preview_save_memory(
    root: str,
    name: str,
    description: str = "",
    type: str = "note",
    content: str = "",
    triggers: list = None,
    scope: str = "project",
) -> str:
    """What the approval prompt shows: every field save_memory writes, the content in full
    (write_memory caps it at 4,000 chars), so nothing is approved unseen."""
    try:
        slug = memorydir.save_slug(name)
    except ToolError as e:
        return str(e)
    if scope not in memorydir.SCOPES:
        return f"'{scope}' is not a memory scope; use project or user."
    body = str(content or "")
    if len(body) > memorydir.MAX_MEMORY_CONTENT_CHARS:
        cap = memorydir.MAX_MEMORY_CONTENT_CHARS
        body = body[:cap] + "\n(over the cap: save_memory refuses it)"
    refusal = save_refusal(root, name, scope, description, content)
    if refusal:
        return f"save_memory refuses this. {refusal}"
    if isinstance(triggers, (list, tuple)):
        trigger_line = ", ".join(str(t) for t in triggers)
    else:
        trigger_line = "" if triggers is None else str(triggers)
    fields = f"description: {description}\n"
    if trigger_line:
        fields += f"triggers: {trigger_line}\n"
    every = " (applies in every project)" if scope == "user" else ""
    path = memorydir.on_demand_dir(root, scope) / f"{slug}.md"
    if path.is_file():
        old_description = ""
        try:
            old_meta, _old_content = memorydir.parse_memory_file(
                path.read_text(encoding="utf-8", errors="replace")
            )
            old_description = old_meta.get("description", "")
        except (OSError, ToolError):
            pass
        return (
            f"update memory {slug} ({scope} scope){every}\n"
            f"{fields}"
            f"(was: {old_description})\n"
            f"{body}"
        )
    return f"new memory {slug} ({scope} scope){every}\n{fields}{body}"
