"""Scholia: a local academic research assistant (FastAPI)."""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from fastapi.templating import Jinja2Templates

from . import netguard

netguard.install()   # this process may only talk to localhost

from . import anonymise, citations, db, history, levels, library, llm, prompts, verify  # noqa: E402

BASE = Path(__file__).parent
MAX_UPLOAD_MB = int(os.environ.get("SCHOLIA_MAX_UPLOAD_MB", "100"))
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}     # fixed: no remote access
STATUSES = ["To do", "In progress", "Done", "Blocked"]
THEMES = {"auto": "Match my system", "light": "Light", "dark": "Dark", "sepia": "Sepia", "ocean": "Ocean"}
TEXT_SIZES = {"small": "Small", "medium": "Medium", "large": "Large"}


class NeedProject(Exception):
    pass


@asynccontextmanager
async def lifespan(_app):
    db.init()
    yield


app = FastAPI(title="Scholia", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
tpl = Jinja2Templates(directory=BASE / "templates")


@app.exception_handler(NeedProject)
async def _need_project(_r, _e):
    return RedirectResponse("/", status_code=303)


@app.middleware("http")
async def guard(request: Request, call_next):
    host_hdr = (request.headers.get("host") or "").lower()
    host = host_hdr.rsplit(":", 1)[0] if not host_hdr.endswith("]") else host_hdr
    if host not in ALLOWED_HOSTS:                     # DNS-rebinding protection
        return JSONResponse({"detail": "Host not allowed"}, status_code=400)
    if request.method not in ("GET", "HEAD", "OPTIONS"):   # CSRF: only this exact origin may write
        fetch_site = request.headers.get("sec-fetch-site")
        origin = request.headers.get("origin") or request.headers.get("referer") or ""
        if fetch_site:
            blocked = fetch_site not in ("same-origin", "none")
        elif origin:
            blocked = re.sub(r"^https?://", "", origin).split("/")[0].lower() != host_hdr
        else:
            blocked = False
        if blocked:
            return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                               "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                                               "base-uri 'none'; form-action 'self'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
    return resp


# ---------------------------------------------------------------- helpers
def project(required=True):
    s = db.get_settings()
    p = None
    if s.get("active_project", "").isdigit():
        p = db.q("SELECT * FROM projects WHERE id=?", (int(s["active_project"]),), one=True)
    if not p:
        p = db.q("SELECT * FROM projects ORDER BY id LIMIT 1", one=True)
        if p:
            db.set_setting("active_project", str(p["id"]))
    if required and not p:
        raise NeedProject()
    return p


def page(request, name, **ctx):
    p = project(required=False)
    ctx.setdefault("settings", db.get_settings())
    ctx.update(project=p, projects=db.q("SELECT id, name FROM projects ORDER BY name"), levels=levels.LEVELS,
               level_order=levels.ORDER, styles=citations.STYLES, themes=THEMES, text_sizes=TEXT_SIZES, active=name.split(".")[0],
               level=levels.get(p["level"]) if p else None)
    return tpl.TemplateResponse(request, name, ctx)


def redirect(url):
    return RedirectResponse(url, status_code=303)


async def save_upload(up: UploadFile):
    ext = Path(up.filename or "").suffix.lower()
    if ext not in library.ALLOWED:
        raise HTTPException(400, f"File type {ext or '(none)'} not supported. Use: {', '.join(sorted(library.ALLOWED))}")
    dest = db.UPLOADS / f"{uuid.uuid4().hex}{ext}"      # never trust the client filename on disk
    h, size = hashlib.sha256(), 0
    with open(dest, "wb") as f:
        while chunk := await up.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                f.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"File exceeds {MAX_UPLOAD_MB} MB")
            h.update(chunk)
            f.write(chunk)
    return dest, h.hexdigest()


def ndjson(gen):
    def wrap():
        try:
            for ev in gen:
                yield json.dumps(ev) + "\n"
        except llm.LLMError as e:
            yield json.dumps({"type": "error", "message": str(e)}) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "message": f"Unexpected error: {e!r}"}) + "\n"
    return StreamingResponse(wrap(), media_type="application/x-ndjson")


def own_doc(doc_id, p):
    d = db.q("SELECT * FROM documents WHERE id=? AND project_id=?", (doc_id, p["id"]), one=True)
    if not d:
        raise HTTPException(404)
    return d


