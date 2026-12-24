"""The terminal stopped from outside, off Windows: `kill`, or its window closed.

Each command runs in its own session (tools/shell.py), so neither reaches it: a SIGTERM ended
MinniCode and left its command running. The signal becomes
SystemExit, so everything on the way out still runs (the command and `claude` are killed, the
background programs stopped). If that takes longer than DEADLINE_S, something is stuck or
swallowed it: what MinniCode started is killed and the process ends. `minnicode serve` has its
own guard (serve.posix_guard) and does not use this."""

import os
import signal
import sys
import threading
import time

DEADLINE_S = 5.0


def _stop(signum, _frame) -> None:
    from minni_code.tools import shell

    def deadline():
        time.sleep(DEADLINE_S)
        shell.kill_all_groups()
        os._exit(128 + signum)

    threading.Thread(target=deadline, name="stop-deadline", daemon=True).start()
    raise SystemExit(128 + signum)


def install() -> bool:
    """Main thread only. False on Windows. A hangup the caller chose to ignore (nohup) stays
    ignored."""
    if sys.platform == "win32":
        return False
    import atexit

    from minni_code.tools import shell

    for signum in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(signum) == signal.SIG_DFL:
            signal.signal(signum, _stop)
    atexit.register(shell.stop_all_background)
    return True
