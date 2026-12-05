"""Fake Ollama for tests: /api/tags, /api/show, /api/embed, /api/chat (streaming and JSON mode)."""
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LAST = {}     # last chat request, for assertions
EMBED = {"inputs": []}     # texts of the last embed request


def vec(t):
    v = [0.0] * 64
    for w in t.lower().split():
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
    return v


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, o):
        b = json.dumps(o).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/tags":
            self._json({"models": [{"name": "llama3.1:8b", "digest": "a", "size": 4700000000},
                                   {"name": "nomic-embed-text:latest", "digest": "b", "size": 270000000}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            self._json({"capabilities": ["embedding"] if "embed" in body["model"] else ["completion"]})
        elif self.path == "/api/embed":
            EMBED["inputs"] = body["input"]
            self._json({"embeddings": [vec(t) for t in body["input"]]})
        elif self.path == "/api/chat":
            LAST.clear()
            LAST.update(body)
            fmt = body.get("format")
            if isinstance(fmt, dict) and "entities" in fmt.get("properties", {}):      # anonymise: find identifiers
                text = body["messages"][-1]["content"]
                known = [("Sarah Jones", "PERSON"), ("Sarah", "PERSON"), ("Acme Ltd", "ORG"), ("Leeds", "PLACE")]
                ents = [{"text": t, "type": k} for t, k in known if t in text]
                ents += [{"text": "Zanzibar", "type": "PLACE"}, {"text": "Interviewer", "type": "PERSON"}]     # invented / generic: must be dropped
                return self._json({"message": {"content": json.dumps({"entities": ents})}})
            if body.get("format"):
                return self._json({"message": {"content": json.dumps(
                    {"question": "Does X affect Y?", "method": "Survey", "sample": "n=120", "findings": "Yes",
                     "limitations": "Small sample", "relevance": "Relevant"})}})
            if body.get("stream") is False:
                return self._json({"message": {"content": "ready"}})
            reply = "Direct answer from the sources [S1]. More detail."
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            for w in reply.split(" "):
                self.wfile.write((json.dumps({"message": {"content": w + " "}, "done": False}) + "\n").encode())
            self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())


def serve(port=11555):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