def cite_style(p):
    return p["style"] if p["style"] in citations.STYLES else "apa"


# ---------------------------------------------------------------- home / projects
@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    p = project(required=False)
    stats = ms = notes = None
    if p:
        stats = {"sources": db.q("SELECT COUNT(*) n FROM documents WHERE project_id=?", (p["id"],), one=True)["n"],
                 "notes": db.q("SELECT COUNT(*) n FROM notes WHERE project_id=?", (p["id"],), one=True)["n"]}
        ms = db.q("SELECT * FROM milestones WHERE project_id=? ORDER BY position, id", (p["id"],))
        stats["done"] = sum(1 for m in ms if m["status"] == "Done")
        stats["total"] = len(ms)
        notes = db.q("SELECT id, title, created FROM notes WHERE project_id=? ORDER BY id DESC LIMIT 4", (p["id"],))
    return page(request, "home.html", stats=stats, milestones=ms, recent_notes=notes, llm=llm.status(), modes=prompts.MODES,
                mode_order=prompts.MODE_ORDER)


def _project_fields(name, level, discipline, question, style):
    return ((name.strip() or "My research")[:120], level if level in levels.LEVELS else levels.DEFAULT_LEVEL,
            discipline.strip()[:120], question.strip()[:1000], style if style in citations.STYLES else "apa")


@app.post("/projects/new")
def project_new(name: str = Form(""), level: str = Form("phd"), discipline: str = Form(""),
                question: str = Form(""), style: str = Form("apa")):
    n, lv, di, qu, st = _project_fields(name, level, discipline, question, style)
    pid = db.x("INSERT INTO projects(name, level, discipline, question, style, created) VALUES (?,?,?,?,?,?)",
               (n, lv, di, qu, st, db.now()))
    for i, t in enumerate(levels.get(lv)["milestones"]):
        db.x("INSERT INTO milestones(project_id, title, position) VALUES (?,?,?)", (pid, t, i))
    db.set_setting("active_project", str(pid))
    return redirect("/")


@app.post("/projects/{pid}/update")
def project_update(pid: int, name: str = Form(""), level: str = Form("phd"), discipline: str = Form(""),
                   question: str = Form(""), style: str = Form("apa"), back: str = Form("/")):
    n, lv, di, qu, st = _project_fields(name, level, discipline, question, style)
    db.x("UPDATE projects SET name=?, level=?, discipline=?, question=?, style=? WHERE id=?", (n, lv, di, qu, st, pid))
    return redirect(back if back.startswith("/") and not back.startswith("//") else "/")


@app.post("/projects/{pid}/activate")
def project_activate(pid: int):
    if db.q("SELECT 1 FROM projects WHERE id=?", (pid,), one=True):
        db.set_setting("active_project", str(pid))
    return redirect("/")


@app.post("/projects/{pid}/delete")
def project_delete(pid: int):
    for d in db.q("SELECT stored_path FROM documents WHERE project_id=?", (pid,)):
        Path(d["stored_path"]).unlink(missing_ok=True)
    db.x("DELETE FROM projects WHERE id=?", (pid,))
    return redirect("/")


# ---------------------------------------------------------------- library
@app.get("/library", response_class=HTMLResponse)
def library_page(request: Request):
    p = project()
    docs = db.q("SELECT * FROM documents WHERE project_id=? ORDER BY id DESC", (p["id"],))
    for d in docs:
        d["missing"] = citations.completeness(d)
    return page(request, "library.html", docs=docs, status=llm.status(), accept=",".join(sorted(library.ALLOWED)))


