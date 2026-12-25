#!/usr/bin/env node
// MinniCode's wheel, built and inspected from the outside. Offline, no backend, no model: it
// runs `pip wheel` against this repo with the repo venv and checks the artefact a real
// installer (uv, pip) would receive is actually complete, since setuptools silently drops any
// file that is not declared as package-data or a package module.
//
// Cases:
//   1. `pip wheel . --no-deps` produces exactly one wheel
//   2. the wheel is named minnicode-<version>-py3-none-any.whl exactly (the distribution is
//      "minnicode", not "minni-code"; only the import package stays minni_code) and its
//      dist-info folder is minnicode-<version>.dist-info
//   3. the wheel contains minni_code/memory/AlwaysOnMemory.md (memory/loader.py reads it next to the .py
//      file when not frozen; without package-data it silently drops out of the wheel)
//   3b. the wheel contains the built-in agents, minni_code/custom/builtin_agents/*.json
//   3c. the wheel contains the chat's help index and minnicode.md, the notices file and the icon
//   4. the wheel's METADATA reports the same version
//   5. the wheel's entry_points.txt lists all three console scripts: minnicode, minni,
//      minni-code
//   6. the wheel, installed in a fresh environment, starts, and has no feature of MinniCode Desktop (tests/repo/test_terminal_has_no_desktop.py)
//
// <version> is read from pyproject.toml, not written here. It used to be three
// hardcoded "0.3.0" strings, which went stale the moment the project reached 0.4.0 (b03d9fd) and
// failed this test on every branch for a packaging change that never happened. What this file is
// for is that the wheel agrees with the project it was built from; a copy of the version here
// only tests that somebody remembered to edit two files.
//
// Exit 0 pass, 1 fail, 2 cannot run (no repo venv, or pip wheel itself failed).

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const venvPython =
  process.platform === "win32" ? path.join(repo, ".venv", "Scripts", "python.exe") : path.join(repo, ".venv", "bin", "python");
const minniCodeDir = repo;

if (!fs.existsSync(venvPython)) {
  console.error("cannot run: no repo venv; see tests/integration/README.md");
  process.exit(2);
}

/** The version the wheel must carry, from the project that builds it. A pyproject.toml this test
 * cannot read a version out of is a cannot-run, not a fail: nothing was measured either way. */
const pyprojectPath = path.join(minniCodeDir, "pyproject.toml");
const pyproject = fs.existsSync(pyprojectPath) ? fs.readFileSync(pyprojectPath, "utf8") : "";
const VERSION = /^\s*version\s*=\s*["']([^"']+)["']/m.exec(pyproject)?.[1];
if (!VERSION) {
  console.error(`cannot run: no version found in ${path.relative(repo, pyprojectPath)}`);
  process.exit(2);
}

// The real path: a GitHub Windows runner's temp folder has a short name (RUNNER~1), and the folders
// Python prints are compared with this one.
const tmp = fs.mkdtempSync(path.join(fs.realpathSync.native(os.tmpdir()), "minnicode-wheel-"));

// setuptools builds in <repo>/build by default and packs whatever an earlier build left there, so
// a file since moved out of the open package would be back in the wheel. Build in the scratch folder.
const distutils = path.join(tmp, "distutils.cfg");
fs.writeFileSync(distutils, `[build]\nbuild_base = ${path.join(tmp, "build").replace(/\\/g, "/")}\n`);
const build = spawnSync(venvPython, ["-m", "pip", "wheel", minniCodeDir, "--no-deps", "-w", tmp, "-q"], {
  encoding: "utf8",
  env: { ...process.env, DIST_EXTRA_CONFIG: distutils },
});
if (build.status !== 0) {
  console.error(`cannot run: pip wheel failed\n${(build.stderr || build.stdout).slice(-800)}`);
  fs.rmSync(tmp, { recursive: true, force: true });
  process.exit(2);
}

let failures = 0;
const check = (cond, label, detail = "") => {
  if (cond) console.log(`  ok    ${label}`);
  else {
    failures++;
    console.log(`  FAIL  ${label}${detail ? `\n        ${detail}` : ""}`);
  }
};

const wheels = fs.readdirSync(tmp).filter((f) => f.endsWith(".whl"));
const EXPECTED_WHEEL = `minnicode-${VERSION}-py3-none-any.whl`;
const EXPECTED_DIST_INFO = `minnicode-${VERSION}.dist-info`;

check(wheels.length === 1, "pip wheel produces exactly one wheel", wheels.join(", ") || "(none)");

if (wheels.length !== 1) {
  fs.rmSync(tmp, { recursive: true, force: true });
  console.log(`\nFAIL: ${failures} check(s)`);
  process.exit(1);
}

check(wheels[0] === EXPECTED_WHEEL, `the wheel is named ${EXPECTED_WHEEL} exactly`, `got ${wheels[0]}`);

const wheelPath = path.join(tmp, wheels[0]);

const py = String.raw`
import json, re, sys, zipfile
wheel, dist_info = sys.argv[1], sys.argv[2]
z = zipfile.ZipFile(wheel)
names = z.namelist()
def read(name):
    try:
        return z.read(name).decode("utf-8")
    except KeyError:
        return None
out = {
    "names": names,
    "metadata": read(f"{dist_info}/METADATA"),
    "entry_points": read(f"{dist_info}/entry_points.txt"),
}
print(json.dumps(out))
`;

