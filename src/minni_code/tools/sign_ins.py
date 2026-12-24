"""Commands whose job is to print a saved sign-in. What a command prints goes into
the conversation, so to the model's provider: each one asks every time, in every mode, and no
saved rule covers it (safety.confirm_action), as an app manager does."""

import os
import re
from typing import Optional

from minni_code.tools import shell

# Program -> the words that make it print a sign-in, in this order, anything between them. A
# word is a pattern for one whole word. () is the program in any use: a password manager's CLI.
_PRINTS = {
    "gh": (("auth", "token"), ("auth", "status", r"--show-token|-\w*t\w*")),
    "glab": (("auth", "status", r"--show-token|-\w*t\w*"), ("config", "get", ".*token.*")),
    "git": ((r"credential(-.+)?", "fill|get"),),
    "aws": (
        ("configure", "export-credentials"),
        ("configure", "get", ".*(secret|token|key).*"),
        ("sts", "get-session-token|get-federation-token|assume-role.*"),
        ("sso", "get-role-credentials"),
        ("secretsmanager", "(batch-)?get-secret-value"),
        ("ssm", "get-parameters?(-by-path|-history)?", "--with-decryption"),
        ("ecr|ecr-public", "get-login.*|get-authorization-token"),
        ("codeartifact", "get-authorization-token"),
        ("eks", "get-token"),
        ("rds", "generate-db-auth-token"),
        ("iam", "create-access-key"),
    ),
    "gcloud": (
        ("auth", "print-(access|identity|refresh)-token"),
        ("config", "config-helper"),
        ("secrets", "versions", "access"),
        ("sql", "generate-login-token"),
    ),
    "az": (
        ("account", "get-access-token"),
        ("keyvault", "secret", "show|download"),
        ("acr", "login", "--expose-token"),
        ("acr", "credential", "show"),
        (".*", "keys?", "list"),
        (".*", "list-(publishing-)?(credentials|keys)"),
        ("ad", ".*", "create-for-rbac|reset"),
    ),
    "azd": (("auth", "token"),),
    "kubectl": (
        ("get|describe", r"secrets?(/.*)?"),
        ("config", "view", "--raw"),
        ("create", "token"),
    ),
    "oc": (("whoami", "-t|--show-token"), ("get", r"secrets?(/.*)?")),
    "vault": (
        ("read",),
        ("kv", "get"),
        ("print", "token"),
        ("token", "create|lookup"),
        ("login",),
    ),
    "doppler": (("secrets",), ("configure", "get")),
    "infisical": (("secrets",), ("export",), ("user", "get", "token")),
    "sops": (("-d|--decrypt|decrypt|exec-env|exec-file",),),
    "heroku": (("auth:token",), ("config(:get)?",)),
    "fly": (("auth", "token"), ("tokens?", "create")),
    "flyctl": (("auth", "token"), ("tokens?", "create")),
    "stripe": (("config", "--list"),),
    "supabase": (("projects", "api-keys"),),
    "npm": (("token",),),
    "hf": (("auth", "token"),),
    "databricks": (("auth", "token|env"),),
    "cf": (("oauth-token",),),
    "gpg": ((r"--export-secret-.*",),),
    "gpg2": ((r"--export-secret-.*",),),
    "secret-tool": (("lookup|search",),),
    "keyring": (("get",),),
    # What was copied last, a password from a password manager among it.
    "pbpaste": ((),),
    "wl-paste": ((),),
    "xclip": (("-o|-out",),),
    "xsel": (("-o|--output|-b",),),
    "get-clipboard": ((),),
    # Password managers.
    "op": ((),),
    "bw": ((),),
    "bws": ((),),
    "lpass": ((),),
    "dcli": ((),),
    "gopass": ((),),
    "keepassxc-cli": ((),),
}
# An English word too, and the copy on PATH is a password manager's.
_ANY_USE = {"pass"}
_HARMLESS = {"--version", "--help", "-h", "help"}
_HELPER = re.compile(r"(git|docker)-credential-.+")
# For these the first word after the options is the subcommand, never a later one
# (`gh search code "auth" token`).
_SUBCOMMAND_FIRST = {"git", "gh", "glab", "npm"}

