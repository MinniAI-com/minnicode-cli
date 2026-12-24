"""A stand-in local model server for checking MinniCode's local-model path without a GPU.

    python tests/integration/fake_local_server.py PORT [--context N]

Listens on 127.0.0.1:PORT with an OpenAI-compatible API: GET /v1/models lists one model,
`fake-coder`; POST /v1/chat/completions streams "Hello from the local model." and prints one
JSON line per request (path, Authorization header, model, approximate prompt tokens).

With `--context N` it also acts like Ollama: GET /api/ps reports the model loaded with N tokens
of context, and the reply says it read at most N tokens. Without it, /api/ps is 404, like
LM Studio or llama.cpp. Standard library only; stop it with Ctrl+C.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(sys.argv[1])
CONTEXT = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[2] == "--context" else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/ps":
            if CONTEXT is None:
                self._json(404, {"error": "not found"})
            else:
                self._json(200, {"models": [{"name": "fake-coder", "context_length": CONTEXT}]})
        elif self.path == "/v1/models":
            self._json(200, {"data": [{"id": "fake-coder"}]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        request = json.loads(raw)
        size = len(raw) // 4
        seen = {
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "model": request.get("model"),
            "est_tokens": size,
        }
        print(json.dumps(seen), flush=True)
        if request.get("model") != "fake-coder":
            self._json(404, {"error": {"message": f"model '{request.get('model')}' not found"}})
            return
        read = min(size, CONTEXT) if CONTEXT else size
        chunks = [
            {"choices": [{"delta": {"content": "Hello from the local model."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": read, "completion_tokens": 6}},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