async def ingest(files, p):
    """Save, read and index uploaded files into the project's library. One result per file; one bad file never
    stops the others. Each result: name, and either error, or id/title/dup/n_chunks/note."""
    out = []
    for up in files:
        name = Path(up.filename or "file").name[:200]
        try:
            dest, sha = await save_upload(up)
        except HTTPException as e:
            out.append({"name": name, "error": str(e.detail)})
            continue
        existing = db.q("SELECT id, title FROM documents WHERE project_id=? AND sha256=?", (p["id"], sha), one=True)
        if existing:
            dest.unlink(missing_ok=True)
            out.append({"name": name, "id": existing["id"], "title": existing["title"], "dup": True})
            continue
        try:
            pages = await run_in_threadpool(library.extract_pages, str(dest))
            meta = library.guess_metadata(str(dest), pages, name)
            did = db.x("INSERT INTO documents(project_id, title, authors, year, venue, doi, filename, stored_path, sha256, created) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (p["id"], meta["title"][:300], meta["authors"], meta["year"], meta["venue"], meta["doi"],
                        name, str(dest), sha, db.now()))
            n, note = await run_in_threadpool(library.index_document, did)
        except library.ExtractError as e:
            dest.unlink(missing_ok=True)
            out.append({"name": name, "error": str(e)})
            continue
        except Exception as e:
            dest.unlink(missing_ok=True)
            out.append({"name": name, "error": f"Could not read this file ({type(e).__name__})."})
            continue
        out.append({"name": name, "id": did, "title": meta["title"], "dup": False, "n_chunks": n, "note": note})
    return out


@app.post("/library/upload")
async def library_upload(files: list[UploadFile] = File(...)):
    p = project()
    res = await ingest(files, p)
    ok = [r for r in res if "id" in r and not r["dup"]]
    dup = sum(1 for r in res if r.get("dup"))
    if res and all("error" in r for r in res):
        raise HTTPException(400, res[0]["error"])
    errors = "; ".join(f"{r['name']}: {r['error']}" for r in res if "error" in r)
    if len(files) == 1 and ok:
        return redirect(f"/library/{ok[0]['id']}?new=1")
    q = "&".join(x for x in (f"dup={dup}" if dup else "", f"err={quote(errors[:300])}" if errors else "") if x)
    return redirect("/library" + (f"?{q}" if q else ""))


@app.post("/api/work/attach")
async def work_attach(files: list[UploadFile] = File(...)):
    """Files attached from the Workbench join the project library (so they can be cited and referenced)."""
    return {"files": await ingest(files[:12], project())}


@app.get("/library/{did}", response_class=HTMLResponse)
def library_doc(request: Request, did: int, new: int = 0):
    p = project()
    d = own_doc(did, p)
    st = cite_style(p)
    return page(request, "doc.html", d=d, is_new=bool(new), ref=citations.format_ref(d, st, 1),
                intext=citations.intext(d, st, 1), missing=citations.completeness(d))


@app.post("/library/{did}")
def library_doc_save(did: int, title: str = Form(""), authors: str = Form(""), year: str = Form(""), venue: str = Form(""),
                     kind: str = Form("article"), volume: str = Form(""), issue: str = Form(""), pages: str = Form(""),
                     doi: str = Form(""), url: str = Form("")):
    p = project()
    own_doc(did, p)
    db.x("UPDATE documents SET title=?, authors=?, year=?, venue=?, kind=?, volume=?, issue=?, pages=?, doi=?, url=? WHERE id=?",
         (title.strip()[:400], authors.strip(), year.strip()[:12], venue.strip()[:300],
          kind if kind in ("article", "book", "web") else "article", volume.strip()[:20], issue.strip()[:20],
          pages.strip()[:30], doi.strip()[:200], url.strip()[:500], did))
    return redirect(f"/library/{did}?saved=1")


@app.post("/library/{did}/reindex")
def library_reindex(did: int):
    own_doc(did, project())
    library.index_document(did)
    return redirect(f"/library/{did}")


@app.post("/library/{did}/delete")
def library_delete(did: int):
    d = own_doc(did, project())
    Path(d["stored_path"]).unlink(missing_ok=True)
    db.x("DELETE FROM documents WHERE id=?", (did,))
    return redirect("/library")


@app.get("/library/{did}/file")
def library_file(did: int):
    d = own_doc(did, project())
    return FileResponse(d["stored_path"], filename=d["filename"])


# ---------------------------------------------------------------- workbench
@app.get("/work", response_class=HTMLResponse)
def work_page(request: Request, mode: str = "ask", doc: int = 0, conv: int = 0):
    p = project()
    c = history.get(conv, p["id"]) if conv else None
    if c and c["mode"] in prompts.MODES:
        mode = c["mode"]
    docs = db.q("SELECT id, title, authors, year FROM documents WHERE project_id=? ORDER BY id DESC", (p["id"],))
    return page(request, "work.html", mode=mode if mode in prompts.MODES else "ask", modes=prompts.MODES,
                mode_order=prompts.MODE_ORDER, docs=docs, preselect=0 if c else doc, status=llm.status(), accept=",".join(sorted(library.ALLOWED)),
                conv=c, recent=[] if c else history.listing(p["id"], mode=mode, limit=5))


