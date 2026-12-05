"""Turn an uploaded file into text, as [(page_or_None, text)].

Formats: PDF, Word (.docx), OpenDocument text (.odt), PowerPoint (.pptx), Excel (.xlsx), EPUB, HTML, CSV/TSV, LaTeX,
RTF, plain text and Markdown. Office, ODT and EPUB files are zip archives; they are read with the standard library
using size caps and regular expressions, never an XML parser, so a hostile file cannot expand into memory.
"""
import csv
import html
import io
import re
import zipfile
from html.parser import HTMLParser

EXTS = {".pdf", ".docx", ".odt", ".pptx", ".xlsx", ".epub", ".html", ".htm", ".csv", ".tsv", ".tex", ".rtf", ".txt", ".md"}
MAX_PART = 25 << 20          # largest single file read out of an archive
MAX_PARTS = 3000


class ExtractError(Exception):
    pass


def _read_text(path):
    with open(path, "rb") as f:
        return f.read(60 << 20).decode("utf-8", errors="replace")


def _zip_parts(path):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ExtractError("This file is damaged or is not the format its name says.") from e
    infos = z.infolist()
    if len(infos) > MAX_PARTS:
        raise ExtractError("This archive has too many parts to read safely.")
    return z, {i.filename: i for i in infos}


def _zip_read(z, info):
    if info.file_size > MAX_PART:
        return ""
    with z.open(info) as f:
        return f.read(MAX_PART + 1)[:MAX_PART].decode("utf-8", errors="replace")


def _unxml(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s))


