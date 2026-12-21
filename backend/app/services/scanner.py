"""Malware checks for customer uploads.

1. Built-in, always on: PDFs that contain active content (JavaScript, launch actions, embedded files,
   rich media or XFA forms) are rejected. Receipts and statements never need these, and they are the
   usual way a PDF attacks the person opening it. Names written in #hex escapes are decoded first.
2. ClamAV (clamd), when CLAMAV_HOST is set: the file is streamed with the INSTREAM command and rejected
   if any signature matches. UPLOAD_SCAN=required rejects uploads when the scanner is unreachable.

Limits: compressed object streams can hide PDF keywords from check 1, so ClamAV should be on in production.
"""

from __future__ import annotations

import re
import socket
import struct
from dataclasses import dataclass

from ..config import settings

PDF_ACTIVE = [b"/JavaScript", b"/JS", b"/Launch", b"/EmbeddedFile", b"/RichMedia", b"/XFA", b"/SubmitForm", b"/ImportData"]
_HEX = re.compile(rb"#([0-9A-Fa-f]{2})")


class Infected(ValueError):
    pass


class ScannerUnavailable(RuntimeError):
    pass


@dataclass
class ScanResult:
    status: str          # clean | not_scanned
    engine: str


def _pdf_names(data: bytes) -> bytes:
    return _HEX.sub(lambda m: bytes([int(m.group(1), 16)]), data)


def check_pdf(data: bytes) -> None:
    norm = _pdf_names(data)
    for key in PDF_ACTIVE:
        # a name ends at whitespace or a delimiter, so /JS must not match /JSomething
        if re.search(re.escape(key) + rb"(?=[\s/<>\[\]()%]|$)", norm):
            raise Infected(f"PDF contains active content ({key.decode()[1:]}), which is not allowed")


def clamd_scan(data: bytes, host: str, port: int, timeout: float = 20) -> str | None:
    """Return the signature name if infected, None if clean. Raises ScannerUnavailable."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 64 * 1024):
                chunk = data[i:i + 64 * 1024]
                s.sendall(struct.pack("!L", len(chunk)) + chunk)
            s.sendall(struct.pack("!L", 0))
            reply = b""
            while not reply.endswith(b"\0"):
                part = s.recv(4096)
                if not part:
                    break
                reply += part
    except OSError as exc:
        raise ScannerUnavailable(f"Virus scanner unreachable: {exc}") from exc
    text = reply.rstrip(b"\0").decode(errors="replace")       # "stream: OK" or "stream: Name FOUND"
    if text.endswith("OK"):
        return None
    if text.endswith("FOUND"):
        return text.split(":", 1)[1].rsplit("FOUND", 1)[0].strip()
    raise ScannerUnavailable(f"Unexpected scanner reply: {text[:120]}")


def scan(data: bytes, content_type: str) -> ScanResult:
    if content_type == "application/pdf":
        check_pdf(data)
    mode = settings.upload_scan
    if mode == "off" or (mode == "auto" and not settings.clamav_host):
        return ScanResult("not_scanned", "built-in checks only")
    if not settings.clamav_host:
        raise ScannerUnavailable("UPLOAD_SCAN=required but CLAMAV_HOST is not set")
    try:
        sig = clamd_scan(data, settings.clamav_host, settings.clamav_port)
    except ScannerUnavailable:
        if mode == "required":
            raise
        return ScanResult("not_scanned", "scanner unreachable")
    if sig:
        raise Infected(f"The file was blocked by the virus scanner ({sig})")
    return ScanResult("clean", "ClamAV")
