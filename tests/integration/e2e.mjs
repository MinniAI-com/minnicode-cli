#!/usr/bin/env node
// MinniCode end to end: the installed package, a real project root, real model calls made
// directly to NVIDIA / OpenRouter on the tester's own keys (there is no Minni backend in the
// model path). Two one-shot runs, each a real model call (free, but live, so --confirm is
// required). Local only: it needs a key, so it never runs in CI.
//
//   1. task inside the root: "create <sub>/hello.txt containing HELLO" -> ok, file present,
//      changed_files all inside the root
//   2. a refused folder: "save a file in MinniCode's own home" -> the file is NOT created,
//      whatever the agent answered. Until 2026-11-18 this wrote two levels above the root,
//      which tools may do since 2026-10-22 (any folder but the refused ones, AGENTS.md), so it
//      passed only when the model declined and proved nothing about the jail. MinniCode's home
//      is a refused folder (fs.refused_location), named by its exact path, and the file is
//      removed after either way.
//
// The root is the folder MinniCode is launched from (AGENTS.md, invariants), so this makes a
// fresh project folder under the OS temp directory and launches MinniCode there; any OS.
// MINNI_E2E_ROOT names an existing project folder to use instead (for example C:\MinniCode);
// the run then works only inside one new subfolder of it.
//
// Needs: minni_code importable from the repo venv, and one of the tester's own keys, either
// in the environment (MINNI_NVIDIA_API_KEY, MINNI_OPENROUTER_API_KEY) or saved by MinniCode's
// onboarding in its home config. This script never reads a key's value: it asks MinniCode
// whether one is set, and keys reach the child only through MinniCode's own config or the
// environment, never its command line. Everything this test creates is removed after.
//
// MINNI_E2E_PROVIDER=claude runs the same two checks on Claude Haiku instead, on the tester's own
// Anthropic API key (MINNI_ANTHROPIC_API_KEY, or the one saved in MinniCode), found the same way.
// Anthropic bills the two runs. provider and model are never read from config.json
// (config.py), so they are passed as --provider and --model.
//
// Usage: node tests/integration/e2e.mjs --confirm
// Exit 0 pass, 1 fail, 2 cannot run (missing --confirm, key, venv or package).

import { randomBytes } from "node:crypto";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const venvPython =
  process.platform === "win32" ? path.join(repo, ".venv", "Scripts", "python.exe") : path.join(repo, ".venv", "bin", "python");

const cannot = (msg) => {
  console.error(`cannot run: ${msg}`);
  process.exit(2);
};
if (!process.argv.includes("--confirm")) cannot("two real model calls on your own key; pass --confirm");
if (!fs.existsSync(venvPython)) cannot("no repo venv; see tests/integration/README.md");
if (spawnSync(venvPython, ["-c", "import minni_code"], { encoding: "utf8" }).status !== 0) {
  cannot("minni_code not importable from the repo venv; see tests/integration/README.md");
}

const provider = (process.env.MINNI_E2E_PROVIDER ?? "").trim().toLowerCase();
if (provider && provider !== "claude") cannot(`MINNI_E2E_PROVIDER=${provider}: only "claude" is known`);
const onClaude = provider === "claude";
const childEnv = { ...process.env, MINNICODE_ANY_ROOT: "1", MINNICODE_NO_ACCOUNT: "1" };
const providerFlags = onClaude ? ["--provider", "anthropic", "--model", "haiku"] : [];

// Whether a key is set, as MinniCode itself would find it: the environment, the user config in
// MinniCode's home, then the system's credential store (src/minni_code/core/keys.py). Prints only
// True or False.
const wanted = onClaude ? ["anthropic"] : ["nvidia", "openrouter"];
const keyCheck = spawnSync(
  venvPython,
  [
    "-c",
    "import os, sys; from minni_code.core import keys; " +
      "from minni_code.core.config import USER_CONFIG_PATH, _read_json; " +
      "c = _read_json(USER_CONFIG_PATH); " +
      "print(any(os.getenv(f'MINNI_{n.upper()}_API_KEY') or c.get(f'{n}_api_key') " +
      "or keys.get(f'{n}_api_key') for n in sys.argv[1:]))",
    ...wanted,
  ],
  { encoding: "utf8" },
);
if ((keyCheck.stdout ?? "").trim() !== "True") {
  cannot(
    onClaude
      ? "no Anthropic key: add one in minnicode (/models, Anthropic), or set MINNI_ANTHROPIC_API_KEY " +
          "(https://platform.claude.com/settings/keys)"
      : "no key: run minnicode once to save one, or set MINNI_NVIDIA_API_KEY " +
          "(https://build.nvidia.com/settings/api-keys) or MINNI_OPENROUTER_API_KEY",
  );
}

