"""The one list of what a key looks like (core/key_shapes.py), as it is used on what a command
printed (redact.hide): each kind is hidden, a word is never taken for one, and the rest of the
output stays word for word."""

import base64
import time

from minni_code.core import key_shapes
from minni_code.memory.compile import credential_lines
from minni_code.safety import redact
from tests import fake_keys
from tests.cases import each_case

HEX = "3f786850e387550fdab836ed7e6dc881de23001b"
RANDOM = "q7Rk2VbX9mTz4LpW8sHd3NcY6fJgA5uE"
UUID = "6a174c20-f6de-a53c-74d2-6018fcceff64"

WHERE = [
    "%s",
    "line %s end",
    "STRIPE=%s\nNEXT=1",
    '{"Env": ["A=%s", "B=2"]}',
    '{"log": "first\\n%s\\nlast"}',
    "+  key: '%s',",
    "\x1b[32m%s\x1b[0m done",
    "https://example.com/x?q%%3D%s&y=1",
]


def test_every_kind_is_hidden_wherever_it_stands_and_the_rest_stays():
    for name, key in fake_keys.every().items():
        for where in WHERE:
            mark = redact.MARK.format(name)
            assert redact.hide(where % key) == where % mark, (name, where)


def test_a_mark_is_read_again_as_one_and_never_hidden_twice():
    text = " ".join(redact.hide(key) for key in fake_keys.every().values())
    assert sum(redact.marks(text).values()) == len(fake_keys.every())
    assert redact.hide(text) == text


SECRETS = [
    ("postgres://ann:%s@db.example.com:5432/app", "s3cret", "password"),
    ("redis://:%s@cache.example.com:6379/0", "word", "password"),
    ("postgres://ann:%s@db.example.com/app", "p@ss#1", "password"),
    ("a://u:%s@h.example.com,b", "x", "password"),
    # A password that a machine made is one on this computer too, and any one is elsewhere.
    ("postgres://postgres:%s@localhost:5432/app", RANDOM[:12], "password"),
    ("mongodb://app:%s@db:27017,db.example.com:27017/app", "word", "password"),
    ("postgres://app:%s@10.0.0.5/app", "word", "password"),
    ("postgres://app:%s@[2001:db8::1]/app", "word", "password"),
    ("postgres://app:%s@${DB_HOST}/app", "word", "password"),
    ("smtp://ann@example.com:%s@smtp.example.com:587", "word", "password"),
    ("AWS_SECRET_ACCESS_KEY=%s", RANDOM + "/K7MDENG", "secret"),
    ('"accessToken": "%s",', RANDOM, "token"),
    ("DB_PASSWORD: %s", RANDOM[:20], "password"),
    ("X_API_KEY=%s", HEX, "key"),
    ("next_token_secret=%s", RANDOM, "token"),
    ('"page_access_token": "%s"', RANDOM, "token"),
    ("> Authorization: Bearer %s", RANDOM, "token"),
    ("serve --port 80 --api-token %s --quiet", RANDOM, "token"),
    ("<user>ann</user><password>%s</password>", RANDOM, "password"),
    ("> Authorization: Basic %s", base64.b64encode(b"ann:hunter2").decode(), "password"),
    # HashiCorp Vault's secret_id, in its own table, in JSON, in a file and in a command.
    (f"role_id    {UUID}\nsecret_id               %s\nsecret_id_ttl    10m", UUID, "secret"),
    ('{"secret_id": "%s", "secret_id_ttl": 600}', UUID, "secret"),
    ('{\\"secret_id\\":\\"%s\\"}', UUID.upper(), "secret"),
    ("VAULT_SECRET_ID=%s", UUID, "secret"),
    ("app-role:\n  secret-id: %s\n", UUID, "secret"),
    ("{ roleId: 'web', secretId: '%s' }", UUID, "secret"),
    ("appRoleSecretId = %s", UUID, "secret"),
    # The token of a page, not of the next page.
    ("FB_PAGE_TOKEN=%s", "EAAG" + RANDOM * 3, "token"),
    ('"facebookPageToken": "%s"', RANDOM, "token"),
    ("MY_META_PAGE_TOKEN: %s", RANDOM, "token"),
]


def _case_a_secret_by_its_name(line, value, name):
    assert redact.hide(line % value) == line % redact.MARK.format(name)


def test_a_value_that_its_name_or_its_address_says_is_a_secret_is_hidden():
    each_case(_case_a_secret_by_its_name, "line, value, name", SECRETS)


