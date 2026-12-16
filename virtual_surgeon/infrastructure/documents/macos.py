"""Reads any uploaded document or image with macOS's own tools (implements ports.DocumentConverter).

- PDF: PDFKit gives each page's text layer and renders the page to a JPEG (a scan has no text layer; its picture
  is then read by the text recognition, like a photo).
- Images: ImageIO reads every format the Mac can open (JPEG, PNG, HEIC/HEIF, WebP, TIFF, GIF, BMP), turns the
  picture upright from its EXIF orientation and writes a JPEG.
- Word, RTF, OpenDocument, HTML: `textutil` (part of macOS) converts them to text. Plain text is decoded directly.

Nothing leaves the Mac. PyObjC builds its modules at runtime, so they are loaded as `Any` for the type checker.
"""

from __future__ import annotations

import importlib
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from virtual_surgeon.domain.uploads import MAX_PAGES, READABLE_FORMATS, PageContent, UnsupportedFile

MAX_SIDE_PX = 2048
PDF_RENDER_SIDE_PX = 1800  # enough for text recognition of a printed page
JPEG_QUALITY = 0.88
TEXTUTIL_FORMATS = {".doc": "application/msword",
                    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ".rtf": "application/rtf", ".odt": "application/vnd.oasis.opendocument.text",
                    ".html": "text/html", ".htm": "text/html", ".webarchive": "application/x-webarchive",
                    ".wordml": "application/msword"}
PLAIN_TEXT = {".txt": "text/plain", ".text": "text/plain", ".md": "text/markdown", ".csv": "text/csv"}
CANT_READ = f"I can't read this kind of file. I can read {READABLE_FORMATS}."


def _objc(name: str) -> Any:
    return importlib.import_module(name)


class MacDocumentConverter:
    def convert(self, data: bytes, file_name: str) -> tuple[str, list[PageContent]]:
        """(mime type, pages). Raises UnsupportedFile with a message for the patient."""
        if not data:
            raise UnsupportedFile("The file was empty.")
        suffix = Path(file_name).suffix.lower()
        if data.startswith(b"%PDF"):
            return "application/pdf", _pdf_pages(data)
        if suffix in TEXTUTIL_FORMATS or _looks_like_office(data, suffix):
            mime = TEXTUTIL_FORMATS.get(suffix, "application/octet-stream")
            return mime, [PageContent(None, _textutil(data, suffix if suffix in TEXTUTIL_FORMATS else ".docx"))]
        if suffix in PLAIN_TEXT:
            return PLAIN_TEXT[suffix], [PageContent(None, _decode_text(data))]
        image = _image_pages(data)
        if image is not None:
            return image
        raise UnsupportedFile(CANT_READ)


def _looks_like_office(data: bytes, suffix: str) -> bool:
    """A .docx without its extension is a zip with a word/ folder; an old .doc is an OLE file."""
    if suffix:
        return False
    return (data.startswith(b"PK") and b"word/" in data[:4000]) or data.startswith(b"\xd0\xcf\x11\xe0")


def _nsdata(data: bytes) -> Any:
    foundation = _objc("Foundation")
    return foundation.NSData.dataWithBytes_length_(data, len(data))


def _pdf_pages(data: bytes) -> list[PageContent]:
    quartz = _objc("Quartz")
    document = quartz.PDFDocument.alloc().initWithData_(_nsdata(data))
    if document is None:
        raise UnsupportedFile("This PDF is damaged or not a real PDF, so I can't open it.")
    if document.isLocked():
        raise UnsupportedFile("This PDF is protected by a password. Save a copy without the password and add that.")
    count = int(document.pageCount())
    if count == 0:
        raise UnsupportedFile("This PDF has no pages.")
    if count > MAX_PAGES:
        raise UnsupportedFile(f"This PDF has {count} pages; I read up to {MAX_PAGES}. Add the pages that matter as a shorter file.")
    pages = []
    for i in range(count):
        page = document.pageAtIndex_(i)
        text = str(page.string() or "").strip()
        pages.append(PageContent(_render_pdf_page(page), text or None))
    return pages


