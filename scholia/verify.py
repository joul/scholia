"""Post-generation check of a model answer against the sources it was given.

This cannot prove an answer is true. It catches the failures that are mechanical: citation tags that point at
nothing, quoted passages that are not in any source, and answers that cite nothing at all.
"""
import re

_GROUP = re.compile(r"\[(S\d+(?:\s*[,;]\s*S\d+)*)\]")
_QUOTE = re.compile(r"[\"“”]([^\"“”]{20,400})[\"“”]")
_NOT_COVERED = re.compile(r"does not cover|do(?:es)? not (?:address|contain|say)|not stated", re.I)


def _norm(s):
    s = s.lower().replace("’", "'").replace("‘", "'").replace("‐", "-").replace("‑", "-")
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def cited_tags(answer):
    return [int(n) for g in _GROUP.findall(answer) for n in re.findall(r"S(\d+)", g)]


def check(answer, sources, expects_citations):
    """sources: list of {n, text}. Returns a dict the UI can show."""
    have = {s["n"] for s in sources}
    tags = cited_tags(answer)
    haystack = _norm(" ".join(s["text"] for s in sources))
    bad_quotes = []
    for q in _QUOTE.findall(answer):
        for part in re.split(r"…|\.\.\.|\[[^\]]*\]", q):
            part = _norm(part)
            if len(part) >= 20 and len(part.split()) >= 4 and part not in haystack:
                bad_quotes.append(q.strip()[:160])
                break
    return {
        "checked": bool(sources) or expects_citations,
        "tags": len(tags),
        "unknown_tags": sorted({t for t in tags if t not in have}),
        "unverified_quotes": bad_quotes[:5],
        "uncited": bool(expects_citations and sources and not tags and not _NOT_COVERED.search(answer)),
    }
