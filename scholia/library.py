"""Source library: text extraction, page-aware chunking, local embeddings, retrieval, metadata guessing.

Retrieval uses Ollama embeddings when the embedding model is available and falls back to keyword (TF-IDF)
search otherwise, so the library still works with no embedding model installed.
"""
import math
import re
from collections import Counter

import numpy as np

from . import db, llm

ALLOWED = {".pdf", ".docx", ".txt", ".md"}


def extract_pages(path):
    """Return [(page_number_or_None, text)]."""
    p = path.lower()
    if p.endswith(".pdf"):
        from pypdf import PdfReader
        return [(i + 1, (pg.extract_text() or "").strip()) for i, pg in enumerate(PdfReader(path).pages)]
    if p.endswith(".docx"):
        import docx
        d = docx.Document(path)
        parts = [para.text for para in d.paragraphs if para.text.strip()]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return [(None, "\n".join(parts))]
    with open(path, encoding="utf-8", errors="replace") as f:
        return [(None, f.read())]


def _is_heading(p):
    return len(p) < 90 and "\n" not in p and len(p.split()) <= 12 and not p.endswith((".", "!", "?", ",", ";", ":"))


def chunk(text, size=1800, overlap=250):
    text = re.sub(r"[ \t]+", " ", text)
    raw = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    paras, i = [], 0
    while i < len(raw):          # keep a section heading together with the paragraph it introduces
        if _is_heading(raw[i]) and i + 1 < len(raw):
            paras.append(raw[i] + "\n" + raw[i + 1])
            i += 2
        else:
            paras.append(raw[i])
            i += 1
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:
            head, p = p[:size], p[size - overlap:]
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(head)
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
        else:
            if cur:
                chunks.append(cur)
            cur = (cur[-overlap:] + "\n\n" + p) if cur else p
    if cur:
        chunks.append(cur)
    return chunks


# ---------------------------------------------------------------- metadata
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>\])]+)", re.I)
YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")


def _split_authors(raw):
    raw = (raw or "").strip()
    if not raw:
        return ""
    if ";" in raw:
        parts = raw.split(";")
    elif " and " in raw:
        parts = re.split(r",| and ", raw)
    elif raw.count(",") >= 1 and all(" " in x.strip() for x in raw.split(",")):
        parts = raw.split(",")
    else:
        parts = [raw]
    return "\n".join(p.strip() for p in parts if p.strip())


def guess_metadata(path, pages, filename):
    """Best-effort title / authors / year / DOI. The user is asked to check them."""
    meta = {"title": "", "authors": "", "year": "", "doi": "", "venue": ""}
    head = "\n".join(t for _, t in pages[:2])[:6000]
    if path.lower().endswith(".pdf"):
        try:
            from pypdf import PdfReader
            m = PdfReader(path).metadata or {}
            meta["title"] = (m.get("/Title") or "").strip()
            meta["authors"] = _split_authors(m.get("/Author"))
            cd = str(m.get("/CreationDate") or "")
            if re.match(r"D:(19|20)\d{2}", cd):
                meta["year"] = cd[2:6]
        except Exception:
            pass
    d = DOI_RE.search(head)
    if d:
        meta["doi"] = d.group(1).rstrip(".,;")
    if not meta["title"] or len(meta["title"]) < 8 or meta["title"].lower().endswith((".doc", ".docx", ".pdf", ".tex")):
        for line in (pages[0][1] if pages else "").splitlines():
            line = line.strip()
            if 15 <= len(line) <= 200 and not line.lower().startswith(("http", "doi", "journal", "volume", "arxiv")):
                meta["title"] = line
                break
    if not meta["title"]:
        meta["title"] = re.sub(r"[_\-]+", " ", filename.rsplit(".", 1)[0]).strip()
    y = YEAR_RE.search(head[:2500])
    if y:
        meta["year"] = y.group(1)
    return meta


