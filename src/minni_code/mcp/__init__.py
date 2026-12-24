"""The MCP client: servers the user connected, started only when a task
needs them. `client.py` speaks JSON-RPC, `stdio.py` carries it to a program MinniCode starts,
`servers.py` holds the configuration, the lifecycle and the saved tool lists."""
