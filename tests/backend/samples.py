"""Small documents of each format that the library reads, made by the tests themselves (no binary files in git)."""

import zipfile
from pathlib import Path

TITLE = "Basins of Central Asia"
TEXT = "The Tarim Basin is an endorheic basin in Northwest China."


def docx(path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_heading(TITLE, level=1)
    document.add_paragraph(TEXT)
    table = document.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, (("Basin", "Area"), ("Tarim", "888000"))):
        for cell, value in zip(row.cells, values):
            cell.text = value
    document.save(path)


def pptx(path: Path) -> None:
    from pptx import Presentation

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = TITLE
    slide.placeholders[1].text = TEXT
    presentation.save(path)


def xlsx(path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Basins"
    for row in (("Basin", "Area"), ("Tarim", 888000), ("Junggar", 380000)):
        sheet.append(row)
    workbook.save(path)


def odt(path: Path) -> None:
    from odfdo import Document, Header, Paragraph

    document = Document("text")
    body = document.body
    body.append(Header(1, TITLE))
    body.append(Paragraph(TEXT))
    document.save(path)


def ods(path: Path) -> None:
    from odfdo import Document, Row, Table

    document = Document("spreadsheet")
    table = Table("Basins")
    for values in (("Basin", "Area"), ("Tarim", "888000")):
        row = Row()
        row.set_values(list(values))
        table.append_row(row)
    document.body.append(table)
    document.save(path)


def odp(path: Path) -> None:
    from odfdo import Document, DrawPage, Frame

    document = Document("presentation")
    page = DrawPage("page1", name="Basins")
    page.append(Frame.text_frame(TITLE, size=("20cm", "3cm"), position=("1cm", "1cm")))
    page.append(Frame.text_frame(TEXT, size=("20cm", "5cm"), position=("1cm", "5cm")))
    document.body.append(page)
    document.save(path)


def xml_uspto(path: Path) -> None:
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE us-patent-grant SYSTEM "us-patent-grant-v45-2014-04-03.dtd" [ ]>\n'
        '<us-patent-grant lang="EN" dtd-version="v4.5 2014-04-03" file="US00000001-20261225.XML" status="PRODUCTION" '
        'id="us-patent-grant" country="US" date-produced="20261210" date-publ="20261225"><us-bibliographic-data-grant>'
        f'<invention-title id="d2e43">{TITLE}</invention-title></us-bibliographic-data-grant>'
        f'<abstract id="abstract"><p id="p-0001" num="0000">{TEXT}</p></abstract>'
        f'<description id="description"><p id="p-0002" num="0001">{TEXT}</p></description></us-patent-grant>\n')


def html(path: Path) -> None:
    path.write_text(f"<html><head><title>{TITLE}</title></head><body><h1>{TITLE}</h1><p>{TEXT}</p>"
                    "<table><tr><th>Basin</th><th>Area</th></tr><tr><td>Tarim</td><td>888000</td></tr></table>"
                    "</body></html>")


def md(path: Path) -> None:
    path.write_text(f"# {TITLE}\n\n{TEXT}\n\n| Basin | Area |\n| --- | --- |\n| Tarim | 888000 |\n")


def asciidoc(path: Path) -> None:
    path.write_text(f"= {TITLE}\n\n{TEXT}\n")


def csv(path: Path) -> None:
    path.write_text("Basin,Area\nTarim,888000\nJunggar,380000\n")


def latex(path: Path) -> None:
    path.write_text("\\documentclass{article}\n\\title{" + TITLE + "}\n\\begin{document}\n\\maketitle\n"
                    "\\section{Basins}\n" + TEXT + "\n\\end{document}\n")


def email(path: Path) -> None:
    path.write_text(f"From: a@example.org\nTo: b@example.org\nSubject: {TITLE}\nDate: Wed, 25 Dec 2026 10:00:00 +0000\n"
                    f"MIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n{TEXT}\n")


def vtt(path: Path) -> None:
    path.write_text(f"WEBVTT\n\n00:00:00.000 --> 00:00:04.000\n{TEXT}\n")


