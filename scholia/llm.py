"""Minimal Ollama client (stdlib only). All traffic goes to the configured local endpoint."""
import json
import time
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


def _thinking(name):
    hit = _CAPS.get(name)
    caps = hit[1] if hit else _capabilities(name, "")
    return "thinking" in caps


def list_models():
    with _OPENER.open(_base() + "/api/tags", timeout=3) as r:
        raw = json.loads(r.read()).get("models", [])
    out = []
    for m in raw:
        caps = _capabilities(m["name"], m.get("digest", ""))
        embed_ = "embedding" in caps or "embed" in m["name"].lower()
        out.append({"name": m["name"], "kind": "embed" if embed_ else "chat",
                    "thinking": "thinking" in caps, "size_gb": round(m.get("size", 0) / 1e9, 1)})
    return sorted(out, key=lambda x: x["name"])


# ---------------------------------------------------------------- model choice
# Preferred models, best first. They are only used to suggest a model or to fill in a missing factory default;
# a model you chose yourself is never replaced.
PREFERRED_CHAT = ["gemma4:12b", "qwen3.5:9b", "qwen3:14b", "qwen3:8b", "llama3.1:8b", "llama3.2:3b"]
PREFERRED_EMBED = ["qwen3-embedding", "nomic-embed-text"]


def _matches(installed, wanted):
    """'nomic-embed-text' matches 'nomic-embed-text:latest'; 'llama3.1:8b' matches only that tag."""
    return installed == wanted or (":" not in wanted and installed.split(":")[0] == wanted)


def has_model(names, wanted):
    return any(_matches(n, wanted) for n in names)


def pick(names, preferred):
    for w in preferred:
        for n in names:
            if _matches(n, w):
                return n
    return None


def adopt_defaults(det):
    """If the factory-default model is not installed but a good one is, switch to it. Returns True if changed."""
    s = db.get_settings()
    chats = [m["name"] for m in det if m["kind"] == "chat"]
    embeds = [m["name"] for m in det if m["kind"] == "embed"]
    changed = False
    if s["chat_model"] == db.DEFAULT_SETTINGS["chat_model"] and not has_model(chats, s["chat_model"]):
        best = pick(chats, PREFERRED_CHAT)
        if best:
            db.set_setting("chat_model", best)
            changed = True
    if s["embed_model"] == db.DEFAULT_SETTINGS["embed_model"] and not has_model(embeds, s["embed_model"]):
        best = pick(embeds, PREFERRED_EMBED) or (embeds[0] if embeds else None)
        if best:
            db.set_setting("embed_model", best)
            changed = True
    return changed


def status():
    try:
        det = list_models()
        adopt_defaults(det)
        s = db.get_settings()
        names = [m["name"] for m in det]
        chats = [m["name"] for m in det if m["kind"] == "chat"]
        return {"ok": True, "models": names, "details": det,
                "chat_ready": has_model(names, s["chat_model"]), "embed_ready": has_model(names, s["embed_model"]),
                "suggested_chat": pick(chats, PREFERRED_CHAT)}
    except Exception as e:
        return {"ok": False, "models": [], "details": [], "chat_ready": False, "embed_ready": False,
                "suggested_chat": None, "error": str(e)}


# ---------------------------------------------------------------- embeddings
def _prefixes(model):
    """Some embedding models are trained with task prefixes and retrieve noticeably worse without them."""
    m = (model or "").lower()
    if "nomic-embed" in m:
        return {"document": "search_document: ", "query": "search_query: "}
    if "qwen3-embedding" in m:
        return {"document": "", "query": "Instruct: Given a research question, retrieve passages from academic "
                                         "sources that answer it\nQuery: "}
    return None


def embed_tag(model):
    """Stored with each index. A different tag means the index was built differently and is stale."""
    return f"{model}#p1" if _prefixes(model) else model


def embed(texts, model=None, kind="document"):
    model = model or db.get_settings()["embed_model"]
    pre = (_prefixes(model) or {}).get(kind, "")
    texts = [pre + t for t in texts]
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


# ---------------------------------------------------------------- chat
def _payload(messages, model, temperature, stream, json_format=None, think=None):
    """think: True/False from the caller's mode; the 'thinking' setting is off | on | auto (auto = mode decides)."""
    s = db.get_settings()
    name = model or s["chat_model"]
    p = {"model": name, "messages": messages, "stream": stream,
         "options": {"temperature": float(temperature if temperature is not None else s.get("temperature", 0.2)),
                     "num_ctx": int(s.get("num_ctx") or 8192), "num_predict": 4096}}
    if json_format:
        p["format"] = json_format
    try:   # reasoning models "think" by default, which burns the token budget; control it explicitly
        if _thinking(name):
            setting = s.get("thinking", "off")
            p["think"] = True if setting == "on" else (bool(think) if setting == "auto" else False)
    except Exception:
        pass
    return p


def chat_stream(messages, model=None, temperature=None, think=None):
    """Yield text pieces as the model produces them."""
    with _post("/api/chat", _payload(messages, model, temperature, True, think=think), stream=True) as resp:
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


def chat_json(messages, model=None, schema=None):
    """One non-streamed call that must return a JSON object. Returns a dict (empty if unparseable).
    A JSON schema constrains the output to the expected keys."""
    res = _post("/api/chat", _payload(messages, model, 0.0, False, json_format=schema or "json", think=False), timeout=600)
    txt = (res.get("message") or {}).get("content", "")
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}


def ping(model=None):
    """Tiny round trip for the Settings 'Test model' button. Returns (seconds, reply)."""
    t0 = time.time()
    p = _payload([{"role": "user", "content": "Reply with the single word: ready"}], model, 0.0, False, think=False)
    p["options"]["num_predict"] = 24
    res = _post("/api/chat", p, timeout=180)
    return round(time.time() - t0, 1), ((res.get("message") or {}).get("content") or "").strip()[:80]
