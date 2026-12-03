"""Reference formatting done in code, never by the language model, so references cannot be hallucinated.

Supports APA 7, Harvard, MLA 9 and IEEE for articles, books and web pages. Output uses *asterisks* for italics.
"""
import re

STYLES = {"apa": "APA 7", "harvard": "Harvard", "mla": "MLA 9", "ieee": "IEEE"}


def parse_authors(text):
    """One author per line ('Family, Given' or 'Given Family'). Returns [(family, given)]."""
    out = []
    for line in (text or "").replace(";", "\n").splitlines():
        line = line.strip()
        if not line:
            continue
        if "," in line:
            fam, giv = [p.strip() for p in line.split(",", 1)]
        else:
            parts = line.split()
            fam, giv = parts[-1], " ".join(parts[:-1])
        out.append((fam, giv))
    return out


def initials(given, dots=True, space=True):
    bits = [b for b in re.split(r"[\s.]+", given or "") if b]
    parts = []
    for b in bits:
        sub = [s for s in b.split("-") if s]
        parts.append("-".join(s[0].upper() + ("." if dots else "") for s in sub))
    return (" " if space else "").join(parts)


def _pages(p, prefix=""):
    p = (p or "").strip().replace("--", "–")
    if not p:
        return ""
    p = re.sub(r"(\d)\s*-\s*(\d)", r"\1–\2", p)
    return prefix + p


def _doi(d):
    d = (d.get("doi") or "").strip()
    if not d:
        return d
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", d, flags=re.I)
    return d


def _link(d):
    doi = _doi(d)
    return f"https://doi.org/{doi}" if doi else (d.get("url") or "").strip()


def _vip(d, style):
    v, i, p = (d.get("volume") or "").strip(), (d.get("issue") or "").strip(), (d.get("pages") or "").strip()
    if style == "apa" or style == "harvard":
        s = (f"*{v}*" if style == "apa" else v) if v else ""
        if i:
            s += f"({i})"
        pg = _pages(p, "" if style == "apa" else "pp. ")
        return ", ".join(x for x in (s, pg) if x)
    if style == "mla":
        return ", ".join(x for x in (f"vol. {v}" if v else "", f"no. {i}" if i else "") if x)
    return ", ".join(x for x in (f"vol. {v}" if v else "", f"no. {i}" if i else "", _pages(p, "pp. ")) if x)


def _join(items, last):
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]} {last} {items[1]}"
    return ", ".join(items[:-1]) + f", {last} " + items[-1]


def _end(s):
    s = s.strip()
    return s if s[-1:] in ".?!" else s + "."


def authors_list(d, style):
    au = parse_authors(d.get("authors"))
    if not au:
        return ""
    if style == "apa":
        names = [f"{f}, {initials(g)}".rstrip(", ") for f, g in au]
        if len(names) > 20:
            names = names[:19] + ["…", names[-1]]
            return ", ".join(names[:-2]) + ", … " + names[-1]
        return _join_apa(names)
    if style == "harvard":
        names = [f"{f}, {initials(g, space=False)}".rstrip(", ") for f, g in au]
        if len(names) > 3:
            return names[0] + " et al."
        return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else names[0]
    if style == "mla":
        if len(au) >= 3:
            return f"{au[0][0]}, {au[0][1]}, et al".rstrip(", ")
        first = f"{au[0][0]}, {au[0][1]}".rstrip(", ")
        if len(au) == 1:
            return first
        return f"{first}, and {au[1][1]} {au[1][0]}".replace("  ", " ")
    names = [f"{initials(g)} {f}".strip() for f, g in au]            # ieee
    if len(names) > 6:
        return names[0] + " et al."
    return _join(names, "and") if len(names) > 2 else " and ".join(names)


