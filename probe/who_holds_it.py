"""Windows only: end a session with a program in the background, again and again, and when a
delete of its output file is refused, name the process that holds the file at that moment.

    python probe/who_holds_it.py ROUNDS WORKERS
"""

import collections
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes as w

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
k32.CreateToolhelp32Snapshot.restype = w.HANDLE
k32.OpenProcess.restype = w.HANDLE
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k32.CloseHandle.argtypes = [w.HANDLE]
k32.CreateFileW.restype = w.HANDLE
k32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]


class ENTRY(ctypes.Structure):
    _fields_ = [
        ("dwSize", w.DWORD),
        ("cntUsage", w.DWORD),
        ("pid", w.DWORD),
        ("heap", ctypes.c_void_p),
        ("module", w.DWORD),
        ("threads", w.DWORD),
        ("parent", w.DWORD),
        ("pri", w.LONG),
        ("flags", w.DWORD),
        ("exe", w.WCHAR * 260),
    ]


k32.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(ENTRY)]
k32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(ENTRY)]


def processes():
    """{pid: (parent, exe)} now."""
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    entry, found = ENTRY(), {}
    entry.dwSize = ctypes.sizeof(ENTRY)
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        found[entry.pid] = (entry.parent, entry.exe)
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return found


def tree(root):
    """[(pid, name with its place in the tree)]: the shell first, then what it started."""
    every = processes()
    out, todo = [], [(root, 0)]
    while todo:
        pid, depth = todo.pop(0)
        if pid in every:
            out.append((pid, f"{every[pid][1]} (level {depth})"))
        todo += [(p, depth + 1) for p, (parent, _) in every.items() if parent == pid]
    return out


def holders(path):
    """The pids with this file open (FileProcessIdsUsingFileInformation)."""
    handle = k32.CreateFileW(path, 0x80, 7, None, 3, 0, None)  # attributes only, share all
    if handle in (None, w.HANDLE(-1).value):
        return f"could not open: {ctypes.get_last_error()}"
    status_block = (ctypes.c_void_p * 2)()
    buf = (ctypes.c_size_t * 256)()
    status = ntdll.NtQueryInformationFile(
        w.HANDLE(handle), status_block, buf, ctypes.sizeof(buf), 47
    )
    k32.CloseHandle(handle)
    if status:
        return f"status {status & 0xFFFFFFFF:#x}"
    count = ctypes.cast(buf, ctypes.POINTER(w.ULONG))[0]
    return [buf[1 + i] for i in range(count)]


def one(shell, folder):
    out = shell.run_shell(folder, f'"{sys.executable}" game.py', background=True)
    pid = int(re.search(r"pid (\d+)", out).group(1))
    path = shell._LOGS[pid]["path"]
    family = tree(pid)
    handles = {p: k32.OpenProcess(0x00100000, False, p) for p, _ in family}
    names = dict(family)
    row = {"tree": [n for _, n in family], "refused": []}
    real_remove, real_run = os.remove, subprocess.run

    def run(*args, **kwargs):
        began = time.perf_counter()
        try:
            done = real_run(*args, **kwargs)
        except BaseException as e:
            row["taskkill"] = repr(e)
            raise
        row["taskkill"] = done.returncode
        row["taskkill_ms"] = round((time.perf_counter() - began) * 1000)
        return done

    def remove(name, *args, **kwargs):
        try:
            return real_remove(name, *args, **kwargs)
        except PermissionError as e:
            held = holders(name)
            # 0x102: not ended yet. The handles were opened before the stop.
            running = [names[p] for p, h in handles.items() if k32.WaitForSingleObject(h, 0) == 258]
            if isinstance(held, list):
                every = processes()
                held = [names.get(p) or f"OTHER {every.get(p, (0, '?'))[1]}" for p in held]
            row["refused"].append({"winerror": e.winerror, "held_by": held, "not_ended": running})
            raise

    os.remove, subprocess.run = remove, run
    began = time.perf_counter()
    try:
        shell.stop_all_background()
    finally:
        os.remove, subprocess.run = real_remove, real_run
    row["stop_ms"] = round((time.perf_counter() - began) * 1000)
    row["left"] = os.path.exists(path)
    if row["left"]:
        began = time.perf_counter()
        while time.perf_counter() - began < 30:
            try:
                real_remove(path)
                break
            except PermissionError:
                time.sleep(0.001)
        row["free_after_ms"] = round((time.perf_counter() - began) * 1000, 1)
    for handle in handles.values():
        k32.CloseHandle(handle)
    return row


def worker(rounds):
    from minni_code.tools import shell

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        logs = os.path.join(folder, "logs")
        os.makedirs(logs)
        shell._log_dir = lambda: logs
        with open(os.path.join(folder, "game.py"), "w", encoding="utf-8") as f:
            f.write("import time\nprint('hi')\ntime.sleep(60)\n")
        for _ in range(rounds):
            print(json.dumps(one(shell, folder)), flush=True)


def main():
    rounds, workers = int(sys.argv[1]), int(sys.argv[2])
    kids = [
        subprocess.Popen(
            [sys.executable, __file__, "worker", str(rounds)], stdout=subprocess.PIPE, text=True
        )
        for _ in range(workers)
    ]
    rows = [json.loads(line) for kid in kids for line in kid.communicate()[0].splitlines()]
    refused = [r for r in rows if r["refused"]]
    left = [r for r in rows if r["left"]]
    print(f"{len(rows)} session ends, {workers} at once")
    print(f"delete refused at least once: {len(refused)}; file left behind: {len(left)}")
    stops = sorted(r["stop_ms"] for r in rows)
    print(f"stop took: median {stops[len(stops) // 2]} ms, longest {stops[-1]} ms")
    print("trees:", collections.Counter(" > ".join(r["tree"]) for r in rows).most_common(4))
    print("taskkill:", collections.Counter(str(r.get("taskkill")) for r in rows))
    first = [r["refused"][0] for r in refused]
    print("first refusal, winerror:", collections.Counter(f["winerror"] for f in first))
    print("first refusal, held by:", collections.Counter(str(f["held_by"]) for f in first))
    print("first refusal, not ended:", collections.Counter(str(f["not_ended"]) for f in first))
    if left:
        waits = sorted(r["free_after_ms"] for r in left)
        print(f"free after: median {waits[len(waits) // 2]} ms, longest {waits[-1]} ms")
    for r in (left or refused)[:8]:
        print(json.dumps(r))


if __name__ == "__main__":
    worker(int(sys.argv[2])) if sys.argv[1] == "worker" else main()
