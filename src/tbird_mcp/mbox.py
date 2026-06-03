"""Streaming reader for Thunderbird mbox folders.

Thunderbird stores each folder as a single flat mbox file (no extension);
``<folder>.msf`` is a Mork index we deliberately ignore. Messages are
separated by a ``From `` line. We never load a whole folder into memory:
:func:`iter_messages` yields one message's bytes at a time, and
:func:`read_at` seeks directly to a known byte offset so re-reading a single
message out of a 2 GB file is O(message), not O(file).

Deleted-but-not-yet-compacted messages are skipped via the Thunderbird
``X-Mozilla-Status``/``X-Mozilla-Status2`` flags.
"""

from __future__ import annotations

import base64
import email
import email.policy
import re
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterator

# Thunderbird message flags (X-Mozilla-Status)
MSG_FLAG_EXPUNGED = 0x0008
# X-Mozilla-Status2
MSG_FLAG_IMAP_DELETED = 0x00200000

_FROM = b"From "
# An mbox separator is a postmark line: ``From <sender> <asctime>``. Requiring
# the asctime's HH:MM:SS distinguishes a real separator from a body line that
# merely starts with "From " (e.g. "From the desk of ..."). Thunderbird writes
# ``From - Mon Jan 01 00:00:00 2026``.
_POSTMARK = re.compile(rb"^From .*\d{2}:\d{2}:\d{2}")
# The strict email.policy.default parser raises on malformed structured headers
# (e.g. some Microsoft Message-IDs) — fatal across a real 14k-message inbox.
# compat32 is tolerant: it returns raw header strings and never crashes on
# parse. We decode RFC 2047 words ourselves where it matters for display.
_POLICY = email.policy.compat32


def _is_separator(line: bytes, prev_blank: bool) -> bool:
    return prev_blank and line.startswith(_FROM) and _POSTMARK.match(line) is not None


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (ValueError, LookupError, UnicodeDecodeError):
        return value


@dataclass
class RawMessage:
    offset: int
    raw: bytes

    def parse(self) -> Message:
        return email.message_from_bytes(self.raw, policy=_POLICY)

    def header_bytes(self) -> bytes:
        idx = self.raw.find(b"\r\n\r\n")
        if idx == -1:
            idx = self.raw.find(b"\n\n")
        return self.raw if idx == -1 else self.raw[:idx]

    def parse_headers(self) -> Message:
        """Parse only the header block — skips building the MIME body tree.

        Much faster than :meth:`parse` when scanning large folders for header
        matches; cannot report attachments or body (use :meth:`parse` for that).
        """
        return email.message_from_bytes(self.header_bytes(), policy=_POLICY)


def _is_deleted(raw_header: bytes) -> bool:
    """Cheap header-only check for the Thunderbird delete flags."""
    for line in raw_header.split(b"\n", 200):
        low = line[:18].lower()
        if low.startswith(b"x-mozilla-status2:"):
            try:
                if int(line.split(b":", 1)[1].strip(), 16) & MSG_FLAG_IMAP_DELETED:
                    return True
            except ValueError:
                pass
        elif low.startswith(b"x-mozilla-status:"):
            try:
                if int(line.split(b":", 1)[1].strip(), 16) & MSG_FLAG_EXPUNGED:
                    return True
            except ValueError:
                pass
        elif line in (b"", b"\r"):
            break
    return False


def iter_messages(path: Path, include_deleted: bool = False) -> Iterator[RawMessage]:
    """Yield each message in an mbox file as :class:`RawMessage`.

    Bounded memory: only the current message is held. The ``From `` separator
    line is not included in the yielded bytes.
    """
    with open(path, "rb") as f:
        offset = 0
        msg_start: int | None = None
        buf = bytearray()
        prev_blank = True
        for line in f:
            is_sep = _is_separator(line, prev_blank)
            if is_sep:
                if msg_start is not None:
                    if include_deleted or not _is_deleted(bytes(buf)):
                        yield RawMessage(msg_start, bytes(buf))
                msg_start = offset
                buf = bytearray()
            else:
                buf += line
            prev_blank = line in (b"\n", b"\r\n")
            offset += len(line)
        if msg_start is not None and buf:
            if include_deleted or not _is_deleted(bytes(buf)):
                yield RawMessage(msg_start, bytes(buf))