# Where a command starts inside another one. Program -> its options that take a value.
_WRAPPERS = {
    "sudo": "-u -g -h -p -C -T -R -D -r -t -U --user --group",
    "doas": "-u -C",
    "env": "-u -C -S --unset --chdir",
    "xargs": "-I -n -P -L -s -d -E -J -R -a --max-args --max-procs --replace --delimiter",
    "nice": "-n",
    "ionice": "-c -n -p",
    "timeout": "-s -k --signal --kill-after",
    "gtimeout": "-s -k --signal --kill-after",
    "stdbuf": "-i -o -e",
    "time": "-o -f",
    "exec": "-a",
    "watch": "-n --interval",
    "ssh": "-i -p -o -l -J -F -L -R -D -b -c -E -m -S -W",
    "command": "",
    "builtin": "",
    "nohup": "",
    "setsid": "",
    "caffeinate": "-t -w",
}
_KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "}", "coproc"}
_RUNNERS = {"mise", "direnv", "poetry", "pipenv", "uv", "npx", "pnpm", "nix", "devbox", "flox"}
_FINDERS = {"find", "gfind", "fd"}
_EXEC = {"-exec", "-execdir", "-ok", "-okdir", "-x", "-X", "--exec", "--exec-batch"}
_CODE = re.compile(r"(python|node|perl|ruby|php|deno|bun)[\d.]*")
_CODE_FLAG = re.compile(r"-\w*[cerEp]|--eval|--print|eval")
_HEREDOC = re.compile(
    r"<<-?[ \t]*(['\"]?)([\w.-]+)\1([^\n]*)\n(.*?)(?:\n[ \t]*\2(?=\s|\)|$)|\Z)", re.S
)
_ASSIGNMENT = re.compile(r"\$?[A-Za-z_][\w:]*=.*", re.S)
_DEEP = 6


def _closing(text: str, at: int) -> int:
    """The index of the `)` that closes what opened just before `at`, quotes read."""
    depth, quote = 1, ""
    while at < len(text):
        c = text[at]
        if c == "\\" and quote != "'" and os.name != "nt":
            at += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c in "()":
            depth += 1 if c == "(" else -1
            if not depth:
                return at
        at += 1
    return len(text)


def _read(text: str) -> tuple[list, list]:
    """(the commands of a text as their words, the texts it runs in place: "$(...)",
    backquotes, "<(...)"). Operators count outside quotes, a quoted text is one word, and a
    redirect's file is nobody's word."""
    commands, inner = [[]], []
    word, quote, target, i = None, "", False, 0

    def end_word():
        nonlocal word, target
        if word is not None:
            if not target:
                commands[-1].append(word)
            word, target = None, False

    while i < len(text):
        c, pair = text[i], text[i : i + 2]
        if c == "\\" and quote != "'" and os.name != "nt":
            if text[i + 1 : i + 2] != "\n":
                word = (word or "") + text[i + 1 : i + 2]
            i += 1
        elif quote != "'" and (pair == "$(" or (not quote and pair in ("<(", ">("))):
            end = _closing(text, i + 2)
            inner.append(text[i + 2 : end])
            word, i = (word or "") + "_", end
        elif quote != "'" and c == "`" and "`" in text[i + 1 :]:
            end = text.index("`", i + 1)
            inner.append(text[i + 1 : end])
            word, i = (word or "") + "_", end
        elif quote:
            if c == quote:
                quote = ""
            else:
                word += c
        elif c in "\"'":
            quote, word = c, word or ""
        elif c in "<>" or pair == "&>":
            if word is not None and word.isdigit():
                word = None
            end_word()
            while text[i + 1 : i + 2] and text[i + 1] in "<>&|":
                i += 1
            target = True
        elif c in ";|&\n()":
            end_word()
            target = False
            commands.append([])
        elif c.isspace():
            end_word()
        elif c == "#" and word is None:
            i = text.find("\n", i) - 1
            if i < 0:
                break
        else:
            word = (word or "") + c
        i += 1
    end_word()
    return [c for c in commands if c], inner


def _name(word: str) -> str:
    name = re.split(r"[\\/]", word)[-1].lower()
    return re.sub(r"\.(exe|cmd|bat)$", "", name)


def _after_options(words: list, with_value: str) -> list:
    takes = with_value.split()
    while words and (words[0].startswith("-") or _ASSIGNMENT.fullmatch(words[0])):
        words = words[2 if words[0] in takes else 1 :]
    return words


def _follow(words: list, wanted: tuple) -> bool:
    at = 0
    for pattern in wanted:
        while at < len(words) and not re.fullmatch(pattern, words[at], re.IGNORECASE):
            at += 1
        if at == len(words):
            return False
        at += 1
    return True


def _prints(name: str, rest: list) -> bool:
    if rest and rest[0].lower() in _HARMLESS:
        return False
    if _HELPER.fullmatch(name):
        return "get" in [w.lower() for w in rest]
    if name in _ANY_USE:
        return True
    if name in _SUBCOMMAND_FIRST:
        rest = _after_options(rest, "-C -c -R --repo --git-dir --work-tree --registry --prefix")
        return bool(rest) and any(
            re.fullmatch(wanted[0], rest[0], re.IGNORECASE) and _follow(rest, wanted)
            for wanted in _PRINTS[name]
        )
    return any(_follow(rest, wanted) for wanted in _PRINTS.get(name, ()))


