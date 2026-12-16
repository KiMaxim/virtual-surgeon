"""The macOS document converter on real files made with the Mac's own tools."""

import subprocess
import sys

import cv2
import numpy as np
import pytest

from virtual_surgeon.domain.uploads import UnsupportedFile

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS PDFKit, ImageIO and textutil")

REPORT = "DISCHARGE SUMMARY. Closed fracture of the left radius and ulna. Plate fixation on 26/11/2026."


def converter():
    from virtual_surgeon.infrastructure.documents.macos import MacDocumentConverter

    return MacDocumentConverter()


def text_pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with a real text layer (Helvetica), built by hand."""
    stream = "BT /F1 12 Tf 50 750 Td " + " ".join(f"({line}) Tj 0 -16 Td" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


def image_pdf(pages: int) -> bytes:
    """A 'scanned' PDF: pages that are only pictures, no text layer."""
    import importlib
    from typing import Any

    appkit: Any = importlib.import_module("AppKit")
    quartz: Any = importlib.import_module("Quartz")
    doc = quartz.PDFDocument.alloc().init()
    for i in range(pages):
        img = np.full((800, 600, 3), 255, np.uint8)
        cv2.putText(img, f"PAGE {i + 1}", (60, 400), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6)
        _, buf = cv2.imencode(".png", img)
        ns = appkit.NSImage.alloc().initWithData_(appkit.NSData.dataWithBytes_length_(buf.tobytes(), len(buf)))
        doc.insertPage_atIndex_(quartz.PDFPage.alloc().initWithImage_(ns), i)
    return bytes(doc.dataRepresentation())


def test_a_pdf_with_text_gives_its_text_and_a_picture_of_the_page():
    mime, pages = converter().convert(text_pdf(["DISCHARGE SUMMARY", "Plate fixation of the left radius"]), "letter.pdf")
    assert mime == "application/pdf" and len(pages) == 1
    assert "Plate fixation of the left radius" in (pages[0].text or "")
    assert pages[0].image_jpeg is not None and pages[0].image_jpeg[:2] == b"\xff\xd8"


def test_a_scanned_pdf_has_pictures_and_no_text_layer():
    _, pages = converter().convert(image_pdf(3), "scan.pdf")
    assert len(pages) == 3
    assert all(p.text is None and p.image_jpeg is not None for p in pages)


def test_a_pdf_with_too_many_pages_is_refused_plainly():
    from virtual_surgeon.domain.uploads import MAX_PAGES

    with pytest.raises(UnsupportedFile, match=f"up to {MAX_PAGES}"):
        converter().convert(image_pdf(MAX_PAGES + 1), "huge.pdf")


def test_a_word_document_is_read_as_text(tmp_path):
    src = tmp_path / "report.txt"
    src.write_text(REPORT, encoding="utf-8")
    subprocess.run(["/usr/bin/textutil", "-convert", "docx", str(src), "-output", str(tmp_path / "report.docx")], check=True)
    mime, pages = converter().convert((tmp_path / "report.docx").read_bytes(), "report.docx")
    assert mime.endswith("wordprocessingml.document")
    assert pages[0].image_jpeg is None and "Plate fixation on 26/11/2026" in (pages[0].text or "")


def test_an_iphone_heic_photo_becomes_a_jpeg(tmp_path):
    img = np.zeros((300, 400, 3), np.uint8)
    img[:, :200] = (0, 0, 255)
    cv2.imwrite(str(tmp_path / "p.jpg"), img)
    subprocess.run(["/usr/bin/sips", "-s", "format", "heic", str(tmp_path / "p.jpg"), "--out", str(tmp_path / "p.heic")],
                   check=True, capture_output=True)
    mime, pages = converter().convert((tmp_path / "p.heic").read_bytes(), "IMG_0001.HEIC")
    assert "heic" in mime and len(pages) == 1
    jpeg = pages[0].image_jpeg
    assert jpeg is not None
    decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None and decoded.shape[:2] == (300, 400)


def test_plain_text_from_windows_in_russian_is_decoded():
    _, pages = converter().convert("Выписка: перелом лучевой кости".encode("cp1251"), "note.txt")
    assert pages[0].text == "Выписка: перелом лучевой кости"


def test_an_unknown_format_is_refused_with_the_list_of_formats():
    with pytest.raises(UnsupportedFile, match="I can read PDF"):
        converter().convert(b"\x00\x01binary-junk" * 50, "data.bin")
