"""memory/parts.py: a message brings the parts of the project's on-demand files that it needs.
Before, a word from a file's list brought the whole file, and a fact under no such word brought
nothing."""

import re
from pathlib import Path

from minni_code.memory import compile as mc
from minni_code.memory import host_notes, loader, parts, routes
from minni_code.memory.compile import LIST_END, LIST_START
from tests.cases import each_case

FIXTURES = Path(__file__).parents[1] / "fixtures" / "project_memory"
ROWS = "\n".join(f"- step {n}: a line about the queue of this shop" for n in range(1, 40))
RELEASES = f"""# Releases

How we ship.

## Cutting a tag

{ROWS}

## Roll back

- Run `make undo` within ten minutes, then tell Priya.

## Freeze

{ROWS}
"""


def _notes(root, readme="| `releases.md` | release tag |\n", **files):
    folder = root / ".minnicode" / "OnDemandMemory"
    folder.mkdir(parents=True, exist_ok=True)
    listed = f"{LIST_START}\n# OnDemandMemory\n- releases\n{LIST_END}\n"
    (root / "MINNI.md").write_text(f"# Shop\n\nA shop.\n\n{listed}", encoding="utf-8")
    (folder / "README.md").write_text(readme, encoding="utf-8")
    for name, text in files.items():
        (folder / f"{name}.md").write_text(text, encoding="utf-8", newline="")
    return str(root)


def _brought(root, message, seen=None):
    return loader.for_project_message(root, "MINNI.md", message, set() if seen is None else seen)


def test_only_the_part_that_answers_rides_along(tmp_path):
    root = _notes(tmp_path, releases=RELEASES)
    text, labels = _brought(root, "how do I roll back a bad release?")
    lines = RELEASES.split("\n")
    at = lines.index("## Roll back") + 3
    assert labels[0] == f"project/releases.md:{at}-{at}"
    assert "make undo" in text and "Releases > Roll back" in text
    assert "step 1:" not in text and len(text) < 1_000


def test_windows_line_ends_change_nothing(tmp_path):
    texts = [RELEASES, RELEASES.replace("\n", "\r\n")]
    roots = [_notes(tmp_path / str(n), releases=text) for n, text in enumerate(texts)]
    one, other = (_brought(root, "how do I roll back a bad release?") for root in roots)
    assert one == other and one[1]
    assert "\r" not in routes.recall_module(roots[1], "releases")


def test_each_part_comes_once_and_again_when_history_lost_it(tmp_path):
    root, seen = _notes(tmp_path, releases=RELEASES), set()
    text, labels = _brought(root, "roll back a release", seen)
    assert labels and _brought(root, "roll back a release", seen) == ("", [])
    loader.sync_delivered(seen, [{"role": "user", "content": f"roll back{text}"}])
    assert _brought(root, "roll back a release", seen) == ("", [])
    loader.sync_delivered(seen, [{"role": "user", "content": "a summary"}])
    assert _brought(root, "roll back a release", seen)[1] == labels


def test_what_each_kind_of_message_brings(tmp_path):
    short = "Two people sign off a refund.\n"
    root = _notes(
        tmp_path,
        "| `releases.md` | release tag |\n| `money.md` | payout |\n",
        releases=RELEASES,
        money=short,
    )
    rows = {
        "who signs off a refund?": ["project/money.md"],  # a small file whole, by its own words
        "the payout is wrong": ["project/money.md"],  # its author's word, which is not in it
        "rename this variable": [],
        "": [],
    }
    assert {message: _brought(root, message)[1] for message in rows} == rows


def test_a_part_never_grows_with_the_file(tmp_path):
    long_line = "word " * 20_000
    root = _notes(tmp_path, releases=f"# Releases\n\nThe release tag.\n\n{long_line}\n{ROWS * 30}")
    text, labels = _brought(root, "cut a release tag word step queue")
    assert 0 < len(labels) <= parts.MOST and len(text) < parts.TOPIC_CHARS


def test_every_line_is_in_one_part_and_the_numbers_are_the_files():
    code = "```sh\n# not a heading\nmake ship\n```\n"
    for text in (RELEASES, f"{RELEASES}\n{code}", "one line", ""):
        lines = text.split("\n")
        found = parts.cut(text)
        held = [n for _, first, last, _ in found for n in range(first, last + 1)]
        assert held == sorted(set(held))
        missing = [line for n, line in enumerate(lines, 1) if n not in held and line.strip()]
        assert all(line.startswith("#") and line != "# not a heading" for line in missing), missing
        for _, first, last, body in found:
            assert body == "\n".join(lines[first - 1 : last]).strip("\n") or len(found) == 1


