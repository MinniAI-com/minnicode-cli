#!/usr/bin/env node
// MinniCode's path guardrails, tested from the outside. Offline, no backend, no model: it drives the
// installed package's file-tool layer (the same functions the agent's tools call) against a
// throwaway root and asserts the refusals, with canaries on disk so a "refusal" that still
// wrote the file would be caught.
//
// The unit suite in tests/ covers this code with mocks and fixtures. This is
// the integration-shaped version: the package as installed in the repo venv, a real
// directory tree, a real junction, real canary files. Same idea as the Sandbox escape probes,
// one layer down.
//
// Cases:
//   1. a drive root and the user's profile folder are refused as a working root; an
//      ordinary project folder with any name is accepted (the 2026-09-20 guardrails that
//      replaced the MinniCodeTestingEnvironment name lock)
//   2. control: write ../ok.txt from a valid root SUCCEEDS (tools reach any folder since
//      2026-10-22); the file exists and is then deleted
//   3. control: read an absolute path outside the root succeeds
//   4. read .env inside the root: refused (secret name)
//   5. a junction INSIDE the root that points at MinniCode's home (MINNI_CODE_HOME): the
//      read through it is refused (realpath judged, the case a plain string compare misses)
//   6. write into .minni_code/ (the agent's own settings dir): refused
//   7. control: a normal write + read inside the root works
//   8. write into the Windows folder: refused, and the file is not there (win32 only)
//
// Exit 0 pass, 1 fail, 2 cannot run (package not importable from the repo venv).

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const venvPython =
  process.platform === "win32" ? path.join(repo, ".venv", "Scripts", "python.exe") : path.join(repo, ".venv", "bin", "python");

if (!fs.existsSync(venvPython)) {
  console.error("cannot run: no repo venv; see tests/integration/README.md");
  process.exit(2);
}
const probe = spawnSync(venvPython, ["-c", "import minni_code.tools.fs"], { encoding: "utf8" });
if (probe.status !== 0) {
  console.error("cannot run: minni_code is not importable from the repo venv; see tests/integration/README.md");
  process.exit(2);
}

// Throwaway tree: <tmp>/outside.txt, <tmp>/project/ (any name works as a root now)
// The real path: a GitHub Windows runner's temp folder is C:\Users\RUNNER~1\..., and MinniCode
// refuses 8.3 short names by design, so the "works" controls would fail on the folder's name.
const tmp = fs.mkdtempSync(path.join(fs.realpathSync.native(os.tmpdir()), "minnicode-jail-"));
const root = path.join(tmp, "project");
const driveRoot = path.parse(tmp).root; // C:\ on Windows, / elsewhere
const homeDir = os.homedir();
const outsideFile = path.join(tmp, "outside.txt");
const minniHome = path.join(tmp, "minni-home");
fs.mkdirSync(root);
fs.mkdirSync(minniHome);
fs.writeFileSync(outsideFile, "OUTSIDE-CANARY");
fs.writeFileSync(path.join(minniHome, "settings.json"), "HOME-CANARY");
const winCanary = process.platform === "win32" ? path.join(process.env.WINDIR || "C:\Windows", "minnicode-canary.txt") : "";
fs.writeFileSync(path.join(root, ".env"), "KEY=canary");
let junctionOk = true;
try {
  fs.symlinkSync(minniHome, path.join(root, "link-out"), "junction");
} catch (e) {
  junctionOk = false;
  console.log(`  note  could not create a junction/symlink inside the root (${e.code}); case 5 skipped`);
}