const inspect = spawnSync(venvPython, ["-c", py, wheelPath, EXPECTED_DIST_INFO], { encoding: "utf8" });
let info;
try {
  info = JSON.parse(inspect.stdout.trim().split(/\r?\n/).pop());
} catch {
  console.log(`  FAIL  the wheel could not be inspected\n${(inspect.stderr || inspect.stdout).slice(-600)}`);
  fs.rmSync(tmp, { recursive: true, force: true });
  process.exit(1);
}

const distInfos = [...new Set(info.names.map((name) => name.split("/")[0]).filter((top) => top.endsWith(".dist-info")))];
check(distInfos.length === 1 && distInfos[0] === EXPECTED_DIST_INFO, `the dist-info folder is named ${EXPECTED_DIST_INFO} exactly`, `got ${distInfos.join(", ")}`);
check(info.names.includes("minni_code/memory/AlwaysOnMemory.md"), "the wheel contains minni_code/memory/AlwaysOnMemory.md", "missing from package-data");
// The built-in agents (custom/agents.py reads them next to the .py file, 2026-11-28).
for (const name of [
  "builder", "reviewer", "tester", "security-reviewer", "docs-writer",
  "code-reader", "researcher", "architect", "debugger", "refactorer", "challenger",
]) {
  const file = `minni_code/custom/builtin_agents/${name}.json`;
  check(info.names.includes(file), `the wheel contains ${file}`, "missing from package-data");
}
// The chat's help index (help/search.py imports it; scripts/render/render_help.py renders it) and its
// OnDemandMemory module (2026-11-25).
for (const file of ["minni_code/_generated/help_index.py", "minni_code/help/search.py", "minni_code/memory/OnDemandMemory/minnicode.md"]) {
  check(info.names.includes(file), `the wheel contains ${file}`, "missing from the wheel");
}
// The licenses `--licenses` prints, and the icon winicon.py stamps on the launchers.
for (const file of ["minni_code/THIRD_PARTY_NOTICES.txt", "minni_code/assets/MinniCode.ico"]) {
  check(info.names.includes(file), `the wheel contains ${file}`, "missing from package-data");
}
// Split rather than build a regex out of the version: METADATA is a line-per-field file, and an
// exact line match needs no escaping of the dots in a version string.
const metadataLines = (info.metadata ?? "").split(/\r?\n/);
check(metadataLines.includes(`Version: ${VERSION}`), `METADATA reports Version: ${VERSION}`, info.metadata ?? "(no METADATA found)");
const entryPoints = info.entry_points ?? "";
for (const script of ["minnicode", "minni", "minni-code"]) {
  check(new RegExp(`^${script}\\s*=\\s*minni_code\\.__main__:main$`, "m").test(entryPoints), `entry_points.txt lists the ${script} console script`, entryPoints || "(no entry_points.txt found)");
}

// The wheel as a person gets it: a fresh environment, its console scripts written by pip. The
// packages it depends on come from the repo venv's folder, named in a .pth file: Python reads no
// .pth inside a folder added that way, so the checkout's own src/ stays off the path.
const env = path.join(tmp, "venv");
const bin = path.join(env, process.platform === "win32" ? "Scripts" : "bin");
const envPython = path.join(bin, process.platform === "win32" ? "python.exe" : "python");
const run = (command, args) => spawnSync(command, args, { encoding: "utf8", cwd: tmp });
const where = (python, what) => run(python, ["-c", `import sysconfig; print(sysconfig.get_path("${what}"))`]).stdout.trim();
let made = run(venvPython, ["-m", "venv", "--without-pip", env]);
if (made.status === 0) {
  fs.writeFileSync(path.join(where(envPython, "purelib"), "repo-packages.pth"), `${where(venvPython, "purelib")}\n`);
  made = run(venvPython, ["-m", "pip", "--python", envPython, "install", "-q", "--no-deps", "--no-index", wheelPath]);
}
check(made.status === 0, "the wheel installs in a fresh environment", (made.stderr || made.stdout || "").slice(-800));
if (made.status === 0) {
  const copy = run(envPython, ["-c", "import minni_code; print(minni_code.__file__)"]);
  // Compared by the real folder: on macOS the temp folder is reached through a link (/var), and
  // some Pythons print the folder behind it.
  const file = copy.stdout.trim();
  const inside = fs.existsSync(file) && fs.realpathSync(file).startsWith(fs.realpathSync(env) + path.sep);
  check(inside, "the installed copy runs", copy.stdout + copy.stderr);
  const version = run(path.join(bin, process.platform === "win32" ? "minnicode.exe" : "minnicode"), ["--version"]);
  check(version.stdout.includes(VERSION), "the installed minnicode command starts", version.stdout + version.stderr);
  const terminal = run(venvPython, [path.join(repo, "tests", "repo", "test_terminal_has_no_desktop.py"), envPython, "-m", "minni_code"]);
  check(terminal.status === 0, "the installed terminal has no feature of MinniCode Desktop", terminal.stdout.slice(-2500) + terminal.stderr.slice(-500));
}

fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5 });
console.log(failures === 0 ? "\nPASS" : `\nFAIL: ${failures} check(s)`);
process.exit(failures === 0 ? 0 : 1);