def read_at(path: Path, offset: int) -> RawMessage:
    """Read exactly the one message starting at ``offset``."""
    with open(path, "rb") as f:
        f.seek(offset)
        first = f.readline()
        if first.startswith(_FROM):
            start = offset + len(first)
        else:
            start = offset
            f.seek(offset)
        buf = bytearray()
        prev_blank = True
        while True:
            line = f.readline()
            if not line:
                break
            if _is_separator(line, prev_blank):
                break
            buf += line
            prev_blank = line in (b"\n", b"\r\n")
        return RawMessage(start, bytes(buf))


# ---------------------------------------------------------------------------
# Message ids: opaque, encode account + folder + byte offset
# ---------------------------------------------------------------------------


def make_id(account_email: str, folder: str, offset: int) -> str:
    payload = f"{account_email}\x1f{folder}\x1f{offset}".encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def parse_id(msg_id: str) -> tuple[str, str, int]:
    pad = "=" * (-len(msg_id) % 4)
    payload = base64.urlsafe_b64decode(msg_id + pad).decode("utf-8")
    account_email, folder, offset = payload.split("\x1f")
    return account_email, folder, int(offset)


# ---------------------------------------------------------------------------
# Attachment helpers
# ---------------------------------------------------------------------------


def attachment_names(msg: Message) -> list[str]:
    names = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        fn = part.get_filename()
        disp = (part.get_content_disposition() or "").lower()
        if fn or disp == "attachment":
            names.append(_decode(fn) if fn else f"(unnamed {part.get_content_type()})")
    return names


def extract_attachments(msg: Message, dest_dir: Path) -> list[str]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    seen: set[str] = set()
    for part in msg.walk():
        if part.is_multipart():
            continue
        fn = part.get_filename()
        disp = (part.get_content_disposition() or "").lower()
        if not fn and disp != "attachment":
            continue
        fn = _safe_name(_decode(fn) if fn else f"unnamed-{part.get_content_type().replace('/', '_')}")
        # de-dupe colliding filenames
        candidate = fn
        i = 1
        while candidate in seen:
            stem, dot, ext = fn.rpartition(".")
            candidate = f"{stem}-{i}{dot}{ext}" if dot else f"{fn}-{i}"
            i += 1
        seen.add(candidate)
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        out = dest_dir / candidate
        out.write_bytes(payload)
        written.append(str(out))
    return written


def _safe_name(name: str) -> str:
    name = name.replace("\x00", "").strip().lstrip("/")
    bad = '/\\:\n\r\t'
    for ch in bad:
        name = name.replace(ch, "_")
    name = name.replace("..", "_")
    return name or "attachment"


def _part_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except (LookupError, ValueError):
        return payload.decode("utf-8", errors="replace")


def best_body(msg: Message, prefer_html: bool = False) -> tuple[str, str]:
    """Return ``(content_type, text)`` for the best matching body part.

    Manual walk (compat32 has no ``get_body``): prefer text/plain, fall back to
    text/html, skipping attachment parts.
    """
    want = "text/html" if prefer_html else "text/plain"
    fallback = "text/plain" if prefer_html else "text/html"
    found: dict[str, str] = {}
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disp = (part.get_content_disposition() or "").lower()
        if disp == "attachment" or ctype not in ("text/plain", "text/html"):
            continue
        if ctype not in found:
            found[ctype] = _part_text(part)
    for ct in (want, fallback):
        if ct in found:
            return (ct, found[ct])
    return ("text/plain", "")


def header_summary(msg: Message) -> dict:
    raw_date = msg.get("Date")
    date = None
    try:
        dt = parsedate_to_datetime(raw_date) if raw_date else None
        date = dt.isoformat() if dt else None
    except (TypeError, ValueError):
        date = raw_date
    return {
        "date": date,
        "from": _decode(msg.get("From", "")),
        "to": _decode(msg.get("To", "")),
        "subject": _decode(msg.get("Subject", "")),
        "message_id": str(msg.get("Message-ID", "") or ""),
    }
