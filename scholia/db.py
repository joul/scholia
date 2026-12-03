"""SQLite storage. One file in the data directory; no server, nothing leaves the machine."""
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(os.environ.get("SCHOLIA_DATA", Path.home() / "Scholia-Data")).expanduser()
UPLOADS = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "scholia.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, level TEXT NOT NULL, discipline TEXT, question TEXT,
  style TEXT DEFAULT 'apa', created TEXT);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT, authors TEXT, year TEXT, venue TEXT, kind TEXT DEFAULT 'article', volume TEXT, issue TEXT,
  pages TEXT, doi TEXT, url TEXT, filename TEXT, stored_path TEXT, sha256 TEXT, n_chunks INTEGER,
  embed_model TEXT, index_note TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY, doc_id INTEGER REFERENCES documents(id) ON DELETE CASCADE, idx INTEGER,
  page INTEGER, text TEXT, embedding BLOB);
CREATE TABLE IF NOT EXISTS matrix (
  doc_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE, data TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT, body TEXT, kind TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS milestones (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT NOT NULL, due TEXT, status TEXT DEFAULT 'To do', position INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS conversations (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
  mode TEXT NOT NULL, title TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS turns (
  id INTEGER PRIMARY KEY, conv_id INTEGER REFERENCES conversations(id) ON DELETE CASCADE,
  input TEXT, answer TEXT, sources TEXT, verify TEXT, doc_ids TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_conv_project ON conversations(project_id, updated);
CREATE INDEX IF NOT EXISTS ix_turns_conv ON turns(conv_id);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS ix_docs_project ON documents(project_id);
"""

DEFAULT_SETTINGS = {
    "ollama_url": "http://127.0.0.1:11434",
    "chat_model": "llama3.1:8b",
    "embed_model": "nomic-embed-text",
    "temperature": "0.2",
    "num_ctx": "8192",
    "thinking": "off",          # off | on | auto (auto = reasoning only for appraisal, synthesis, viva)
    "theme": "auto",
    "text_size": "medium",
    "default_level": "phd",
    "default_style": "apa",
    "active_project": "",
}


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init():
    for d in (DATA_DIR, UPLOADS):
        d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA_DIR, 0o700)          # your research is yours: owner-only folder
    except OSError:
        pass
    with conn() as c:
        c.executescript(SCHEMA)
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))


@contextmanager
def conn():
    with _lock:
        c = sqlite3.connect(DB_PATH, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()


def q(sql, args=(), one=False):
    with conn() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    return (rows[0] if rows else None) if one else rows


def x(sql, args=()):
    with conn() as c:
        return c.execute(sql, args).lastrowid


def get_settings():
    return {r["key"]: r["value"] for r in q("SELECT key, value FROM settings")}


def set_setting(k, v):
    x("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
