"""Windows only: end a session with a program in the background, again and again, and when a
delete of its output file is refused, name the process that holds the file at that moment.

    python probe/who_holds_it.py ROUNDS WORKERS [BURNERS]

Every row is printed as it happens. A worker that is silent prints where each of its threads
is every 30 s, and a worker that is not done in LIMIT_S is stopped and named. BURNERS is how many
processes keep the CPU busy meanwhile.
"""

import collections
import ctypes
import faulthandler
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes as w

LIMIT_S = 360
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


k32.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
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


def born(pid):
    """When a process started, or None. A parent that ended leaves its pid to be used again, so
    a "child" older than its parent is not one."""
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    times = [w.FILETIME() for _ in range(4)]
    ok = k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])
    k32.CloseHandle(handle)
    return (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) if ok else None


def tree(root):
    """([(pid, name with its place in the tree)], reused pids): the shell first, then what it
    started. The second list is what taskkill /T could mistake for a child by its parent pid."""
    every = processes()
    out, todo, seen, reused = [], [(root, 0)], {root}, []
    while todo:
        pid, depth = todo.pop(0)
        if pid not in every:
            continue
        out.append((pid, f"{every[pid][1]} (level {depth})"))
        mine = born(pid)
        for p, (parent, exe) in every.items():
            if parent != pid or p in seen:
                continue
            seen.add(p)
            theirs = born(p)
            if mine and theirs and theirs < mine:
                reused.append(exe)
            else:
                todo.append((p, depth + 1))
    return out, reused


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
    family, reused = tree(pid)
    handles = {p: k32.OpenProcess(0x00100000, False, p) for p, _ in family}
    names = dict(family)
    row = {"tree": [n for _, n in family], "reused": reused, "refused": []}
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
            faulthandler.dump_traceback_later(30, repeat=True)
            row = one(shell, folder)
            faulthandler.cancel_dump_traceback_later()
            print(json.dumps(row), flush=True)


def main():
    rounds, workers = int(sys.argv[1]), int(sys.argv[2])
    burners = [
        subprocess.Popen([sys.executable, "-c", "while True: pass"])
        for _ in range(int(sys.argv[3]) if len(sys.argv) > 3 else 0)
    ]
    kids = [
        subprocess.Popen(
            [sys.executable, "-u", __file__, "worker", str(rounds)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for _ in range(workers)
    ]
    rows, began = [], time.monotonic()

    def follow(n, kid):
        for line in kid.stdout:
            print(f"{time.monotonic() - began:6.1f}s worker {n}: {line.rstrip()}", flush=True)
            if line.startswith("{"):
                rows.append(json.loads(line))

    threads = [threading.Thread(target=follow, args=pair, daemon=True) for pair in enumerate(kids)]
    for thread in threads:
        thread.start()
    for n, kid in enumerate(kids):
        try:
            code = kid.wait(max(1, LIMIT_S - (time.monotonic() - began)))
            if code:
                print(f"worker {n} ended with code {code}")
        except subprocess.TimeoutExpired:
            print(f"worker {n} NOT DONE after {LIMIT_S} s")
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(kid.pid)], capture_output=True)
    for thread in threads:
        thread.join(5)
    for burner in burners:  # the venv's python.exe starts the real one
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(burner.pid)], capture_output=True)
    print("=" * 30, "RESULT", "=" * 30)
    if not rows:
        sys.exit("no session ended")
    refused = [r for r in rows if r["refused"]]
    left = [r for r in rows if r["left"]]
    print(f"{len(rows)} session ends, {workers} at once, {len(burners)} CPU burners")
    print(f"delete refused at least once: {len(refused)}; file left behind: {len(left)}")
    stops = sorted(r["stop_ms"] for r in rows)
    print(f"stop took: median {stops[len(stops) // 2]} ms, longest {stops[-1]} ms")
    print("trees:", collections.Counter(" > ".join(r["tree"]) for r in rows).most_common(4))
    print("a reused parent pid in the tree:", sum(bool(r["reused"]) for r in rows))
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
    if sys.argv[1] == "worker":
        worker(int(sys.argv[2]))
    else:
        main()
        sys.stdout.flush()
        os._exit(0)
