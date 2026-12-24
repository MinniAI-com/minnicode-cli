"""How long a test waits for something that should happen: a fleet to finish, a thread to end, an
event to arrive. A passing wait returns as soon as it happens, so a long limit costs nothing; it
only stops a slow machine from failing a correct test. Under release.py's load (the exe built
beside `pytest -n auto`, every core busy) fleets took longer than the old 5 to 30 second limits,
and a different fleet test failed on each run.

A wait that must NOT happen (`assert not fleet.wait(0.2)`) keeps its own short limit."""

DONE_S = 120.0