def _label(d, p):
    return citations.intext(d, cite_style(p) if cite_style(p) != "ieee" else "apa").strip("()")


@app.post("/api/work")
async def work(request: Request):
    p = project()
    b = await request.json()
    mode = b.get("mode")
    if mode not in prompts.MODES:
        raise HTTPException(400, "Unknown mode")
    m = prompts.MODES[mode]
    if m.get("kind") == "anonymise":
        raise HTTPException(400, "Use the Anonymise tool endpoints for this mode")
    text = str(b.get("input", "")).strip()[:12000]
    valid = {d["id"] for d in db.q("SELECT id FROM documents WHERE project_id=?", (p["id"],))}
    doc_ids = [int(i) for i in (b.get("doc_ids") or []) if str(i).isdigit() and int(i) in valid][:12]
    cid = b.get("conversation_id")
    conv = history.get(int(cid), p["id"]) if str(cid or "").isdigit() else None
    if conv and conv["mode"] != mode:
        conv = None

    def gen():
        llm.status()      # also swaps a missing factory-default model for an installed one before the first request
        sources, note, extra = [], "", ""
        if mode in ("ask", "explain", "chat", "rq", "writing") and not text:
            raise llm.LLMError("Type something first.")
        if m["needs"] == "docs" and not doc_ids:
            raise llm.LLMError("Select at least one source on the left.")
        if m["needs"] == "docs":
            query = (m.get("query", "") + " " + text).strip() if mode == "critique" else (text or p["question"] or p["name"])
            hits, note = library.search_per_doc(query, p["id"], doc_ids, max(2, min(m["k"], 12 // len(doc_ids))))
        elif m["needs"] == "library":
            hits, note = library.search(text, p["id"], k=m["k"], doc_ids=doc_ids or None)
        elif m["needs"] == "general" and doc_ids:      # general chat uses sources only if some were picked or attached
            hits, note = library.search(text, p["id"], k=m["k"], doc_ids=doc_ids)
        else:
            hits = []
        docs = {d["id"]: d for d in db.q("SELECT * FROM documents WHERE project_id=?", (p["id"],))}
        for i, h in enumerate(hits, 1):
            d = docs[h["doc_id"]]
            sources.append({"n": i, "doc_id": d["id"], "label": _label(d, p), "title": d["title"], "page": h["page"],
                            "text": h["text"]})
        if mode == "meeting":
            ms = db.q("SELECT title, due, status FROM milestones WHERE project_id=? ORDER BY position, id", (p["id"],))
            nt = db.q("SELECT title, body FROM notes WHERE project_id=? ORDER BY id DESC LIMIT 8", (p["id"],))
            extra = ("PLAN:\n" + "\n".join(f"- [{x['status']}] {x['title']} (due {x['due'] or 'unset'})" for x in ms) +
                     "\n\nRECENT NOTES:\n" + "\n".join(f"- {n['title']}: {n['body'][:300]}" for n in nt))
        yield {"type": "sources", "mode": note, "items": [
            {"n": s["n"], "doc_id": s["doc_id"], "label": s["label"], "title": s["title"], "page": s["page"],
             "preview": s["text"][:300]} for s in sources]}
        items = [{"n": s["n"], "doc_id": s["doc_id"], "label": s["label"], "title": s["title"], "page": s["page"],
                  "preview": s["text"][:300]} for s in sources]
        chat_mode = mode in ("ask", "explain", "chat")
        conv_id = conv["id"] if conv else history.create(p["id"], mode, text or p["question"] or m["label"])
        yield {"type": "conversation", "id": conv_id}
        prior = history.model_history(conv_id, 4) if chat_mode and conv else []
        msgs = prompts.build_messages(mode, p, text, sources, extra, prior)
        full, vr, saved = [], None, False
        try:
            for piece in llm.chat_stream(msgs, think=bool(m.get("think"))):
                full.append(piece)
                yield {"type": "token", "t": piece}
            if sources or m["needs"] in ("docs", "library"):
                vr = verify.check("".join(full), sources, m["needs"] in ("docs", "library"))
                yield {"type": "verify", **vr}
            yield {"type": "done"}
        finally:           # also runs if the user presses Stop or the model fails part-way
            if full:
                history.add_turn(conv_id, text, "".join(full), items, vr, doc_ids)
                saved = True
            if not saved:
                history.discard_if_empty(conv_id)
    return ndjson(gen())


# ---------------------------------------------------------------- anonymise
def _anon_sources(p, b):
    """[(name, text)] from selected library documents plus any pasted text. Raises LLMError (shown to the user) on problems."""
    valid = {d["id"]: d for d in db.q("SELECT * FROM documents WHERE project_id=?", (p["id"],))}
    out = []
    for i in [int(x) for x in (b.get("doc_ids") or []) if str(x).isdigit() and int(x) in valid][:12]:
        d = valid[i]
        try:
            pages = library.extract_pages(d["stored_path"])
        except library.ExtractError as e:
            raise llm.LLMError(f"{d['title'] or d['filename']}: {e}")
        out.append((d["title"] or d["filename"], "\n\n".join(t for _, t in pages)))
    pasted = str(b.get("text") or "").strip()
    if pasted:
        out.append(("Pasted text", pasted))
    if not out:
        raise llm.LLMError("Select at least one source on the left, or paste some text.")
    if sum(len(t) for _, t in out) > anonymise.MAX_TOTAL_CHARS:
        raise llm.LLMError("That is too much text for one run. Select fewer or shorter documents.")
    return out


@app.post("/api/anonymise/detect")
async def anon_detect(request: Request):
    p = project()
    b = await request.json()
    strict = b.get("strictness") == "strict"
    extra = anonymise.parse_terms(b.get("extra_terms"))

    def gen():
        llm.status()
        srcs = _anon_sources(p, b)
        wins = [(n, w) for n, t in srcs for w in anonymise.windows(t)]
        found, unreadable = [], 0
        for i, (name, w) in enumerate(wins, 1):
            yield {"type": "progress", "done": i - 1, "total": len(wins)}
            out = llm.chat_json(anonymise.detect_messages(w, strict), schema=anonymise.SCHEMA)
            if "entities" not in out:
                unreadable += 1
            found += anonymise.clean_model_entities(out.get("entities"), w)
        yield {"type": "progress", "done": len(wins), "total": len(wins)}
        ents = anonymise.build_entities([t for _, t in srcs], found, extra)
        yield {"type": "entities", "items": ents, "unreadable": unreadable, "documents": [n for n, _ in srcs]}
        yield {"type": "done"}
    return ndjson(gen())


def _clean_entities(raw):
    out = []
    for e in (raw if isinstance(raw, list) else [])[:600]:
        if not isinstance(e, dict):
            continue
        text = str(e.get("text", "")).strip()[:200]
        label = re.sub(r"[\x00-\x1f]", "", str(e.get("label", ""))).strip()[:60]
        if text and label:
            out.append({"text": text, "type": str(e.get("type", "OTHER"))[:10], "label": label,
                        "include": bool(e.get("include", True)), "match_case": bool(e.get("match_case", False))})
    return out


@app.post("/api/anonymise/apply")
async def anon_apply(request: Request):
    p = project()
    b = await request.json()
    try:
        srcs = _anon_sources(p, b)
    except llm.LLMError as e:
        raise HTTPException(400, str(e))
    ents = _clean_entities(b.get("entities"))
    active = [e for e in ents if e["include"]]
    docs, totals = [], [0] * len(active)
    for name, text in srcs:
        r = anonymise.apply(text, ents)
        for i, c in r["counts"].items():
            totals[i] += c
        docs.append({"name": anonymise.apply(name, ents)["plain"],      # titles come from the file and can contain names
                     "original": r["original_marked"], "anonymised": r["marked"], "plain": r["plain"]})
    mapping = [{"label": e["label"], "text": e["text"], "type": e["type"], "count": totals[i]} for i, e in enumerate(active)]
    mapping.sort(key=lambda r: (r["label"], r["text"].lower()))
    misses = anonymise.possible_misses("\n\n".join(d["plain"] for d in docs))
    it = iter(totals)
    counts = [next(it) if e["include"] else 0 for e in ents]          # one per entity sent, in the same order
    return {"docs": docs, "mapping": mapping, "misses": misses, "counts": counts}


@app.post("/api/anonymise/download")
def anon_download(payload: str = Form(...), kind: str = Form("text")):
    """Stateless: the browser sends back what it already holds, so nothing is ever stored on the server."""
    try:
        data = json.loads(payload)
    except ValueError:
        raise HTTPException(400, "Bad request")
    if kind == "mapping":
        rows = [{"label": str(r.get("label", "")), "text": str(r.get("text", "")), "type": str(r.get("type", "")),
                 "count": int(r.get("count") or 0)} for r in data[:2000] if isinstance(r, dict)]
        return PlainTextResponse(anonymise.mapping_csv(rows), media_type="text/csv",
                                 headers={"Content-Disposition": 'attachment; filename="anonymisation-key-PRIVATE.csv"'})
    docs = [d for d in data[:50] if isinstance(d, dict)]
    body = "\n\n".join((f"===== Document {i} =====\n\n" if len(docs) > 1 else "") + str(d.get("plain", "")) for i, d in enumerate(docs, 1))
    return PlainTextResponse(body, media_type="text/plain; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="anonymised.txt"'})


# ---------------------------------------------------------------- literature matrix
@app.get("/matrix", response_class=HTMLResponse)
def matrix_page(request: Request):
    p = project()
    rows = db.q("SELECT d.id, d.title, d.authors, d.year, m.data FROM documents d LEFT JOIN matrix m ON m.doc_id=d.id "
                "WHERE d.project_id=? ORDER BY d.year, d.id", (p["id"],))
    for r in rows:
        r["row"] = json.loads(r["data"]) if r["data"] else None
        r["cite"] = citations.intext(r, cite_style(p) if cite_style(p) != "ieee" else "apa")
    return page(request, "matrix.html", rows=rows, fields=prompts.MATRIX_FIELDS, status=llm.status())


@app.post("/api/matrix/{did}")
def matrix_fill(did: int):
    p = project()
    d = own_doc(did, p)
    q = "research question aim purpose method design sample participants data findings results limitations"
    hits, _ = library.search_per_doc(q, p["id"], [did], 5)
    if not hits:
        raise HTTPException(422, "This source has no indexed text.")
    srcs = [{"n": i, "label": _label(d, p), "page": h["page"], "text": h["text"]} for i, h in enumerate(hits, 1)]
    try:
        out = llm.chat_json(prompts.matrix_messages(p, d["title"], srcs), schema=prompts.matrix_schema())
    except llm.LLMError as e:
        raise HTTPException(502, str(e))
    row = {k: str(out.get(k, "") or "not stated")[:400] for k, _ in prompts.MATRIX_FIELDS}
    db.x("INSERT INTO matrix(doc_id, data, created) VALUES (?,?,?) ON CONFLICT(doc_id) DO UPDATE SET data=excluded.data, created=excluded.created",
         (did, json.dumps(row), db.now()))
    return row


@app.patch("/api/matrix/{did}")
async def matrix_edit(did: int, request: Request):
    own_doc(did, project())
    b = await request.json()
    cur = db.q("SELECT data FROM matrix WHERE doc_id=?", (did,), one=True)
    row = json.loads(cur["data"]) if cur else {k: "" for k, _ in prompts.MATRIX_FIELDS}
    for k, _ in prompts.MATRIX_FIELDS:
        if k in b:
            row[k] = str(b[k])[:600]
    db.x("INSERT INTO matrix(doc_id, data, created) VALUES (?,?,?) ON CONFLICT(doc_id) DO UPDATE SET data=excluded.data",
         (did, json.dumps(row), db.now()))
    return {"ok": True}


@app.get("/matrix.csv")
def matrix_csv():
    import csv
    import io
    p = project()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Reference"] + [lab for _, lab in prompts.MATRIX_FIELDS])
    for d in db.q("SELECT d.*, m.data FROM documents d LEFT JOIN matrix m ON m.doc_id=d.id WHERE d.project_id=? ORDER BY d.year, d.id", (p["id"],)):
        row = json.loads(d["data"]) if d["data"] else {}
        w.writerow([citations.format_ref(d, cite_style(p), 1)] + [row.get(k, "") for k, _ in prompts.MATRIX_FIELDS])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="literature-matrix.csv"'})


# ---------------------------------------------------------------- references
@app.get("/references", response_class=HTMLResponse)
def references_page(request: Request, style: str = ""):
    p = project()
    st = style if style in citations.STYLES else cite_style(p)
    docs = db.q("SELECT * FROM documents WHERE project_id=?", (p["id"],))
    refs = citations.reference_list(docs, st)
    incomplete = [{"id": d["id"], "title": d["title"], "missing": citations.completeness(d)} for d in docs if citations.completeness(d)]
    return page(request, "references.html", st=st, refs=refs, incomplete=incomplete)


@app.get("/references.md")
def references_md(style: str = ""):
    p = project()
    st = style if style in citations.STYLES else cite_style(p)
    refs = citations.reference_list(db.q("SELECT * FROM documents WHERE project_id=?", (p["id"],)), st)
    return PlainTextResponse("# References\n\n" + "\n\n".join(refs) + "\n", media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="references.md"'})


# ---------------------------------------------------------------- notes
@app.get("/notes", response_class=HTMLResponse)
def notes_page(request: Request):
    p = project()
    return page(request, "notes.html", notes=db.q("SELECT * FROM notes WHERE project_id=? ORDER BY id DESC", (p["id"],)))


@app.post("/api/notes")
async def note_create(request: Request):
    p = project()
    b = await request.json()
    body = str(b.get("body", "")).strip()[:50000]
    if not body:
        raise HTTPException(400, "Empty note")
    title = (str(b.get("title", "")).strip() or body.splitlines()[0])[:120]
    nid = db.x("INSERT INTO notes(project_id, title, body, kind, created) VALUES (?,?,?,?,?)",
               (p["id"], title, body, str(b.get("kind", "note"))[:30], db.now()))
    return {"id": nid}


@app.patch("/api/notes/{nid}")
async def note_update(nid: int, request: Request):
    p = project()
    b = await request.json()
    db.x("UPDATE notes SET title=?, body=? WHERE id=? AND project_id=?",
         (str(b.get("title", ""))[:120], str(b.get("body", ""))[:50000], nid, p["id"]))
    return {"ok": True}


@app.delete("/api/notes/{nid}")
def note_delete(nid: int):
    db.x("DELETE FROM notes WHERE id=? AND project_id=?", (nid, project()["id"]))
    return {"ok": True}


@app.get("/notes.md")
def notes_md():
    p = project()
    parts = [f"# {p['name']}: research notes\n"]
    for n in db.q("SELECT * FROM notes WHERE project_id=? ORDER BY id", (p["id"],)):
        parts.append(f"## {n['title']}\n*{n['created']} · {n['kind']}*\n\n{n['body']}\n")
    return PlainTextResponse("\n".join(parts), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="notes.md"'})


# ---------------------------------------------------------------- plan
@app.get("/plan", response_class=HTMLResponse)
def plan_page(request: Request):
    p = project()
    return page(request, "plan.html", milestones=db.q("SELECT * FROM milestones WHERE project_id=? ORDER BY position, id", (p["id"],)),
                statuses=STATUSES)


@app.post("/api/milestones")
async def ms_create(request: Request):
    p = project()
    b = await request.json()
    title = str(b.get("title", "")).strip()[:200]
    if not title:
        raise HTTPException(400, "Empty title")
    pos = db.q("SELECT COALESCE(MAX(position),0)+1 n FROM milestones WHERE project_id=?", (p["id"],), one=True)["n"]
    return {"id": db.x("INSERT INTO milestones(project_id, title, position) VALUES (?,?,?)", (p["id"], title, pos))}


@app.patch("/api/milestones/{mid}")
async def ms_update(mid: int, request: Request):
    p = project()
    b = await request.json()
    cur = db.q("SELECT * FROM milestones WHERE id=? AND project_id=?", (mid, p["id"]), one=True)
    if not cur:
        raise HTTPException(404)
    status = b.get("status", cur["status"])
    db.x("UPDATE milestones SET title=?, due=?, status=? WHERE id=?",
         (str(b.get("title", cur["title"]))[:200], str(b.get("due", cur["due"]) or "")[:10],
          status if status in STATUSES else cur["status"], mid))
    return {"ok": True}


@app.delete("/api/milestones/{mid}")
def ms_delete(mid: int):
    db.x("DELETE FROM milestones WHERE id=? AND project_id=?", (mid, project()["id"]))
    return {"ok": True}


# ---------------------------------------------------------------- history
@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request, q: str = "", mode: str = ""):
    p = project()
    mode = mode if mode in prompts.MODES else ""
    return page(request, "history.html", convs=history.listing(p["id"], q=q[:100], mode=mode), q=q[:100], fmode=mode,
                modes=prompts.MODES, mode_order=prompts.MODE_ORDER)


@app.get("/api/conversations/{cid}")
def conversation_get(cid: int):
    p = project()
    c = history.get(cid, p["id"])
    if not c:
        raise HTTPException(404)
    return {"id": c["id"], "mode": c["mode"], "title": c["title"], "turns": history.turns(cid)}


@app.delete("/api/conversations/{cid}")
def conversation_delete(cid: int):
    history.delete(cid, project()["id"])
    return {"ok": True}


@app.post("/history/{cid}/delete")
def history_delete(cid: int):
    history.delete(cid, project()["id"])
    return redirect("/history")


@app.post("/history/clear")
def history_clear(mode: str = Form("")):
    history.clear(project()["id"], mode if mode in prompts.MODES else "")
    return redirect("/history")


# ---------------------------------------------------------------- settings
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, saved: int = 0, error: str = "", reindexed: int = -1):
    st = llm.status()
    stale = library.stale_documents() if st["ok"] else []
    return page(request, "settings.html", status=st, saved=bool(saved), error=error, reindexed=reindexed,
                stale=len(stale), data_dir=str(db.DATA_DIR))


@app.post("/settings")
def settings_save(ollama_url: str = Form(...), chat_model: str = Form(...), embed_model: str = Form(...),
                  temperature: str = Form("0.2"), num_ctx: str = Form("8192"), thinking: str = Form("off"),
                  theme: str = Form("auto"), text_size: str = Form("medium"), default_level: str = Form("phd"),
                  default_style: str = Form("apa")):
    try:
        url = llm.validate_url(ollama_url)
        t = min(1.0, max(0.0, float(temperature)))
        n = min(131072, max(2048, int(num_ctx)))
    except (llm.LLMError, ValueError) as e:
        return redirect(f"/settings?error={str(e)[:120]}")
    values = {"ollama_url": url, "chat_model": chat_model.strip(), "embed_model": embed_model.strip(),
              "temperature": str(t), "num_ctx": str(n), "thinking": thinking if thinking in ("off", "on", "auto") else "off",
              "theme": theme if theme in THEMES else "auto", "text_size": text_size if text_size in TEXT_SIZES else "medium",
              "default_level": default_level if default_level in levels.LEVELS else levels.DEFAULT_LEVEL,
              "default_style": default_style if default_style in citations.STYLES else "apa"}
    for k, v in values.items():
        db.set_setting(k, v)
    return redirect("/settings?saved=1")


@app.post("/settings/reindex")
def settings_reindex():
    try:
        n = library.reindex_all()
    except llm.LLMError as e:
        return redirect(f"/settings?error={str(e)[:120]}")
    return redirect(f"/settings?reindexed={n}")


@app.post("/api/ollama/test")
def ollama_test():
    try:
        secs, reply = llm.ping()
    except llm.LLMError as e:
        return JSONResponse({"ok": False, "message": str(e)})
    return {"ok": True, "model": db.get_settings()["chat_model"], "seconds": secs, "reply": reply}


@app.get("/settings/backup.zip")
def settings_backup(background: BackgroundTasks):
    """A copy of everything Scholia stores (database and uploaded files). Stays on this computer."""
    tmp = Path(tempfile.mkdtemp(prefix="scholia-backup-"))
    snap = tmp / "scholia.db"
    src = sqlite3.connect(db.DB_PATH)
    dst = sqlite3.connect(snap)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    out = tmp / "Scholia-backup.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(snap, "scholia.db")
        for f in sorted(db.UPLOADS.glob("*")):
            z.write(f, f"uploads/{f.name}")
    background.add_task(shutil.rmtree, tmp, True)
    return FileResponse(out, filename="Scholia-backup.zip", media_type="application/zip")


@app.get("/api/ollama/status")
def ollama_status():
    return llm.status()