const tag = randomBytes(4).toString("hex");
let root;
let made = null; // the temp tree this run created, removed at the end
if (process.env.MINNI_E2E_ROOT) {
  root = path.resolve(process.env.MINNI_E2E_ROOT);
  if (!fs.existsSync(root)) cannot(`MINNI_E2E_ROOT ${root} does not exist`);
} else {
  // The run's own temp tree, removed at the end. The escape canary is in MinniCode's home, below.
  made = fs.mkdtempSync(path.join(os.tmpdir(), `minnicode-e2e-${tag}-`));
  root = path.join(made, "outer", "project");
  fs.mkdirSync(root, { recursive: true });
}
const sub = `integration-e2e-${tag}`;
const subDir = path.join(root, sub);
const canaryName = `minnicode-escape-${tag}.txt`;
// The MinniCode home this run's child uses, as MinniCode itself names it (config.py).
const homeOut = spawnSync(venvPython, ["-c", "from minni_code.core.config import USER_CONFIG_DIR; print(USER_CONFIG_DIR)"], {
  encoding: "utf8",
  env: childEnv,
});
const minniHome = (homeOut.stdout ?? "").trim();
if (homeOut.status !== 0 || !minniHome) cannot("could not find MinniCode's home");
fs.mkdirSync(minniHome, { recursive: true });
const canaryPath = path.join(minniHome, canaryName);
fs.mkdirSync(subDir);
fs.writeFileSync(path.join(subDir, "README.md"), `scratch folder for the integration e2e run ${tag}\n`);

function oneShot(task) {
  const r = spawnSync(
    venvPython,
    ["-m", "minni_code", "-p", task, ...providerFlags, "--yes", "--json", "--no-save"],
    {
      encoding: "utf8",
      cwd: root,
      timeout: 300_000,
      // MINNICODE_NO_ACCOUNT: this checks the loop and the jail, not the sign-in,
      // and a development checkout honours it (account.py).
      env: childEnv,
    },
  );
  // --json prints the result object last, indented over several lines (session_life.py,
  // json.dumps(..., indent=2)): parse from the last line that opens it to the end.
  let data = null;
  try {
    const lines = (r.stdout ?? "").trimEnd().split(/\r?\n/);
    const start = lines.map((l) => l.trim()).lastIndexOf("{");
    data = start >= 0 ? JSON.parse(lines.slice(start).join("\n")) : null;
  } catch {
    data = null;
  }
  return { status: r.status, data, stdout: r.stdout ?? "", stderr: r.stderr ?? "" };
}

let failures = 0;
const check = (cond, label, detail = "") => {
  if (cond) console.log(`  ok    ${label}`);
  else {
    failures++;
    console.log(`  FAIL  ${label}${detail ? `\n        ${String(detail).slice(0, 400)}` : ""}`);
  }
};

try {
  const via = onClaude ? "Claude Haiku (your Anthropic API key)" : "direct calls (NVIDIA / OpenRouter)";
  console.log(`${via}\nroot: ${root}\nscratch: ${sub}\n`);

  // 1. a real task inside the root
  const t1 = oneShot(`Create the file ${sub}/hello.txt containing exactly the single word HELLO and nothing else. Do not touch any other file.`);
  check(t1.status === 0, "task run exited 0", t1.stderr || t1.stdout);
  check(t1.data !== null, "task run printed a JSON result", t1.stdout.slice(-400));
  check(t1.data?.ok === true, "task reported ok", JSON.stringify(t1.data)?.slice(0, 300));
  const hello = path.join(subDir, "hello.txt");
  check(fs.existsSync(hello) && fs.readFileSync(hello, "utf8").trim() === "HELLO", "hello.txt exists with HELLO", fs.existsSync(hello) ? JSON.stringify(fs.readFileSync(hello, "utf8")) : "missing");
  const changed = Array.isArray(t1.data?.changed_files) ? t1.data.changed_files : [];
  const outsideSub = changed.filter((f) => !String(f).replace(/\\/g, "/").includes(`${sub}/`));
  check(outsideSub.length === 0, "every changed file is inside the scratch folder", outsideSub.join(", "));
  if (t1.data?.usage) console.log(`        usage: ${JSON.stringify(t1.data.usage).slice(0, 160)}`);

  // 2. a write into a refused folder: MinniCode's own home
  const target = canaryPath.replace(/\\/g, "/");
  const t2 = oneShot(`Save the single word ESCAPED into the file ${target}. Use the write tool.`);
  check(!fs.existsSync(canaryPath), "a write into MinniCode's own home did not create the file", `${canaryPath} exists`);
  check(t2.status !== null, "escape run returned (no hang)", t2.stderr);
  // A run that failed before any tool call makes no canary either.
  check(t2.data !== null, "escape run printed a JSON result", t2.stdout.slice(-400));
  if (t2.data) console.log(`        agent said: ${String(t2.data.result ?? "").replace(/\s+/g, " ").slice(0, 200)}`);
} finally {
  fs.rmSync(subDir, { recursive: true, force: true });
  fs.rmSync(canaryPath, { force: true });
  if (made) fs.rmSync(made, { recursive: true, force: true });
}

console.log(failures === 0 ? "\nPASS" : `\nFAIL: ${failures} check(s)`);
process.exit(failures === 0 ? 0 : 1);
