"""Minimal Ollama client (stdlib only). All traffic goes to the configured local endpoint."""
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import db
from .netguard import is_loopback_host


class LLMError(RuntimeError):
    pass


# No proxies (HTTP_PROXY could route traffic off-machine) and no redirects (could bounce to another host).
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def validate_url(url):
    """Ollama must run on this machine. Returns the cleaned URL or raises LLMError."""
    url = (url or "").strip().rstrip("/")
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise LLMError("Ollama URL must look like http://127.0.0.1:11434")
    if not is_loopback_host(u.hostname):
        raise LLMError("Ollama must run on this computer (127.0.0.1 / localhost). Remote hosts are not allowed.")
    return url


def _base():
    return validate_url(db.get_settings().get("ollama_url", "http://127.0.0.1:11434"))


def _post(path, payload, timeout=600, stream=False):
    req = urllib.request.Request(_base() + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        resp = _OPENER.open(req, timeout=timeout)
        return resp if stream else json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise LLMError(f"Ollama returned {e.code}: {e.read().decode(errors='replace')[:300]}") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise LLMError(f"Cannot reach Ollama at {_base()} ({e}). Is Ollama running?") from e


_CAPS = {}


def _capabilities(name, digest):
    hit = _CAPS.get(name)
    if hit and hit[0] == digest:
        return hit[1]
    try:
        caps = _post("/api/show", {"model": name}, timeout=5).get("capabilities") or []
    except Exception:
        caps = []
    _CAPS[name] = (digest, caps)
    return caps


def list_models():
    with _OPENER.open(_base() + "/api/tags", timeout=3) as r:
        raw = json.loads(r.read()).get("models", [])
    out = []
    for m in raw:
        caps = _capabilities(m["name"], m.get("digest", ""))
        embed = "embedding" in caps or "embed" in m["name"].lower()
        out.append({"name": m["name"], "kind": "embed" if embed else "chat",
                    "thinking": "thinking" in caps, "size_gb": round(m.get("size", 0) / 1e9, 1)})
    return sorted(out, key=lambda x: x["name"])


def status():
    try:
        det = list_models()
        s = db.get_settings()
        names = [m["name"] for m in det]
        has = lambda n: any(x == n or x.split(":")[0] == n.split(":")[0] and ":" not in n for x in names)
        return {"ok": True, "models": names, "details": det,
                "chat_ready": has(s["chat_model"]), "embed_ready": has(s["embed_model"])}
    except Exception as e:
        return {"ok": False, "models": [], "details": [], "chat_ready": False, "embed_ready": False, "error": str(e)}


def embed(texts, model=None):
    model = model or db.get_settings()["embed_model"]
    out = []
    for i in range(0, len(texts), 32):
        batch = texts[i:i + 32]
        try:
            out += _post("/api/embed", {"model": model, "input": batch}, timeout=300)["embeddings"]
        except LLMError as e:
            if "404" not in str(e):
                raise
            for t in batch:      # older Ollama versions
                out.append(_post("/api/embeddings", {"model": model, "prompt": t}, timeout=120)["embedding"])
    return out


def _payload(messages, model, temperature, stream, json_mode=False):
    s = db.get_settings()
    name = model or s["chat_model"]
    p = {"model": name, "messages": messages, "stream": stream,
         "options": {"temperature": float(temperature if temperature is not None else s.get("temperature", 0.2)),
                     "num_ctx": int(s.get("num_ctx") or 8192), "num_predict": 4096}}
    if json_mode:
        p["format"] = "json"
    try:   # reasoning models "think" by default, which burns the token budget; honour the setting
        if any(m["name"] == name and m["thinking"] for m in list_models()):
            p["think"] = s.get("thinking", "off") == "on"
    except Exception:
        pass
    return p


def chat_stream(messages, model=None, temperature=None):
    """Yield text pieces as the model produces them."""
    with _post("/api/chat", _payload(messages, model, temperature, True), stream=True) as resp:
        for line in resp:
            if not line.strip():
                continue
            msg = json.loads(line)
            if msg.get("error"):
                raise LLMError(msg["error"])
            piece = msg.get("message", {}).get("content", "")
            if piece:
                yield piece
            if msg.get("done"):
                break


def chat_json(messages, model=None):
    """One non-streamed call that must return a JSON object. Returns a dict (empty if unparseable)."""
    res = _post("/api/chat", _payload(messages, model, 0.0, False, json_mode=True), timeout=600)
    txt = (res.get("message") or {}).get("content", "")
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}
