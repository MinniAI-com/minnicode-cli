"""How long a test waits for something that should happen: a thread to end, an event to arrive. A
passing wait returns as soon as it happens, so a long limit costs nothing; it only stops a slow
machine from failing a correct test. With every core busy, the old 5 to 30 second limits failed a
different test on each run.

A wait that must NOT happen (`assert not done.wait(0.2)`) keeps its own short limit."""

DONE_S = 120.0
