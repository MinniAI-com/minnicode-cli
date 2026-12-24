"""No module is imported for the first time after `minnicode update` swaps the exe.

PyInstaller reads a frozen program's modules from its own exe, by path. After the swap that
path holds the new release, so a module first imported then is read at the old archive's
offsets from the new file: "Error -3 while decompressing data: incorrect header check", and
the update rolls back. 0.15.0 and 0.15.2 could not update themselves this way:
`tools.shell.child_env` imported `minni_code.safety.child_rules` lazily, first called by the check
that the new exe starts.

The run happens in a fresh interpreter that imports what the exe imports at startup, so
modules other tests already loaded cannot hide a lazy import.
"""

import json
import os
import subprocess
import sys
import textwrap

SCRIPT = textwrap.dedent(r"""
    import hashlib, io, json, subprocess, sys, zipfile
    from pathlib import Path

    import httpx

    import minni_code.__main__  # noqa: F401  what the exe loads before any command runs
    from minni_code.install import selfmanage

    work = Path(sys.argv[1])
    install = work / "install"
    (install / "Desktop").mkdir(parents=True)
    (install / "Desktop" / "MinniCode Desktop.exe").write_bytes(b"old app")
    exe = install / "MinniCode.exe"
    exe.write_bytes(b"old exe")

    version = "99.0.0"
    new_exe = b"new exe"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("MinniCode Desktop.exe", b"new app")
    desktop_zip = buf.getvalue()

    def sha(data):
        return hashlib.sha256(data).hexdigest() + "  file\n"

    def handler(request):
        path = request.url.path
        if path.endswith("/install/minnicode/version"):
            return httpx.Response(200, json={"tag": f"minnicode-v{version}"})
        bodies = {
            "/MinniCode.exe.sha256": sha(new_exe).encode(),
            "/MinniCode.exe": new_exe,
            "/MinniCode-Desktop.zip.sha256": sha(desktop_zip).encode(),
            "/MinniCode-Desktop.zip": desktop_zip,
        }
        for end, body in bodies.items():
            if path.endswith(end):
                return httpx.Response(200, content=body)
        return httpx.Response(404)

    http = httpx.Client(transport=httpx.MockTransport(handler))

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=f"MinniCode {version}\n", stderr="")

    subprocess.run = fake_run  # the probe's child: the new "exe" here is not a program
    selfmanage.set_setup_version = lambda v: False  # never the real Apps & features entry

    seen = {}

    def probe(path):
        # The first thing after part.rename(exe): from here on nothing may be imported.
        seen["at_swap"] = set(sys.modules)
        return selfmanage.probe_version(path)

    said = []
    code = selfmanage.update(
        kind="exe", http=http, executable=exe, out=said.append, probe=probe, desktop="swap"
    )
    builtin = set(sys.builtin_module_names)
    late = sorted(m for m in set(sys.modules) - seen.get("at_swap", set()) if m not in builtin)
    print(json.dumps({
        "code": code,
        "said": said,
        "late": late,
        "swapped": "at_swap" in seen,
        "exe": exe.read_bytes().decode(),
        "app": (install / "Desktop" / "MinniCode Desktop.exe").read_bytes().decode(),
    }))
    """)


def test_update_imports_nothing_after_the_swap(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("MINNI")}
    env["MINNI_CODE_HOME"] = str(tmp_path / "home")
    env["MINNI_CODE_TOKEN_STORE"] = "file"
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(tmp_path)],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["swapped"], result["said"]
    assert result["code"] == 0, result["said"]
    assert result["exe"] == "new exe" and result["app"] == "new app", result["said"]
    assert result["late"] == [], (
        "imported for the first time after the exe swap (a frozen exe would read them from "
        f"the new release and roll back): {result['late']}"
    )