def _join_apa(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + ", & " + names[-1]


def format_ref(d, style="apa", number=None):
    style = style if style in STYLES else "apa"
    kind = d.get("kind") or "article"
    title = (d.get("title") or "Untitled").strip().rstrip(".")
    year = (d.get("year") or "").strip() or ("n.d." if style in ("apa", "harvard") else "")
    venue = (d.get("venue") or "").strip()
    au = authors_list(d, style)
    link = _link(d)
    book = kind == "book"
    t_it = f"*{title}*"

    if style == "apa":
        lead = au or t_it
        s = f"{_end(lead)} ({year})."
        if au:
            s += f" {_end(t_it if book else title)}"
        if book:
            s += f" {_end(venue)}" if venue else ""
        else:
            vip = _vip(d, "apa")
            src = ", ".join(x for x in (f"*{venue}*" if venue else "", vip) if x)
            s += f" {_end(src)}" if src else ""
        return (s + (f" {link}" if link else "")).strip()

    if style == "harvard":
        lead = au or t_it
        s = f"{lead} ({year})"
        if book:
            s += f" {_end(t_it)}" + (f" {_end(venue)}" if venue else "")
        else:
            s += f" '{title}'"
            vip = _vip(d, "harvard")
            src = ", ".join(x for x in (f"*{venue}*" if venue else "", vip) if x)
            s += (f", {src}." if src else ".")
        return (s + (f" Available at: {link}" if link else "")).strip()

    if style == "mla":
        s = _end(au) + " " if au else ""
        if book:
            s += _end(t_it) + (f" {venue}, {year}." if venue else f" {year}.")
        else:
            s += f"“{title}.” "
            bits = [x for x in (f"*{venue}*" if venue else "", _vip(d, "mla"), year, _pages(d.get("pages"), "pp. ")) if x]
            s += ", ".join(bits) + "."
        return (s + (f" {link}." if link else "")).strip()

    # ieee
    pre = f"[{number}] " if number else ""
    s = pre + (au + ", " if au else "")
    if book:
        s += t_it + (f". {venue}" if venue else "") + (f", {year}." if year else ".")
    else:
        s += f"“{title},” "
        bits = [x for x in (f"*{venue}*" if venue else "", _vip(d, "ieee"), year) if x]
        s += ", ".join(bits) + (f", doi: {_doi(d)}" if _doi(d) else (f", {d['url'].strip()}" if (d.get("url") or "").strip() else "")) + "."
    return s.strip()


def intext(d, style="apa", number=None):
    au = parse_authors(d.get("authors"))
    year = (d.get("year") or "").strip() or "n.d."
    if style == "ieee":
        return f"[{number}]" if number else "[n]"
    if not au:
        name = (d.get("title") or "Untitled")[:40]
        return f"({name}, {year})" if style != "mla" else f"({name})"
    fam = [a[0] for a in au]
    if style == "mla":
        return f"({fam[0]} et al.)" if len(fam) >= 3 else f"({fam[0]} and {fam[1]})" if len(fam) == 2 else f"({fam[0]})"
    if len(fam) == 1:
        who = fam[0]
    elif style == "apa":
        who = f"{fam[0]} & {fam[1]}" if len(fam) == 2 else f"{fam[0]} et al."
    else:                                                          # harvard
        who = " and ".join([", ".join(fam[:-1]), fam[-1]]) if len(fam) <= 3 else f"{fam[0]} et al."
    return f"({who}, {year})"


def reference_list(docs, style="apa"):
    if style == "ieee":
        return [format_ref(d, "ieee", i + 1) for i, d in enumerate(sorted(docs, key=lambda d: d["id"]))]
    key = lambda d: ((parse_authors(d.get("authors")) or [((d.get("title") or "").lower(), "")])[0][0].lower(),
                     d.get("year") or "")
    return [format_ref(d, style) for d in sorted(docs, key=key)]


def completeness(d):
    """Missing fields that make a reference incomplete (shown as a hint in the UI)."""
    miss = []
    if not parse_authors(d.get("authors")):
        miss.append("authors")
    if not (d.get("year") or "").strip():
        miss.append("year")
    if not (d.get("title") or "").strip():
        miss.append("title")
    if (d.get("kind") or "article") == "article" and not (d.get("venue") or "").strip():
        miss.append("journal")
    return miss
