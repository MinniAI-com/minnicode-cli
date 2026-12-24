"""The terminal window run_shell's `window` opens. Runs one command in this console so the
person watches it, and copies everything it prints to MinniCode's log for read_output. When the
command ends, its exit code goes beside the log (`<log>.exit`, read_output's "ended") and the
window stays open a while so the last lines can be read.

    python -m minni_code.tools.tee_window <log> <command>
"""

import os
import subprocess
import sys
import time

# How long the window stays open after the program ends, so its last lines can be read.
LINGER_S = 60


def exit_path(log: str) -> str:
    return log + ".exit"


def _title(command: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW(f"MinniCode: {command}"[:200])
        except (AttributeError, OSError):
            pass


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        sys.stderr.write("usage: python -m minni_code.tools.tee_window <log> <command>\n")
        return 2
    log_path, command = argv
    _title(command)
    out = sys.stdout.buffer
    out.write(f"MinniCode runs: {command}\n\n".encode("utf-8", "replace"))
    out.flush()
    with open(log_path, "ab") as log:
        try:
            # stdin stays this console's, so the person can type into a program that asks.
            proc = subprocess.Popen(
                command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
        except OSError as e:
            message = f"Could not start the command: {e}\n".encode("utf-8", "replace")
            out.write(message)
            log.write(message)
            code = 1
        else:
            while True:
                chunk = proc.stdout.read1(4096)
                if not chunk:
                    break
                out.write(chunk)
                out.flush()
                log.write(chunk)
                log.flush()
            code = proc.wait()
    with open(exit_path(log_path), "w", encoding="utf-8") as f:
        f.write(str(code))
    if not os.environ.get("MINNICODE_NO_NOTICES"):
        out.write(
            f"\nMinniCode: the program ended (exit code {code}). This window closes in "
            f"{LINGER_S} s.\n".encode("utf-8")
        )
        out.flush()
        try:
            time.sleep(LINGER_S)
        except KeyboardInterrupt:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
