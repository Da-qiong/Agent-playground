"""Run ONLY in restricted PDF containers. Emits one bounded JSON response."""

import hashlib
import io
import json
import logging
import os
import re
import stat
import sys

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.CRITICAL)


def fail(code, message, data=None):
    return {"ok": False, "data": data, "error": {"code": code, "message": message}}


def extract(file_id, expected_hash, start, count):
    if not re.fullmatch(r"file_[0-9a-f]{32}", file_id):
        return fail("INVALID_ARGUMENTS", "Invalid file ID")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash) or not 1 <= start <= 100 or not 1 <= count <= 3:
        return fail("INVALID_ARGUMENTS", "Invalid page range or digest")
    try:
        descriptor = os.open("/workspace/" + file_id + ".pdf", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return fail("UNSUPPORTED_FILE_TYPE", "Only regular PDF files are accepted")
            raw = stream.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            return fail("FILE_TOO_LARGE", "PDF exceeds 2 MiB")
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            return fail("DOCUMENT_CHANGED", "PDF content differs from the imported snapshot")
        reader = PdfReader(io.BytesIO(raw), strict=True)
        if reader.is_encrypted:
            return fail("ENCRYPTED_DOCUMENT", "Encrypted PDFs are not supported")
        total = len(reader.pages)
        if total > 100:
            return fail("DOCUMENT_LIMIT_EXCEEDED", "PDF exceeds 100 pages")
        if not 1 <= start <= total:
            return fail("INVALID_ARGUMENTS", "Requested page is outside the document")
        pages = []
        for index in range(start - 1, min(total, start - 1 + count)):
            text = reader.pages[index].extract_text() or ""
            warnings = []
            if not text.strip():
                warnings.append("No extractable text; page may be blank or require OCR")
            truncated = len(text) > 4096
            if truncated:
                warnings.append("Page text truncated at 4096 characters")
            pages.append({"page": index + 1, "method": "text_extraction", "text": text[:4096],
                          "text_truncated": truncated, "warnings": warnings})
        next_page = start + len(pages)
        data = {"file_id": file_id, "total_pages": total, "pages": pages,
                "has_more": next_page <= total, "next_page": next_page if next_page <= total else None}
        if not any(page["text"].strip() for page in pages):
            return fail("NO_EXTRACTABLE_TEXT", "Selected pages contain no extractable text; OCR may be needed", data)
        return {"ok": True, "data": data, "error": None}
    except OSError:
        return fail("FILE_ACCESS_ERROR", "Cannot open imported PDF without following links")
    except Exception:
        return fail("INVALID_DOCUMENT", "PDF parsing failed")


if __name__ == "__main__":
    try:
        response = extract(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    except (IndexError, ValueError):
        response = fail("INVALID_ARGUMENTS", "Invalid parser invocation")
    print(json.dumps(response, ensure_ascii=False))
