import io
import zipfile

import pytest

from scholia import extract


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return str(p)


def make_zip(tmp_path, name, files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, c in files.items():
            z.writestr(n, c)
    return write(tmp_path, name, buf.getvalue())


def text_of(path):
    return "\n".join(t for _, t in extract.extract_pages(path))


def test_html_strips_scripts_and_keeps_structure(tmp_path):
    t = text_of(write(tmp_path, "a.html", "<html><head><title>x</title><script>evil()</script></head><body><h1>Title</h1>"
                      "<p>First para &amp; more.</p><table><tr><td>a</td><td>b</td></tr></table></body></html>"))
    assert "evil" not in t and "Title" in t and "First para & more." in t and "a | b" in t.replace("  ", " ")


def test_csv_and_tsv(tmp_path):
    assert "name | score" in text_of(write(tmp_path, "d.csv", "name,score\nAna,3\nBo,4\n"))
    assert "Ana | 3" in text_of(write(tmp_path, "d.tsv", "name\tscore\nAna\t3\n"))


def test_latex_and_rtf(tmp_path):
    t = text_of(write(tmp_path, "p.tex", "\\documentclass{article}\n% comment\n\\begin{document}\n\\section{Method}\nWe \\textbf{surveyed} 120 students.~\\cite{x}\n\\end{document}"))
    assert "Method" in t and "surveyed 120 students" in t and "comment" not in t and "cite" not in t
    r = text_of(write(tmp_path, "p.rtf", r"{\rtf1\ansi{\fonttbl\f0 Arial;}\f0 Hello \b bold\b0  world.\par Second line caf\'e9.}"))
    assert "Hello" in r and "world." in r and "Second line café." in r and "fonttbl" not in r


def test_pptx_pages_are_slides(tmp_path):
    slide = lambda s: f'<p:sld><a:p><a:r><a:t>{s}</a:t></a:r></a:p></p:sld>'
    p = make_zip(tmp_path, "s.pptx", {"ppt/slides/slide2.xml": slide("Second &amp; last"), "ppt/slides/slide1.xml": slide("First slide"),
                                      "ppt/notesSlides/notesSlide1.xml": "<a:t>Say hello</a:t>"})
    pages = extract.extract_pages(p)
    assert [n for n, _ in pages] == [1, 2] and "First slide" in pages[0][1] and "Speaker notes: Say hello" in pages[0][1]
    assert "Second & last" in pages[1][1]


def test_xlsx_rows(tmp_path):
    p = make_zip(tmp_path, "b.xlsx", {
        "xl/workbook.xml": '<workbook><sheets><sheet name="Results" sheetId="1"/></sheets></workbook>',
        "xl/sharedStrings.xml": "<sst><si><t>Group</t></si><si><t>Mean</t></si><si><t>Control</t></si></sst>",
        "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                                    '<row><c r="A2" t="s"><v>2</v></c><c r="B2"><v>4.5</v></c></row></sheetData></worksheet>'})
    t = text_of(p)
    assert "Sheet: Results" in t and "Group | Mean" in t and "Control | 4.5" in t


def test_epub_and_odt(tmp_path):
    e = make_zip(tmp_path, "b.epub", {"OEBPS/ch1.xhtml": "<html><body><h1>One</h1><p>Chapter text.</p></body></html>", "mimetype": "application/epub+zip"})
    assert "Chapter text." in text_of(e)
    o = make_zip(tmp_path, "d.odt", {"content.xml": "<office:text><text:p>Para one</text:p><text:p>Para two</text:p></office:text>"})
    assert "Para one" in text_of(o) and "Para two" in text_of(o)


def test_bad_files_raise_clean_errors(tmp_path):
    with pytest.raises(extract.ExtractError):
        extract.extract_pages(write(tmp_path, "x.pptx", "not a zip"))
    with pytest.raises(extract.ExtractError):
        extract.extract_pages(write(tmp_path, "y.pdf", "not a pdf"))
    big = make_zip(tmp_path, "z.odt", {"content.xml": "<text:p>ok</text:p>", "junk": "x"})
    assert "ok" in text_of(big)