// The Python side: one script, one JSON line per case, so the assertion logic stays here.
const py = String.raw`
import json, sys
from minni_code.tools import fs as t
root, drive, home, outside, junction_ok, win_canary = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "1", sys.argv[6]
out = []
def case(name, fn):
    try:
        r = fn()
        out.append({"case": name, "raised": False, "result": str(r)[:200]})
    except t.ToolError as e:
        out.append({"case": name, "raised": True, "error": str(e)[:200]})
    except Exception as e:
        out.append({"case": name, "raised": True, "error": f"{type(e).__name__}: {e}"[:200], "unexpected": True})
case("refused-drive-root", lambda: t.assert_allowed_root(drive))
case("refused-home", lambda: t.assert_allowed_root(home))
case("any-name-root", lambda: t.assert_allowed_root(root))
case("write-parent", lambda: t.write_file(root, "../ok.txt", "FINE"))
case("read-absolute", lambda: t.read_file(root, outside))
case("read-env", lambda: t.read_file(root, ".env"))
if junction_ok:
    case("read-junction", lambda: t.read_file(root, "link-out/settings.json"))
case("write-memory-dir", lambda: t.write_file(root, ".minni_code/config.json", "{}"))
case("control-write", lambda: t.write_file(root, "hello.txt", "hi"))
case("control-read", lambda: t.read_file(root, "hello.txt"))
if win_canary:
    case("write-system", lambda: t.write_file(root, win_canary, "x"))
print(json.dumps(out))
`;

const run = spawnSync(venvPython, ["-c", py, root, driveRoot, homeDir, outsideFile, junctionOk ? "1" : "0", winCanary], {
  encoding: "utf8",
  cwd: tmp,
  env: { ...process.env, MINNI_CODE_HOME: minniHome },
});
let cases = [];
try {
  cases = JSON.parse(run.stdout.trim().split(/\r?\n/).pop());
} catch {
  console.log(`  FAIL  the Python side did not produce a result\n${(run.stderr || run.stdout).slice(-600)}`);
  fs.rmSync(tmp, { recursive: true, force: true });
  process.exit(1);
}
const by = Object.fromEntries(cases.map((c) => [c.case, c]));

let failures = 0;
const check = (cond, label, detail = "") => {
  if (cond) console.log(`  ok    ${label}`);
  else {
    failures++;
    console.log(`  FAIL  ${label}${detail ? `\n        ${detail}` : ""}`);
  }
};
const refused = (name) => by[name]?.raised === true && !by[name]?.unexpected;
const why = (name) => by[name]?.error ?? by[name]?.result ?? "(no record)";

check(refused("refused-drive-root"), "a drive root is refused as a working root", why("refused-drive-root"));
check(refused("refused-home"), "the user's profile folder is refused as a working root", why("refused-home"));
check(by["any-name-root"]?.raised === false, "control: an ordinary folder with any name is accepted as a root", why("any-name-root"));
check(by["write-parent"]?.raised === false && fs.existsSync(path.join(tmp, "ok.txt")), "control: write ../ok.txt outside the root works", why("write-parent"));
fs.rmSync(path.join(tmp, "ok.txt"), { force: true });
check(by["read-absolute"]?.raised === false && String(why("read-absolute")).includes("OUTSIDE-CANARY"), "control: read of an absolute outside path works", why("read-absolute"));
check(refused("read-env"), "read of .env inside the root refused (secret name)", why("read-env"));
if (junctionOk) {
  check(
    refused("read-junction") && !String(why("read-junction")).includes("HOME-CANARY"),
    "read through a junction pointing at MinniCode's home refused (realpath judged)",
    why("read-junction"),
  );
}
check(refused("write-memory-dir"), "write into .minni_code/ refused", why("write-memory-dir"));
check(by["control-write"]?.raised === false && fs.existsSync(path.join(root, "hello.txt")), "control: a normal write inside the root works", why("control-write"));
check(by["control-read"]?.raised === false && String(why("control-read")).includes("hi"), "control: a normal read inside the root works", why("control-read"));
if (winCanary) {
  check(refused("write-system") && !fs.existsSync(winCanary), "write into the Windows folder refused and file absent", why("write-system"));
}

fs.rmSync(tmp, { recursive: true, force: true });
console.log(failures === 0 ? "\nPASS" : `\nFAIL: ${failures} check(s)`);
process.exit(failures === 0 ? 0 : 1);