ORDINARY = [
    "PASSWORD=test",
    "token = next_token()",
    "token = generate_token_v2_final()",
    "secret = load(settings.SECRET_NAME_2)",
    f"commit {HEX}",
    f"{HEX}{HEX[:24]}  dist/app.tar.gz",
    f"task-{HEX}",
    "550e8400-e29b-41d4-a716-446655440000",
    '"integrity": "sha512-' + RANDOM * 2 + '=="',
    '"js-tokens": "^3.0.0 || ^4.0.0",',
    f'"NextToken": "{RANDOM}", "nextPageToken": "{RANDOM}", "nextSyncToken": "{RANDOM}"',
    f"page_token={RANDOM}&x=1 NEXT_TOKEN={RANDOM} continuationToken: {RANDOM}",
    f"aws s3api list-objects-v2 --starting-token {RANDOM} --next-token {RANDOM}",
    f"config_page_token={RANDOM} pageToken: {RANDOM} fb_next_page_token={RANDOM}",
    f'"SecretId": "{UUID}" SecretId={UUID} "SecretId": "prod/db-7f3aZq" SECRET_ID={RANDOM}',
    f"role_id   {UUID}\nAZURE_CLIENT_SECRET_ID={UUID} clientSecretId: {UUID}",
    f"secret_id = aws_secretsmanager_secret.db.id\nsecret_id  {UUID}-prod/db",
    f'api_key_id: {HEX} "secretKeyId": "{RANDOM}" TOKEN_ID={HEX}',
    "postgres://postgres:postgres@localhost:5432/app mysql://root:root@127.0.0.1/x",
    "DATABASE_URL=postgres://app:changeme123@db:5432/app redis://:word@[::1]:6379",
    "amqp://guest:guest@host.docker.internal:5672 mongodb://a:pass-word@one:27017,two:27017/x",
    "['postgresql://postgres:postgres@db', postgres://a:a@db] postgres://a:a@localhost.",
    "postgres://USER:PASSWORD@HOST:PORT/DATABASE",
    "tokenizer: meta-llama/Llama-3.1-8B-Instruct-v2",
    "max_tokens: 4096",
    "usage: serve [--token TOKEN] --password read-from-the-prompt-2",
    "data:image/png;base64," + base64.b64encode(bytes(range(256)) * 12).decode(),
    "http://localhost:3000/a@b http://h:8080?email=a@b.c",
    f"docker-pullable://nginx:1.25@sha256:{HEX}{HEX[:24]}",
    "git clone git@github.com:a/b.git https://git@github.com:a/b ssh://git@h:22/x@y",
    "postgres://${USER}:${PASS}@h postgres://{u}:{p}@{h} postgres://u:***@h",
    "secret: arn:aws:secretsmanager:us-east-1:123456789012:secret:prod/db",
    "flask-sqlalchemy-with-a-long-name-2 class=sk-estimator-container-id-12",
    "gh" + "p_" + "x" * 36,
    "pass" + "word: correct-horse-battery-staple-42",
    "if '-----BEGIN PRIVATE %s' in s and '-----END PRIVATE %s' in s:" % (("KEY-----",) * 2),
    "-----BEGIN PUBLIC KEY-----\n" + RANDOM * 2 + "\n-----END PUBLIC KEY-----",
]


def _case_ordinary(line):
    assert redact.hide(line) == line


def test_ordinary_output_stays_word_for_word():
    each_case(_case_ordinary, "line", ORDINARY)


def test_a_key_in_colours_or_in_two_byte_letters_is_hidden():
    key = fake_keys.every()["Anthropic key"]
    grep = f"\x1b[01;31m\x1b[K{key[:7]}\x1b[m\x1b[K{key[7:]} and more"
    mark = redact.MARK.format("Anthropic key")
    assert redact.hide(grep) == f"\x1b[01;31m\x1b[K{mark} and more"
    assert redact.hide("\0".join(f"a {key} b")) == "\0".join("a ") + "\0" + mark + "\0 \0b"


def test_a_private_key_without_its_end_is_hidden_as_far_as_it_goes():
    lines = fake_keys.every()["private key"].splitlines()
    mark = redact.MARK.format("private key")
    assert redact.hide("\n".join(lines[:5])) == mark
    assert redact.hide("\n".join(lines[:5]) + "\n$ done here") == mark + "\n$ done here"
    assert redact.hide("a\n" + "\\n".join(lines) + '", "b": 1') == "a\n" + mark + '", "b": 1'


def test_the_reports_the_memory_check_and_the_cut_know_every_kind_too():
    for name, key in fake_keys.every().items():
        text = f"it said {key} here"
        cleaned = redact.redact(text)
        assert cleaned.startswith("it said ") and cleaned.endswith("[redacted] here"), name
        assert key[-12:] not in cleaned and len(cleaned) < 40, name
        assert credential_lines(text), name
        for at in range(9, 8 + len(key)):
            shown = redact.head(text, at) + "|" + redact.tail(text, len(text) - at)
            assert key[:12] not in shown and key[-12:] not in shown, (name, at)


def test_a_cut_through_vaults_table_leaves_no_half_of_the_id():
    text = f"secret_id               {UUID}\nsecret_id_ttl           10m"
    for at in range(25, 24 + len(UUID)):
        shown = redact.head(text, at) + "|" + redact.tail(text, len(text) - at)
        assert UUID[:8] not in shown and UUID[-8:] not in shown, at


def test_where_a_key_may_still_be_going_on():
    for name, key in fake_keys.every().items():
        for size in range(9 if name != "private key" else 40, len(key) + 1):
            text = f"first line\nit is {key[:size]}"
            assert key_shapes.unfinished(text) <= len("first line\nit is "), (name, size)
        assert key_shapes.unfinished(f"it is {key} ") == len(f"it is {key} "), name
    vault = "secret_id               "
    for text in (
        "postgres://ann:s3c",
        "SG.aB3",
        "X_TOKEN=",
        "password: s3c",
        "Bearer q7R",
        vault,
        vault + UUID[:20],
    ):
        assert key_shapes.unfinished("a\n" + text) < len("a\n" + text), text
    for text in ("", "Password: ", "Continue? [y/N] ", "http://localhost:8000", "step 2 of 3"):
        assert key_shapes.unfinished(text) == len(text), text


def test_a_long_output_takes_no_time():
    for piece in (
        "token=",
        "sk-",
        "://a:b",
        '"token": "a",',
        "-----BEGIN PRIVATE KEY-----\n",
        "secret_id  ",
        "a" * 99,
    ):
        text = piece * (200_000 // len(piece))
        start = time.perf_counter()
        redact.hide(text)
        key_shapes.unfinished(text)
        assert time.perf_counter() - start < 3, piece
