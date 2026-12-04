"""Sample documents with footnotes for the tests (Word files with real footnote and endnote
parts as Word writes them, HTML, Markdown and a PDF with superscript references)."""
from __future__ import annotations

import zipfile
from pathlib import Path

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(path: Path) -> Path:
    """Two paragraphs with footnotes 1 and 2 and one endnote (i)."""
    import docx
    d = docx.Document()
    d.add_heading("Notes test", 1)
    d.add_paragraph("Rama went to the forest.")
    d.add_paragraph("He lived there fourteen years.")
    tmp = path.with_suffix(".tmp.docx")
    d.save(str(tmp))

    def ref(kind, nid):
        return (f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
                f'<w:{kind}Reference w:id="{nid}"/></w:r>')

    def notes_xml(kind, items):
        body = "".join(
            f'<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{kind}>'
            f'<w:{kind} w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/>'
            f'</w:r></w:p></w:{kind}>' if i == 0 else "" for i in range(1)) + "".join(
            f'<w:{kind} w:id="{nid}"><w:p><w:r><w:{kind}Ref/></w:r><w:r><w:t xml:space="preserve"> '
            f'{text}</w:t></w:r></w:p></w:{kind}>' for nid, text in items)
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:{kind}s xmlns:w="{W}">{body}</w:{kind}s>')

    with zipfile.ZipFile(tmp) as zin, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/document.xml":
                s = data.decode("utf-8")
                s = s.replace("Rama went to the forest.</w:t></w:r>",
                              "Rama went to the forest.</w:t></w:r>" + ref("footnote", 1), 1)
                s = s.replace("He lived there fourteen years.</w:t></w:r>",
                              "He lived there fourteen years.</w:t></w:r>" + ref("footnote", 2) +
                              ref("endnote", 1), 1)
                data = s.encode("utf-8")
            elif item.filename == "word/_rels/document.xml.rels":
                s = data.decode("utf-8").replace(
                    "</Relationships>",
                    '<Relationship Id="rIdFn" Type="http://schemas.openxmlformats.org/'
                    'officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>'
                    '<Relationship Id="rIdEn" Type="http://schemas.openxmlformats.org/'
                    'officeDocument/2006/relationships/endnotes" Target="endnotes.xml"/>'
                    "</Relationships>")
                data = s.encode("utf-8")
            elif item.filename == "[Content_Types].xml":
                s = data.decode("utf-8").replace(
                    "</Types>",
                    '<Override PartName="/word/footnotes.xml" ContentType="application/'
                    'vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>'
                    '<Override PartName="/word/endnotes.xml" ContentType="application/'
                    'vnd.openxmlformats-officedocument.wordprocessingml.endnotes+xml"/>'
                    "</Types>")
                data = s.encode("utf-8")
            zout.writestr(item, data)
        zout.writestr("word/footnotes.xml", notes_xml("footnote", [
            (1, "Dandaka forest, south of the Vindhyas."), (2, "As promised to Kaikeyi.")]))
        zout.writestr("word/endnotes.xml", notes_xml("endnote", [(1, "Valmiki Ramayana.")]))
    tmp.unlink()
    return path


HTML = """<!DOCTYPE html><html><head><title>Notes</title></head><body>
<h1>Notes test</h1>
<p>Rama went to the forest.<sup><a href="#fn1" id="r1">1</a></sup> See also <a href="#ch2">chapter 2</a>.</p>
<p>He lived there fourteen years.<a class="footnote-ref" href="#fn2">[2]</a></p>
<section class="footnotes" role="doc-endnotes"><hr><ol>
<li id="fn1"><p>Dandaka forest, south of the Vindhyas. <a href="#r1">↩</a></p></li>
<li id="fn2"><p>As promised to Kaikeyi.</p></li>
</ol></section></body></html>"""

MARKDOWN = """# Notes test

Rama went to the forest.[^1]

He lived there fourteen years.[^long]

[^1]: Dandaka forest, south of the Vindhyas.
[^long]: As promised to Kaikeyi,
    the second queen.
"""


def make_pdf(path: Path) -> Path:
    """Body text with superscript references and two footnotes at the foot of the page."""
    import pymupdf
    pdf = pymupdf.open()
    page = pdf.new_page()
    y = 90
    for i in range(12):
        line = f"Body line {i} of the chapter about the forest and the river."
        page.insert_text((72, y), line, fontsize=11)
        if i == 2:
            page.insert_text((72 + pymupdf.get_text_length(line, fontsize=11) + 1, y - 4), "1",
                             fontsize=7)
        if i == 7:
            page.insert_text((72 + pymupdf.get_text_length(line, fontsize=11) + 1, y - 4), "2",
                             fontsize=7)
        y += 15
    page.insert_text((72, 700), "1 Dandaka forest, south of the Vindhyas.", fontsize=8)
    page.insert_text((72, 712), "2 As promised to Kaikeyi,", fontsize=8)
    page.insert_text((72, 724), "the second queen.", fontsize=8)
    page.insert_text((290, 790), "12", fontsize=9)
    pdf.save(str(path))
    pdf.close()
    return path