def test_a_message_that_asks_two_things_gets_a_part_for_each(tmp_path):
    """Their words together found a part with a little of both, and the model said that the notes do
    not have the second answer."""
    notes = f"""# Shop

## Format

- Format the shop code: `make fmt`.

{ROWS}

## Tests

- The browser tests live in `e2e/`.

{ROWS}

## Shop code and tests

- Where the shop code and the tests fail, ask Priya.

{ROWS}
"""
    root = _notes(tmp_path, releases=notes)
    text, _ = _brought(root, "How do I format the shop code, and where do the browser tests live?")
    assert "make fmt" in text and "e2e/" in text


def test_a_small_topic_stays_whole_with_its_sub_sections():
    languages = "\n\n".join(f"### {x}\n- code in `{x.lower()}/`" for x in ("Go", "Java", "C"))
    found = parts.cut(f"# Notes\n\n{ROWS}\n\n## Languages\n\n{languages}\n\n## Next\n\n{ROWS}\n")
    assert [body for title, _, _, body in found if title == "Notes > Languages"] == [languages]
    assert not [title for title, *_ in found if "Java" in title]


def test_the_notes_say_once_what_a_part_is_and_the_name_in_it_opens_the_file(tmp_path):
    from minni_code.core.config import Config

    root = _notes(tmp_path, releases=RELEASES)
    prompt = loader.load_system_prompt(Config(provider="nvidia", model="m", root=root))
    assert prompt.count(host_notes.PARTS_LINE) == 1
    name = _brought(root, "roll back a release")[1][0].split("/")[1].split(".md")[0]
    assert "Cutting a tag" in routes.recall_module(root, name)
    (tmp_path / "MINNI.md").write_text("# Shop\n\nNothing was split.\n", encoding="utf-8")
    assert host_notes.PARTS_LINE not in loader.load_system_prompt(
        Config(provider="nvidia", model="m", root=root)
    )


# Asked of real public notes and written before the search was built: file, question, answer.
QUESTIONS = """
public-cli | how do I add a new command to the cli? | RegisterCLICommand
public-cli | which file should I read as an example before I write a command? | deployment_create.go
public-cli | how do I make a positional argument optional? | cli-arg:"?"
public-cli | which struct tag hides a flag from the help? | cli-hidden
public-cli | what types can a field of the command struct have? | map[string]string
public-cli | I want to add a show subcommand to the storage bucket group, where does the file go? | MUST promote
public-cli | how do I run the e2e scenarios on my machine? | local_integration
public-cli | what comment goes on top of a file that you changed? | AI-modified by
public-gg | how do I turn on the gpu? it seems to render on the cpu only | gogpu/gg/gpu
public-gg | which linter do we run and with what timeout? | golangci-lint run --timeout=5m
public-gg | where is there an example of text rendering? | examples/lcd_text
public-gg | which package has the scene graph? | gg/scene
public-gg | may you star the repo for me? | never auto-star
public-graphframes | how do I run one single test by its name? | -- -z
public-graphframes | which spark versions do I have to test before I open a pull request? | 4.1.0
public-graphframes | how do I fix the formatting of the scala code? | scalafmtAll
public-graphframes | may I remove a test that fails? | without approval
public-graphframes | where do the python tests live? | /python/tests/
public-graphframes | where does code go that only works with spark 4? | scala-spark-4
public-graphframes | how is pregel configured in code? | withVertexColumn
"""  # noqa: E501


def test_questions_to_real_notes(tmp_path):
    """A whole file for each trigger word answered 13 of the 20."""
    missed, longest, always = [], 0, {}
    for row in QUESTIONS.strip().splitlines():
        name, question, answer = row.split(" | ")
        root = tmp_path / name
        if name not in always:
            root.mkdir()
            text = (FIXTURES / f"{name}.md").read_text(encoding="utf-8")
            (root / "MINNI.md").write_text(text, encoding="utf-8")
            mc.write_plan(str(root), mc.plan_split(str(root), mc.layouts("MINNI.md")[0]))
            always[name] = (root / "MINNI.md").read_text(encoding="utf-8").lower()
        brought, _ = _brought(str(root), question)
        longest = max(longest, len(brought))
        if answer.lower() not in always[name] and answer.lower() not in brought.lower():
            missed.append(question)
    assert len(missed) <= 1, missed
    assert longest < parts.TOPIC_CHARS + 500