# ---------------------------------------------------------------- HTML
class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "blockquote", "table", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "noscript", "svg"):
            self.skip += 1
        if tag in self.BLOCK:
            self.out.append("\n\n" if tag.startswith("h") or tag in ("p", "div", "section", "article") else "\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "noscript", "svg") and self.skip:
            self.skip -= 1
        if tag in ("td", "th"):
            self.out.append(" | ")
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(src):
    p = _Text()
    p.feed(src)
    t = "".join(p.out)
    t = re.sub(r"[ \t]*\n[ \t]*", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------------------------------------------------------------- formats
def _pdf(path):
    from pypdf import PdfReader
    try:
        r = PdfReader(path)
        return [(i + 1, (pg.extract_text() or "").strip()) for i, pg in enumerate(r.pages)]
    except Exception as e:
        raise ExtractError("This PDF could not be read (it may be damaged or password-protected).") from e


def _docx(path):
    import docx
    try:
        d = docx.Document(path)
    except Exception as e:
        raise ExtractError("This Word file could not be read.") from e
    parts = [para.text for para in d.paragraphs if para.text.strip()]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return [(None, "\n".join(parts))]


def _odt(path):
    z, parts = _zip_parts(path)
    info = parts.get("content.xml")
    if not info:
        raise ExtractError("This does not look like an OpenDocument text file.")
    x = _zip_read(z, info)
    x = re.sub(r"</text:(p|h)>", "\n\n", x)
    x = re.sub(r"<text:(line-break|tab)\s*/>", "\n", x)
    return [(None, re.sub(r"\n{3,}", "\n\n", _unxml(x)).strip())]


def _pptx(path):
    z, parts = _zip_parts(path)
    slides = sorted((n for n in parts if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]))
    if not slides:
        raise ExtractError("No slides found in this file.")
    out = []
    for n, name in enumerate(slides, 1):
        x = _zip_read(z, parts[name])
        paras = re.findall(r"<a:p[ >].*?</a:p>", x, flags=re.S)
        text = "\n".join(t for t in (_unxml("".join(re.findall(r"<a:t[^>]*>(.*?)</a:t>", p, flags=re.S))) for p in paras) if t.strip())
        num = re.findall(r"\d+", name)[-1]
        notes = parts.get("ppt/notesSlides/notesSlide" + num + ".xml")
        if notes:
            nt = _unxml(" ".join(re.findall(r"<a:t[^>]*>(.*?)</a:t>", _zip_read(z, notes), flags=re.S))).strip()
            if nt:
                text += "\nSpeaker notes: " + nt
        out.append((n, text.strip()))
    return out


def _xlsx(path):
    z, parts = _zip_parts(path)
    shared = []
    if "xl/sharedStrings.xml" in parts:
        sx = _zip_read(z, parts["xl/sharedStrings.xml"])
        shared = [_unxml("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, flags=re.S))) for si in re.findall(r"<si>.*?</si>|<si/>", sx, flags=re.S)]
    names = {}
    if "xl/workbook.xml" in parts:
        for i, nm in enumerate(re.findall(r"<sheet [^>]*name=\"([^\"]*)\"", _zip_read(z, parts["xl/workbook.xml"])), 1):
            names[i] = html.unescape(nm)
    sheets = sorted((n for n in parts if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    if not sheets:
        raise ExtractError("No worksheets found in this file.")
    blocks = []
    for name in sheets:
        idx = int(re.findall(r"\d+", name)[-1])
        lines = []
        for row in re.findall(r"<row[^>]*>(.*?)</row>", _zip_read(z, parts[name]), flags=re.S):
            cells = []
            for attrs, body in re.findall(r"<c\s([^>]*?)(?:/>|>(.*?)</c>)", row, flags=re.S):
                t = re.search(r't="(\w+)"', attrs)
                kind = t.group(1) if t else "n"
                v = re.search(r"<v>(.*?)</v>", body or "", flags=re.S)
                if kind == "s" and v and v.group(1).isdigit() and int(v.group(1)) < len(shared):
                    cells.append(shared[int(v.group(1))])
                elif kind == "inlineStr":
                    cells.append(_unxml("".join(re.findall(r"<t[^>]*>(.*?)</t>", body or "", flags=re.S))))
                elif v:
                    cells.append(html.unescape(v.group(1)))
            if any(c.strip() for c in cells):
                lines.append(" | ".join(cells))
        if lines:
            blocks.append(f"Sheet: {names.get(idx, idx)}\n" + "\n".join(lines))
    return [(None, "\n\n".join(blocks))]


def _epub(path):
    z, parts = _zip_parts(path)
    pages = sorted(n for n in parts if n.lower().endswith((".xhtml", ".html", ".htm")))
    if not pages:
        raise ExtractError("No readable chapters found in this EPUB.")
    return [(None, "\n\n".join(t for t in (html_to_text(_zip_read(z, parts[n])) for n in pages) if t))]


def _csv(path):
    raw = _read_text(path)
    try:
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if path.lower().endswith(".tsv") else csv.excel
    return [(None, "\n".join(" | ".join(c.strip() for c in row) for row in csv.reader(io.StringIO(raw), dialect) if any(row)))]


def _tex(path):
    t = re.sub(r"(?<!\\)%.*", "", _read_text(path))
    t = re.sub(r"\\begin\{(equation|align|figure|table|tikzpicture|lstlisting)\*?\}.*?\\end\{\1\*?\}", " ", t, flags=re.S)
    t = re.sub(r"\\(?:section|subsection|subsubsection|chapter|title|paragraph)\*?\{([^}]*)\}", r"\n\n\1\n\n", t)
    t = re.sub(r"\\(?:cite|ref|label|eqref|usepackage|documentclass|bibliographystyle|bibliography)\*?(?:\[[^\]]*\])?\{[^}]*\}", " ", t)
    t = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", t)
    t = re.sub(r"[{}]", "", t).replace("~", " ").replace("\\\\", "\n")
    return [(None, re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", t)).strip())]


def _rtf(path):
    t = _read_text(path)
    t = re.sub(r"\{\\\*[^{}]*\}", "", t)                       # ignorable destinations
    t = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m.group(1)).decode("cp1252", "replace"), t)
    t = re.sub(r"\\(par|line|tab)\b ?", lambda m: "\t" if m.group(1) == "tab" else "\n", t)
    t = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), t)
    t = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", t)
    t = re.sub(r"[{}]", "", t.replace("\\\\", "\\").replace("\\{", "{").replace("\\}", "}"))
    return [(None, re.sub(r"\n{3,}", "\n\n", t).strip())]


def extract_pages(path):
    p = path.lower()
    ext = "." + p.rsplit(".", 1)[-1] if "." in p else ""
    if ext == ".pdf":
        return _pdf(path)
    if ext == ".docx":
        return _docx(path)
    if ext == ".odt":
        return _odt(path)
    if ext == ".pptx":
        return _pptx(path)
    if ext == ".xlsx":
        return _xlsx(path)
    if ext == ".epub":
        return _epub(path)
    if ext in (".html", ".htm"):
        return [(None, html_to_text(_read_text(path)))]
    if ext in (".csv", ".tsv"):
        return _csv(path)
    if ext == ".tex":
        return _tex(path)
    if ext == ".rtf":
        return _rtf(path)
    return [(None, _read_text(path))]