# ---------------------------------------------------------------- indexing
def index_document(doc_id):
    doc = db.q("SELECT * FROM documents WHERE id=?", (doc_id,), one=True)
    parts = []                       # (page, text)
    for page, text in extract_pages(doc["stored_path"]):
        parts += [(page, c) for c in chunk(text)]
    model, note, vecs = db.get_settings()["embed_model"], "", None
    tag = llm.embed_tag(model)
    if parts:
        try:
            vecs = llm.embed([t for _, t in parts], model, kind="document")
            note = f"Semantic index ({model})"
        except llm.LLMError as e:
            note = f"Keyword index only: embeddings unavailable ({str(e)[:100]})"
    with db.conn() as c:
        c.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
        for i, (page, t) in enumerate(parts):
            blob = np.asarray(vecs[i], dtype=np.float32).tobytes() if vecs else None
            c.execute("INSERT INTO chunks(doc_id, idx, page, text, embedding) VALUES (?,?,?,?,?)",
                      (doc_id, i, page, t, blob))
        c.execute("UPDATE documents SET n_chunks=?, embed_model=?, index_note=? WHERE id=?",
                  (len(parts), tag if vecs else None,
                   note if parts else "No extractable text (a scanned PDF? it needs OCR first)", doc_id))
    return len(parts), note


_tok = re.compile(r"[a-z0-9]{2,}")


def _tokens(s):
    return _tok.findall(s.lower())


def search(query, project_id, k=6, doc_ids=None):
    """Hybrid search over a project's chunks. Returns (hits, mode)."""
    sql = ("SELECT c.doc_id, c.idx, c.page, c.text, c.embedding, d.embed_model FROM chunks c "
           "JOIN documents d ON d.id=c.doc_id WHERE d.project_id=?")
    args = [project_id]
    if doc_ids:
        sql += f" AND c.doc_id IN ({','.join('?' * len(doc_ids))})"
        args += list(doc_ids)
    rows = db.q(sql, args)
    if not rows:
        return [], "no sources indexed"
    n = len(rows)
    qt = set(_tokens(query))
    df, toks = Counter(), []
    for r in rows:
        t = Counter(_tokens(r["text"]))
        toks.append(t)
        df.update(set(t))
    kw = np.array([sum((1 + math.log(t[w])) * math.log(1 + n / df[w]) for w in qt if t.get(w)) for t in toks])
    if kw.max() > 0:
        kw = kw / kw.max()
    model = db.get_settings()["embed_model"]
    tag = llm.embed_tag(model)
    score, mode = kw, "keyword"
    if any(r["embedding"] is not None and r["embed_model"] == tag for r in rows):
        try:
            qv = np.asarray(llm.embed([query], model, kind="query")[0], dtype=np.float32)
            qn = np.linalg.norm(qv) or 1
            sem = np.zeros(n)
            for i, r in enumerate(rows):
                if r["embedding"] is not None and r["embed_model"] == tag:
                    v = np.frombuffer(r["embedding"], dtype=np.float32)
                    sem[i] = float(v @ qv / ((np.linalg.norm(v) * qn) or 1))
            score, mode = 0.75 * sem + 0.25 * kw, "hybrid (semantic + keyword)"
        except llm.LLMError:
            mode = "keyword (embedding model unreachable)"
    top = np.argsort(-score)[:k]
    hits = [{"doc_id": rows[i]["doc_id"], "idx": rows[i]["idx"], "page": rows[i]["page"],
             "text": rows[i]["text"], "score": round(float(score[i]), 3)} for i in top if score[i] > 0]
    return hits, mode


def search_per_doc(query, project_id, doc_ids, per_doc):
    """Top chunks for each selected document (so one long paper cannot crowd out the others)."""
    hits, mode = [], ""
    for d in doc_ids:
        h, mode = search(query, project_id, k=per_doc, doc_ids=[d])
        if not h:      # nothing matched the query: fall back to the opening of the document
            first = db.q("SELECT doc_id, idx, page, text FROM chunks WHERE doc_id=? ORDER BY idx LIMIT ?", (d, per_doc))
            h = [{**r, "score": 0.0} for r in first]
        hits += h
    return hits, mode


def stale_documents():
    """Documents whose index was built with a different embedding model or settings than the current one."""
    tag = llm.embed_tag(db.get_settings()["embed_model"])
    return db.q("SELECT id, title FROM documents WHERE n_chunks > 0 AND (embed_model IS NULL OR embed_model != ?)", (tag,))


def reindex_all():
    done = 0
    for d in stale_documents():
        index_document(d["id"])
        done += 1
    return done