def _render_pdf_page(page: Any) -> bytes | None:
    quartz, appkit = _objc("Quartz"), _objc("AppKit")
    bounds = page.boundsForBox_(quartz.kPDFDisplayBoxMediaBox)
    width, height = float(bounds.size.width), float(bounds.size.height)
    if width <= 0 or height <= 0:
        return None
    scale = PDF_RENDER_SIDE_PX / max(width, height)
    image = page.thumbnailOfSize_forBox_(appkit.NSMakeSize(width * scale, height * scale), quartz.kPDFDisplayBoxMediaBox)
    tiff = image.TIFFRepresentation() if image is not None else None
    if tiff is None:
        return None
    rep = appkit.NSBitmapImageRep.imageRepWithData_(tiff)
    jpeg = rep.representationUsingType_properties_(appkit.NSBitmapImageFileTypeJPEG,
                                                   {appkit.NSImageCompressionFactor: JPEG_QUALITY})
    return bytes(jpeg) if jpeg is not None else None


def _image_pages(data: bytes) -> tuple[str, list[PageContent]] | None:
    """Every image format ImageIO reads; a multi-page TIFF gives several pages, an animated GIF its first frame."""
    quartz = _objc("Quartz")
    source = quartz.CGImageSourceCreateWithData(_nsdata(data), None)
    if source is None:
        return None
    count = int(quartz.CGImageSourceGetCount(source))
    uti = str(quartz.CGImageSourceGetType(source) or "")
    if count == 0 or not uti:
        return None
    if "gif" in uti:
        count = 1
    options = {
        quartz.kCGImageSourceCreateThumbnailFromImageAlways: True,
        quartz.kCGImageSourceCreateThumbnailWithTransform: True,  # upright, from the EXIF orientation
        quartz.kCGImageSourceThumbnailMaxPixelSize: MAX_SIDE_PX,
    }
    pages = []
    for i in range(min(count, MAX_PAGES)):
        image = quartz.CGImageSourceCreateThumbnailAtIndex(source, i, options)
        if image is not None:
            jpeg = _jpeg(image)
            if jpeg:
                pages.append(PageContent(jpeg, None))
    if not pages:
        return None
    return f"image/{uti.rsplit('.', 1)[-1]}", pages


def _jpeg(image: Any) -> bytes | None:
    quartz, foundation = _objc("Quartz"), _objc("Foundation")
    out = foundation.NSMutableData.data()
    dest = quartz.CGImageDestinationCreateWithData(out, "public.jpeg", 1, None)
    if dest is None:
        return None
    quartz.CGImageDestinationAddImage(dest, image, {quartz.kCGImageDestinationLossyCompressionQuality: JPEG_QUALITY})
    if not quartz.CGImageDestinationFinalize(dest):
        return None
    return bytes(out)


def _textutil(data: bytes, suffix: str) -> str:
    with tempfile.TemporaryDirectory(prefix="vs-doc-") as tmp:
        path = Path(tmp) / f"document{suffix}"
        path.write_bytes(data)
        path.chmod(0o600)
        try:
            done = subprocess.run(
                ["/usr/bin/textutil", "-convert", "txt", "-stdout", "-encoding", "UTF-8", str(path)],
                capture_output=True, timeout=60, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UnsupportedFile("I couldn't read this document. Try saving it as PDF and add that.") from exc
    if done.returncode != 0:
        raise UnsupportedFile("I couldn't read this document. Try saving it as PDF and add that.")
    return done.stdout.decode("utf-8", errors="replace").strip()


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
            if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text.strip()
        except UnicodeDecodeError:
            continue
    return data.decode("cp1251", errors="replace").strip()  # Russian files saved on Windows
