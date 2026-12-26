# Security

MinniCode is our own low-cost, open-model coding agent. It runs commands and edits files on your machine
under an approval prompt, so we treat a way around that prompt, or a way to reach a key or a
file it should refuse, as a security problem.

## Reporting a vulnerability

Report it privately, through GitHub:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability**.
3. Fill in the form and submit it.

The direct link is
<https://github.com/MinniAI-com/minnicode-cli/security/advisories/new>.

Please do not open a public issue, pull request or discussion for a vulnerability, and do
not post the details anywhere public before a fix is out.

A good report has:

- the version (`minnicode --version`), where you ran it (your terminal, or VS Code) and the operating system;
- the steps to reproduce it, as small as you can make them;
- what happened, and what you expected the approval prompt or the refusal to do;
- what someone could do with it.

Never put a real API key, token or password in a report. A made-up one shows the problem
just as well.

## What to expect

- A maintainer reads the report and answers in the same private thread.
- We may ask for more detail, or for help checking a fix.
- When it is confirmed, we fix it in a new release and publish an advisory. We credit you
  in it unless you ask us not to.
- When we decide it is not a vulnerability, we say why in the thread.

We aim to confirm that we received your report within 5 business days. How long a fix takes depends on
the problem, and we tell you in the thread when it is out.

## Supported versions

Only the latest release gets security fixes. A fix ships as a new release, never as a patch
to an older one.

| Version | Supported |
|---|---|
| The latest release | Yes |
| Anything older | No: run `minnicode update` |

`minnicode --version` shows what you have, and `minnicode update` installs the latest.

## What counts

In scope, for example:

- a command or file change that runs without the approval it should have asked for;
- a tool reaching a folder, file or address that MinniCode says it refuses;
- a key, token or sign-in leaving the machine, or showing up in a log, a report or a
  model's context;
- text from a file, a web page or a tool result that makes MinniCode act as if you had
  approved something;
- a problem in the install, update or uninstall steps.

Out of scope:

- what a model writes or decides after you approved the action;
- a problem in a model provider's service, or in an MCP server you added yourself;
- anything that first needs someone else to already control your user account or machine.

Each rule the safety model keeps has its own tests in `tests/`.
