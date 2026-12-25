"""Notes as MinniCode wrote them before 0.26.0: the model's carry no `said` line, and later sessions
still see them."""

from minni_code.memory import memorydir, signing


def saved_before_0_26(root, name, scope="project") -> None:
    """Make a note just saved read as one an older MinniCode saved and signed."""
    path = memorydir._memory_path(str(root), name, scope)
    lines = path.read_text(encoding="utf-8").splitlines(True)
    text = "".join(line for line in lines if not line.startswith("said:"))
    path.write_bytes(signing.sign(text).encode("utf-8"))
    memorydir.rebuild_index(str(root), scope)