def calendar(path: Path) -> None:
    path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Earth Explorer//Tests//EN\r\nBEGIN:VEVENT\r\n"
                    "UID:1@example.org\r\nDTSTAMP:20261225T100000Z\r\nDTSTART:20261226T100000Z\r\n"
                    f"SUMMARY:{TITLE}\r\nDESCRIPTION:{TEXT}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def xml_jats(path: Path) -> None:
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE article PUBLIC "-//NLM//DTD JATS (Z39.96) Journal Publishing DTD v1.2 20190208//EN" '
        '"JATS-journalpublishing1.dtd">\n'
        '<article xmlns:xlink="http://www.w3.org/1999/xlink" article-type="research-article"><front><article-meta>'
        f'<title-group><article-title>{TITLE}</article-title></title-group></article-meta></front>'
        f'<body><sec><title>Introduction</title><p>{TEXT}</p></sec></body></article>\n')


def mediawiki(path: Path) -> None:
    path.write_text(f"== {TITLE} ==\n'''Tarim''' is a basin.\n\n{TEXT}\n")


def mhtml(path: Path) -> None:
    path.write_text(
        "From: <Saved by Earth Explorer tests>\nSubject: " + TITLE + "\nMIME-Version: 1.0\n"
        'Content-Type: multipart/related; type="text/html"; boundary="BOUNDARY"\n\n'
        "--BOUNDARY\nContent-Type: text/html; charset=utf-8\nContent-Location: https://example.org/\n\n"
        f"<html><head><title>{TITLE}</title></head><body><h1>{TITLE}</h1><p>{TEXT}</p></body></html>\n"
        "--BOUNDARY--\n")


def pdf(path: Path) -> None:
    """A PDF of two pages with text, written by hand: no PDF library is needed."""
    pages = ["Tarim Basin", "The Junggar Basin is north of the Tian Shan."]
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * index} 0 R' for index in range(len(pages)))}] /Count {len(pages)} >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for index, text in enumerate(pages):
        stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                       f"/Contents {5 + 2 * index} 0 R >>")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    table = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()
    path.write_bytes(out)


def scanned_pdf(path: Path) -> None:
    """A PDF of one page that is only an image of text, as from a scanner: OCR reads it."""
    from PIL import Image, ImageDraw, ImageFont

    page = Image.new("RGB", (1240, 1754), "white")
    font = ImageFont.load_default(size=64)
    ImageDraw.Draw(page).text((120, 200), "Scanned report on the Tarim Basin", fill="black", font=font)
    page.save(path, "PDF", resolution=150)


def epub(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml",
                         '<?xml version="1.0"?><container version="1.0" '
                         'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                         '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
                         '</rootfiles></container>')
        archive.writestr("content.opf",
                         '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
                         'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                         f'<dc:identifier id="id">tests-1</dc:identifier><dc:title>{TITLE}</dc:title>'
                         '<dc:language>en</dc:language></metadata><manifest>'
                         '<item id="c1" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest>'
                         '<spine><itemref idref="c1"/></spine></package>')
        archive.writestr("chapter.xhtml",
                         '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>'
                         f'{TITLE}</title></head><body><h1>{TITLE}</h1><p>{TEXT}</p></body></html>')


MAKERS = {
    "docx": ("report.docx", docx), "pptx": ("slides.pptx", pptx), "xlsx": ("areas.xlsx", xlsx),
    "odt": ("report.odt", odt), "ods": ("areas.ods", ods), "odp": ("slides.odp", odp),
    "xml_uspto": ("patent.xml", xml_uspto), "html": ("page.html", html), "md": ("notes.md", md),
    "asciidoc": ("notes.adoc", asciidoc), "csv": ("areas.csv", csv), "latex": ("paper.tex", latex),
    "email": ("message.eml", email), "vtt": ("talk.vtt", vtt), "calendar": ("meeting.ics", calendar),
    "xml_jats": ("article.nxml", xml_jats), "mediawiki": ("article.wiki", mediawiki), "mhtml": ("saved.mhtml", mhtml),
    "epub": ("book.epub", epub),
}


def make(folder: Path, name: str) -> Path:
    file_name, maker = MAKERS[name]
    path = folder / file_name
    maker(path)
    return path