def _in_code(code: str) -> Optional[str]:
    """A command written out in a program's own code: os.system("gh auth token") or the same as
    a list. One-word commands are left out: in code they are ordinary names."""
    words = re.findall(r"[\w./@:-]+", code)
    for at, word in enumerate(words):
        name = _name(word)
        if any(w and _follow(words[at + 1 : at + 5], w) for w in _PRINTS.get(name, ())):
            return name
    return None


def _in_command(words: list, deep: int) -> Optional[str]:
    """One command's words, from where it starts: what it runs itself, then what it hands on."""
    while words and (words[0].lower() in _KEYWORDS or _ASSIGNMENT.fullmatch(words[0])):
        words = words[1:]
    if words[1:2] == ["="]:  # PowerShell's $x = gh auth token
        words = words[2:]
    if not words or deep > _DEEP:
        return None
    name, rest = _name(words[0]), words[1:]
    if _prints(name, rest):
        return name
    if name in _WRAPPERS:
        for at, w in enumerate(rest):
            if name == "env" and w in ("-S", "--split-string"):
                return _in_text(" ".join(rest[at + 1 :]), deep + 1)
        rest = _after_options(rest, _WRAPPERS[name])
        if name in ("timeout", "gtimeout", "ssh"):
            rest = rest[1:]  # the time, the machine
        if name in ("watch", "ssh"):
            return _in_text(" ".join(rest), deep + 1)
        return _in_command(rest, deep + 1)
    if name in _FINDERS:
        for at, w in enumerate(rest):
            found = _in_command(rest[at + 1 :], deep + 1) if w in _EXEC else None
            if found:
                return found
    elif name == "eval":
        return _in_text(" ".join(rest), deep + 1)
    elif name in shell._SHELLS | shell._WINDOWS_SHELLS | {"su"}:
        for at, w in enumerate(rest):
            if re.fullmatch(r"-\w*c", w) or shell._COMMAND_FLAG.fullmatch(w):
                own = name in shell._WINDOWS_SHELLS  # all that follows is the command there
                return _in_text(
                    " ".join(rest[at + 1 :] if own else rest[at + 1 : at + 2]), deep + 1
                )
    elif name in _RUNNERS:
        at = next((i for i, w in enumerate(rest) if w in ("exec", "run", "--", "x")), -1)
        for more in (at + 1, at + 2):
            left = _after_options(rest[more:], "")
            found = _in_command(left, deep + 1) if len(left) > 1 or more == at + 1 else None
            if found:
                return found
    elif _CODE.fullmatch(name):
        for at, w in enumerate(rest[:-1]):
            if _CODE_FLAG.fullmatch(w):
                return _in_code(rest[at + 1])
    return None


def _in_text(text: str, deep: int = 0) -> Optional[str]:
    if deep > _DEEP:
        return None
    later = []

    def body(m) -> str:
        # What a shell is given to run counts; any other text only where the shell fills it in.
        start = text.rfind("\n", 0, m.start()) + 1
        line = re.split(r"[\s|;&()]+", text[start : m.start()] + " " + m.group(3))
        if any(_name(w) in shell._SHELLS for w in line):
            later.append(m.group(4))
        elif not m.group(1):
            later.extend(_read('"' + m.group(4).replace('"', " ") + '"')[1])
        return m.group(3) + "\n"

    commands, inner = _read(_HEREDOC.sub(body, text))
    if any(_name(c[0]) in shell._SHELLS and c[1:] in ([], ["-s"], ["-"]) for c in commands):
        inner += [w for c in commands for w in c if " " in w]  # echo '...' | sh
    for words in commands:
        found = _in_command(words, deep)
        if found:
            return found
    for piece in inner + later:
        found = _in_text(piece, deep + 1)
        if found:
            return found
    return None


def prints_sign_in(command: str) -> Optional[str]:
    """The program in `command` that would print a saved sign-in, wherever a command starts in
    it (a chain, a "$(...)", after sudo or xargs, nested in sh -c), or None. The same words in
    a search or a commit message are text. What a script or a program works out when it runs
    stays out of sight, as for every check on a command's text."""
    text = command or ""
    if os.name == "nt":
        text = text.replace("^", "")  # cmd's escape
    # sh's filling in on every OS: Git Bash runs `bash -c "x=gh; $x auth token"` on Windows
    # too, and this pass can only add a question.
    return _in_text(text) or _in_text(shell._fill_in(text, every_os=True))
