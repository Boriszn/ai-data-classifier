"""Text extraction for PDF/DOCX with conditional OCR."""

import io
import zipfile
from typing import List, Tuple

from .config import DocIntConfig
from .docint_ocr import ocr_read


def _ct_for_image(filename: str) -> str:
    n = filename.lower()
    if n.endswith(".png"):
        return "image/png"
    if n.endswith(".jpg") or n.endswith(".jpeg"):
        return "image/jpeg"
    if n.endswith(".tif") or n.endswith(".tiff"):
        return "image/tiff"
    if n.endswith(".bmp"):
        return "image/bmp"
    if n.endswith(".heif") or n.endswith(".heic"):
        return "image/heif"
    return "application/octet-stream"


def extract_pdf_text_layer(pdf_bytes: bytes, max_pages: int = 50) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pdf_bytes))
        parts: List[str] = []
        for p in reader.pages[:max_pages]:
            t = p.extract_text() or ""
            if t.strip():
                parts.append(t)
        return "\n".join(parts).strip()
    except Exception:
        return ""


def extract_docx_text_layer(docx_bytes: bytes) -> str:
    try:
        import docx
        d = docx.Document(io.BytesIO(docx_bytes))
        parts = [p.text for p in d.paragraphs if p.text and p.text.strip()]
        return "\n".join(parts).strip()
    except Exception:
        return ""


def extract_docx_images(docx_bytes: bytes) -> List[Tuple[str, bytes]]:
    out: List[Tuple[str, bytes]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as z:
            for name in z.namelist():
                if name.lower().startswith("word/media/"):
                    out.append((name.split("/")[-1], z.read(name)))
    except Exception:
        return []
    return out


def extract_text_conditional_ocr(file_name: str, file_bytes: bytes, docint: DocIntConfig) -> Tuple[str, List[str]]:
    reasons: List[str] = []
    n = (file_name or "").lower()

    if n.endswith(".pdf"):
        text = extract_pdf_text_layer(file_bytes)
        reasons.append("text_layer_pdf")
        if len(text.strip()) >= docint.min_text_chars:
            reasons.append("ocr_skipped_text_sufficient")
            return text, reasons

        ocr_text = ocr_read(
            endpoint=docint.endpoint,
            key=docint.key,
            api_version=docint.api_version,
            content_bytes=file_bytes,
            content_type="application/pdf",
            timeout_sec=docint.timeout_sec,
            max_poll_sec=docint.max_poll_sec,
        )
        reasons.append("ocr_pdf_docint")
        return (ocr_text or text), reasons

    if n.endswith(".docx"):
        text = extract_docx_text_layer(file_bytes)
        reasons.append("text_layer_docx")
        if len(text.strip()) >= docint.min_text_chars:
            reasons.append("ocr_skipped_text_sufficient")
            return text, reasons

        images = extract_docx_images(file_bytes)
        if not images:
            reasons.append("ocr_docx_no_images_found")
            return text, reasons

        ocr_parts: List[str] = []
        for img_name, img_bytes in images:
            ct = _ct_for_image(img_name)
            try:
                t = ocr_read(
                    endpoint=docint.endpoint,
                    key=docint.key,
                    api_version=docint.api_version,
                    content_bytes=img_bytes,
                    content_type=ct,
                    timeout_sec=docint.timeout_sec,
                    max_poll_sec=docint.max_poll_sec,
                )
                if t.strip():
                    ocr_parts.append(t.strip())
            except Exception:
                continue

        combined = "\n".join([text.strip(), "\n".join(ocr_parts)]).strip()
        reasons.append("ocr_docx_images_docint")
        return combined, reasons

    return "", ["unsupported_extension"]
