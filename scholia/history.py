"""Saved Workbench conversations. A conversation is one mode in one project; each exchange in it is a turn."""
import json

from . import db


def create(project_id, mode, title):
    t = db.now()
    return db.x("INSERT INTO conversations(project_id, mode, title, created, updated) VALUES (?,?,?,?,?)",
                (project_id, mode, (title or "").strip()[:90] or "Untitled", t, t))


def get(conv_id, project_id):
    return db.q("SELECT * FROM conversations WHERE id=? AND project_id=?", (conv_id, project_id), one=True)


def add_turn(conv_id, text, answer, sources, verify, doc_ids):
    db.x("INSERT INTO turns(conv_id, input, answer, sources, verify, doc_ids, created) VALUES (?,?,?,?,?,?,?)",
         (conv_id, text, answer, json.dumps(sources), json.dumps(verify) if verify else None, json.dumps(doc_ids), db.now()))
    db.x("UPDATE conversations SET updated=? WHERE id=?", (db.now(), conv_id))


def turns(conv_id):
    out = []
    for r in db.q("SELECT * FROM turns WHERE conv_id=? ORDER BY id", (conv_id,)):
        out.append({"id": r["id"], "input": r["input"] or "", "answer": r["answer"] or "",
                    "sources": json.loads(r["sources"] or "[]"), "verify": json.loads(r["verify"]) if r["verify"] else None,
                    "doc_ids": json.loads(r["doc_ids"] or "[]"), "created": r["created"]})
    return out


def model_history(conv_id, n=3):
    """Earlier exchanges to give the model so follow-up questions work (chat-style modes only)."""
    rows = db.q("SELECT input, answer FROM turns WHERE conv_id=? ORDER BY id DESC LIMIT ?", (conv_id, n))
    msgs = []
    for r in reversed(rows):
        if r["input"] and r["answer"]:
            msgs += [{"role": "user", "content": r["input"]}, {"role": "assistant", "content": r["answer"]}]
    return msgs


def listing(project_id, q="", mode="", limit=200):
    sql = ("SELECT c.*, (SELECT COUNT(*) FROM turns t WHERE t.conv_id=c.id) AS n_turns, "
           "(SELECT t.answer FROM turns t WHERE t.conv_id=c.id ORDER BY t.id LIMIT 1) AS first_answer "
           "FROM conversations c WHERE c.project_id=?")
    args = [project_id]
    if mode:
        sql += " AND c.mode=?"
        args.append(mode)
    if q.strip():
        like = "%" + q.strip().replace("%", "").replace("_", "") + "%"
        sql += (" AND (c.title LIKE ? OR EXISTS (SELECT 1 FROM turns t WHERE t.conv_id=c.id AND (t.input LIKE ? OR t.answer LIKE ?)))")
        args += [like, like, like]
    sql += " AND EXISTS (SELECT 1 FROM turns t WHERE t.conv_id=c.id) ORDER BY c.updated DESC, c.id DESC LIMIT ?"
    args.append(limit)
    return db.q(sql, args)


def delete(conv_id, project_id):
    db.x("DELETE FROM conversations WHERE id=? AND project_id=?", (conv_id, project_id))


def clear(project_id, mode=""):
    if mode:
        db.x("DELETE FROM conversations WHERE project_id=? AND mode=?", (project_id, mode))
    else:
        db.x("DELETE FROM conversations WHERE project_id=?", (project_id,))


def discard_if_empty(conv_id):
    db.x("DELETE FROM conversations WHERE id=? AND NOT EXISTS (SELECT 1 FROM turns WHERE conv_id=?)", (conv_id, conv_id))
