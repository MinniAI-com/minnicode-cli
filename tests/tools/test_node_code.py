r"""A check of a page with `node -e` runs: `[\s\S]*?` in its code is JavaScript, not a wildcard for
files (tools/node_code.py). What stands in quotes in the code, and all that is not surely node's
code, is judged as before."""

import os

import pytest

from minni_code.tools import node_code, shell
from tests.cases import each_case

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sh's quotes")

SCRIPT = r"html.match(/<script>([\s\S]*?)<\/script>/)[1]"
PAGE = "const html = require('fs').readFileSync('index.html', 'utf8'); "

CHECKS = [
    f"node -e \"{PAGE}new Function({SCRIPT}); console.log('ok')\"",
    "node -e '" + PAGE.replace("'", '"') + SCRIPT + "'",
    f'cd src && node --input-type=commonjs -p "{PAGE}{SCRIPT}.length" 2>&1 | head -5',
    f"node <<'EOF'\n/** the script of the page */\n{PAGE}\nnew Function({SCRIPT});\nEOF",
    f'node - <<"EOF" > /dev/null\n{PAGE}\nconsole.log(`${{{SCRIPT}.length * 2}} letters`);\nEOF',
    f'npm test && node -e "{PAGE}console.log(html.match(/<title>(.*?)<\\/title>/)[1])"',
    'PORT=1 timeout 5 node -e "const [x, y] = [3, 4]; console.log(Math.sqrt(x**2 + y**2), x*y)"',
    r"""node -e "console.log(/id=\"([a-z]*)\"/.test('id=\"a\"'), 'a;b'.split(/\s*;\s*/))" """,
    'node -e \'if (process.argv) /["\\x27]*/.test("a"); console.log(1)\'',
    # A here-document for another program is passed over.
    f"cat > notes.md <<'EOF'\nit's here\nEOF\nnode -e \"{PAGE}{SCRIPT}\"",
]
A_TEXT_IN_THE_CODE = [
    "node -e \"console.log('*.json', /a*b/)\"",
    "node -e 'read(\"c*.json\"); /a*b/'",
    "node -e 'read(`conf/*.json`)'",
    "node -e 'read(`${x}`, `${ `*.json` }`)'",
    "node -p \"/['\\\"]/.test('*.json')\"",
    "node <<'EOF'\nconst a = 1 / 2, b = '*.json' / 3\nEOF",
]
WHAT_USES_A_WILDCARD = [
    "node -e 'require(\"fs\").globSync(/x*.json/.source)'",
    "node -e 'require(\"child_process\").execSync(/x*.json/.source)'",
    "node -e 'fs.readdirSync(\".\").filter(f => f.match(/^[a-z]*.json/))'",
]
NOT_SURELY_ITS_CODE = [
    "node x.js 'c*.json'",
    "node --require x.js -e 'x*.json'",
    "node -e '/x*.json/' | xargs cat",
    "node -e '/x*.json/' | sh",
    "node -e '/x*.json/'x*.json",
    'node -e "/x*.json/; $CODE"',
    'node -e "/x*.json/; $(cat code.js)"',
    "node - x.js <<'EOF'\n/x*.json/\nEOF",
    "node <<EOF\n/x*.json/\nEOF",
    "echo 1 | node <<'EOF'\n/x*.json/\nEOF",
    "node() { python3 \"$@\"; }; node -c '/x*.json/'",
    "PATH=$PWD:$PATH node -e '/x*.json/'",
    "python3 -c 'x*.json'",
    "./node -e '/x*.json/'",
]
NOT_SURELY_READ = [
    "node -e '} /x*.json/ 2 /1'",
    "node -e 'a! / x*.json / 2'",  # TypeScript: two divisions
    "node -e 'f<b> / x*.json / 2'",
    "node -e 'a <!-- /x*.json/'",
    "node -e 'read(\"/x*.json/)'",
    "node -e '`${ /x*.json/ `'",
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    """No secrets file in it: nothing but the command itself can get it refused."""
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "work"
    (root / "src").mkdir(parents=True)
    (root / "index.html").write_text("<title>a</title><script>let a = 1</script>\n")
    return str(root)


def _runs(command, project):
    assert shell.command_escape_reason(project, command) is None


def _refused(command, project):
    assert shell.command_escape_reason(project, command), command


def _as_it_was(command):
    assert node_code.taken_out(command) == command


def test_a_check_of_a_page_runs(project):
    each_case(_runs, "command", CHECKS, project=project)


def test_a_text_in_the_code_is_judged_as_before(project):
    each_case(_refused, "command", A_TEXT_IN_THE_CODE, project=project)


def test_a_wildcard_beside_the_code_is_judged_as_before(project):
    _refused("node -e '1 * 2' c*.json", project)


def test_code_that_can_use_a_wildcard_is_judged_as_before(project):
    each_case(_as_it_was, "command", WHAT_USES_A_WILDCARD)


def test_what_is_not_surely_nodes_code_stays_as_it_is(project):
    each_case(_as_it_was, "command", NOT_SURELY_ITS_CODE + NOT_SURELY_READ)


def test_a_secrets_files_name_stays_in_the_code():
    for word in (r"/\.env*/", "/secrets.*/", "/credentials*.json/", r"/id_rsa[a-z]*/"):
        command = f"node -e 'x.match({word}); 2 ** 3'"
        assert node_code.taken_out(command) == command.replace("**", "xx"), word


def test_only_the_signs_change_and_nothing_moves():
    command = "node -p '[\"*\"][0] + /[a-z]*/ ' '*.md'"
    assert node_code.taken_out(command) == "node -p 'x\"*\"xx0x + /xa-zxx/ ' '*.md'"


# Where the texts are in code, marked with `_` under each of their characters.
TEXTS = [
    ("if (a) /'/.test(b); c = 'x'", "                        ___"),
    ("x = (a) / 2; y = 'q'; z = b / 2", "                 ___"),
    ("while (a.if(b) / 2) { c = 'x' / 3 }", "                          ___"),
    ("a.return / 2 + '*' / b", "               ___"),
    ("this.#in / 2 + '*' / 3", "               ___"),
    ("a = b++ / 2 + 'x'", "              ___"),
    ("a = 1. / 2 + '*' / 3", "             ___"),
    ("`x${ `y${ '}' }` + { a: '`' }.a }z` / 2 + '*'", "_" * 35 + "       ___"),
    ("/[/'\"]/.test('*') ? /\\// : 1", "             ___"),
    ("typeof /'/ + '*'", "             ___"),
    ("x = a /* ' */ / 2 + '*' // ' / \"", "                    ___"),
    ("a = 'it\\'s' + \"\\\"\"", "    _______   ____"),
    ("a !== b && !/'/.test('c') ? x => /'/ : 1", "                     ___"),
]


def _texts(code, marks):
    found = []
    node_code._read(code, 0, found, False)
    shown = [" "] * len(code)
    for start, end in found:
        shown[start:end] = "_" * (end - start)
    assert "".join(shown).rstrip() == marks


def test_where_a_text_begins_and_ends():
    each_case(_texts, "code, marks", TEXTS)