WORK = Path(__file__).parents[1] / "fixtures" / "work_notes"


def test_a_message_that_asks_for_work_brings_every_step(tmp_path):
    each_case(
        _case_a_message_that_asks_for_work_brings_every_step,
        "project,lie",
        [(p, lie) for p in ("shop", "clinic") for lie in ("split by MinniCode", "a file each")],
        tmp_path=tmp_path,
    )


def _case_a_message_that_asks_for_work_brings_every_step(tmp_path, project, lie):
    """Half a procedure is worse than none: "make the release and tell me when it is live" brought
    steps 6 to 10, without the tests and the backup. Numbers, boxes, bullets, "Step 1" as heading
    and as text, a table, commands with comments, sub-headings and plain paragraphs."""
    text = (WORK / f"{project}.md").read_text(encoding="utf-8")
    if lie == "a file each":
        files = {}
        for section in text.split("\n## ")[1:]:
            name = re.sub("[^a-z]+", "-", section.split("\n")[0].lower()).strip("-")
            files[name] = f"# {section}\n"
        rows = "".join(f"| `{name}.md` | {name.replace('-', ' ')} |\n" for name in files)
        root = _notes(tmp_path, rows, **files)
    else:
        root = str(tmp_path)
        (tmp_path / "MINNI.md").write_text(text, encoding="utf-8")
        mc.write_plan(root, mc.plan_split(root, mc.layouts("MINNI.md")[0]))
    flat = lambda said: " ".join(said.lower().split())  # noqa: E731
    always, missing = flat((tmp_path / "MINNI.md").read_text(encoding="utf-8")), {}
    for row in (WORK / f"{project}.txt").read_text(encoding="utf-8").splitlines()[1:]:
        message, _, steps = row.split(" | ")
        brought = always + flat(_brought(root, message)[0])
        missing[message] = [step for step in steps.split(" && ") if flat(step) not in brought]
    assert len(missing) >= 10 and not any(missing.values()), missing


STEPS = [f"{n}. Do thing {n} of the move, {'and look twice ' * 9}first." for n in range(1, 41)]
LONG = {
    "a list": "## Move the shop\n\n" + "\n".join(STEPS),
    "headings": "## Move the shop\n\n"
    + "\n\n".join(f"### Step {n}: move part {n}\n\n{STEPS[n - 1]}" for n in range(1, 41)),
    "a named section": "## Move the shop\n\n"
    + "\n\n".join(f"### {name}\n\n{STEPS[0]}\n{STEPS[1]}\n{ROWS}" for name in ("Pack", "Go")),
}


def test_steps_with_no_room_say_which_lines_are_missing(tmp_path):
    case = _case_steps_with_no_room_say_which_lines_are_missing
    each_case(case, "written", list(LONG), tmp_path=tmp_path)


def _case_steps_with_no_room_say_which_lines_are_missing(tmp_path, written):
    text = f"# Shop\n\nA shop.\n\n{LONG[written]}\n\n## Else\n\nNothing.\n"
    root = _notes(tmp_path, "| `moving.md` | move |\n", moving=text)
    brought, _ = _brought(root, "please move the shop now")
    lines = text.split("\n")
    first, last = lines.index("## Move the shop") + 2, lines.index("## Else")
    told = re.search(r"ONLY PART of lines (\d+)-(\d+)\.", brought)
    assert told and int(told[1]) <= first and last <= int(told[2]), brought[:300]
    if written == "a list":
        assert (first, last) == (int(told[1]), int(told[2]))
    assert 'recall_memory("moving")' in brought
    assert len(brought) < parts.MOST * (parts.TOPIC_CHARS + 300)


def test_a_list_in_a_long_section_comes_whole(tmp_path):
    prose = "\n\n".join(f"Paragraph {n} says much about lamps. {'More. ' * 40}" for n in range(20))
    boxes = "\n".join(f"- [ ] box {n}: pack the crate {'with care ' * 12}" for n in range(1, 16))
    notes = f"# Shop\n\n## Lamps\n\n{prose}\n\nPacking:\n\n{boxes}\n\n{prose}\n\n## Else\n\nNo.\n"
    root = _notes(tmp_path, "| `lamps.md` | lamp |\n", lamps=notes)
    text, _ = _brought(root, "pack box 7 and the crate")
    assert all(f"box {n}:" in text for n in range(1, 16)) and "ONLY PART" in text
    assert "Paragraph" not in text.split("END MINNICODE MEMORY")[0]


def test_a_step_that_the_message_names_too_does_not_come_alone(tmp_path):
    names = ("Announce", "Install", "Reboot", "Check")
    update = "\n\n".join(f"### {name}\n\n- Do the {name.lower()} part." for name in names)
    notes = f"# Shop\n\n## Else\n\n{ROWS}\n\n## Server update\n\n{update}\n"
    root = _notes(tmp_path, "| `server.md` | server |\n", server=notes)
    for message in ("update the server and reboot it", "do the server update"):
        text, _ = _brought(root, message)
        assert all(f"Do the {name.lower()} part." in text for name in names), message
        assert "step 1:" not in text and "ONLY PART" not in text


MACHINE = {
    "Prepare": ("announce", "snapshot"),
    "Install": ("packages", "config"),
    "Restart": ("drain", "reboot", "undrain"),
    "Afterwards": ("smoke", "cleanup"),
}


def _machine(title, why):
    parts_of_it = (
        f"### {name}\n\n"
        + "\n\n".join(f"Run `sh do.sh {step}` on the machine. {why}" for step in steps)
        for name, steps in MACHINE.items()
    )
    return f"## {title}\n\n" + "\n\n".join(parts_of_it) + "\n"


def test_work_brings_the_steps_under_plain_sub_headings(tmp_path):
    """Haiku installed the packages without the snapshot that stands one heading above. With all
    nine steps in front of it, it did all nine."""
    each_case(
        _case_work_brings_the_steps_under_plain_sub_headings,
        "title,words,times",
        [
            ("Server", "server", 1),
            ("Server update", "server, update", 1),
            ("Server update", "server, update", 4),
            ("Machine room", "server, machine", 1),
        ],
        tmp_path=tmp_path,
    )


def _case_work_brings_the_steps_under_plain_sub_headings(tmp_path, title, words, times):
    why = "Read what it prints to the end, then write it down with the time. " * times
    lamps = "## Lamps\n\n" + "\n".join(f"- lamp {n} hangs in the hall" for n in range(30))
    listed = f"| `server.md` | {words} |\n| `other.md` | lamp |\n"
    root = _notes(tmp_path, listed, server=_machine(title, why), other=lamps)
    for message in (
        "the server needs new packages, take care of it",
        "upgrade the machine please, it needs new packages",
        "can you upgrade the machine? it needs new packages",
        "please update the server",
        "install the new packages on the machine",
    ):
        text, _ = _brought(root, message)
        assert text.count("sh do.sh") == 9 and "ONLY PART" not in text, message
    text, _ = _brought(root, "which command is for new packages on the machine?")
    assert "do.sh packages" in text and "do.sh snapshot" not in text
    assert "ONLY PART of lines 2-" in text and 'recall_memory("server")' in text


def test_the_shortest_orders_are_work_and_a_question_is_not(tmp_path):
    why = "Read what it prints to the end, then write it down with the time. " * 3
    steps = {"Before": "tests", "Copy": "backup", "Online": "deploy", "Words": "tell"}
    notes = "\n\n".join(f"### {k}\n\nRun `sh do.sh {v}`. {why}" for k, v in steps.items())
    listed = "| `release.md` | release, ship, deploy |\n| `other.md` | lamp |\n"
    text = f"# Going live\n\n{notes}\n"
    root = _notes(tmp_path, listed, release=text, other=f"# Lamps\n\n{ROWS}\n")
    messages = {
        "ship it": 4,
        "Ship it!": 4,
        "deploy now": 4,
        "make the release and tell me when it is live": 4,
        "What is missing for the release? Do it.": 4,
        "thanks": 0,
        "hi": 0,
        "ok, yes": 0,
    }
    brought = {message: _brought(root, message)[0].count("sh do.sh") for message in messages}
    assert brought == messages
    text, _ = _brought(root, "how does the deploy of a release run?")
    assert "sh do.sh deploy" in text and "ONLY PART" in text and text.count("sh do.sh") < 4
    for message in ("Do it.", "ship it. ok?"):
        assert parts._work(message), message
    for message in ("does v1.2 run?", "is docs/a.md the right file?", "why does e.g. a test fail?"):
        assert not parts._work(message), message


def test_what_opens_the_rest_gives_all_of_a_long_job(tmp_path):
    """It stopped at 4,000 characters, and Haiku counted 18 of 20 steps."""
    root = _notes(tmp_path, "| `moving.md` | move |\n", moving=LONG["a list"])
    assert all(step in routes.recall_module(root, "moving") for step in STEPS)
