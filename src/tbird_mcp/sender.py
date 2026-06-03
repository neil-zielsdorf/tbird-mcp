"""Compose and send mail, then file a copy in the account's Sent folder.

Sending is a two-step affair that mirrors what Thunderbird does:

1. Hand the message to the resolved transport (SMTP in v1).
2. Best-effort IMAP ``APPEND`` to the Sent folder so the message shows up in
   Thunderbird like any other sent mail. A failure here never fails the send —
   the mail is already gone — it is reported as a warning.

``dry_run`` builds the full MIME message and returns a preview without touching
the network, so an automated reply can be reviewed before it goes out.
"""

from __future__ import annotations

import imaplib
import mimetypes
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid
from pathlib import Path

from .registry import IdentityRegistry, ResolvedIdentity
from .transports import TransportError

_SENT_CANDIDATES = ("Sent", "Sent Items", "Sent Mail", "INBOX.Sent")


def _addr_list(value: str | list[str] | None) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = [value]
    return [addr for _, addr in getaddresses(value) if addr]


def build_message(
    ident: ResolvedIdentity,
    *,
    to: str | list[str],
    subject: str,
    body: str,
    cc: str | list[str] | None = None,
    bcc: str | list[str] | None = None,
    html: str | None = None,
    attachments: list[str] | None = None,
) -> EmailMessage:
    msg = EmailMessage()
    from_disp = f"{ident.full_name} <{ident.from_addr}>" if ident.full_name else ident.from_addr
    msg["From"] = from_disp
    msg["To"] = ", ".join(_addr_list(to))
    if cc:
        msg["Cc"] = ", ".join(_addr_list(cc))
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    domain = ident.from_addr.split("@", 1)[-1] or None
    msg["Message-ID"] = make_msgid(domain=domain)

    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")

    for path_str in attachments or []:
        p = Path(path_str).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"attachment not found: {p}")
        ctype, _ = mimetypes.guess_type(p.name)
        maintype, _, subtype = (ctype or "application/octet-stream").partition("/")
        msg.add_attachment(
            p.read_bytes(), maintype=maintype, subtype=subtype or "octet-stream", filename=p.name
        )
    return msg


def _append_to_sent(ident: ResolvedIdentity, password: str, raw: bytes) -> str:
    """Best-effort IMAP APPEND. Returns the folder used or raises."""
    ctx = ssl.create_default_context()
    with imaplib.IMAP4_SSL(ident.imap_host, ident.imap_port, ssl_context=ctx) as M:
        M.login(ident.auth_login, password)
        folder = ident.sent_folder or _discover_sent(M)
        flags = r"(\Seen)"
        date = imaplib.Time2Internaldate(time.time())
        typ, data = M.append(_quote(folder), flags, date, raw)
        if typ != "OK":
            raise RuntimeError(f"APPEND to {folder} returned {typ}: {data}")
        return folder


def _discover_sent(M: imaplib.IMAP4_SSL) -> str:
    """Find the Sent folder, preferring the RFC 6154 \\Sent special-use flag."""
    try:
        typ, boxes = M.list()
        if typ == "OK":
            for b in boxes:
                line = b.decode(errors="replace") if isinstance(b, bytes) else str(b)
                if "\\Sent" in line:
                    # name is the last quoted token
                    if '"' in line:
                        return line.rsplit('"', 2)[-2]
                    return line.split()[-1]
    except imaplib.IMAP4.error:
        pass
    return "Sent"


def _quote(folder: str) -> str:
    return folder if folder.startswith('"') else f'"{folder}"'


def send(
    registry: IdentityRegistry,
    *,
    from_addr: str,
    to: str | list[str],
    subject: str,
    body: str,
    cc: str | list[str] | None = None,
    bcc: str | list[str] | None = None,
    html: str | None = None,
    attachments: list[str] | None = None,
    dry_run: bool = False,
) -> dict:
    ident = registry.get(from_addr)
    if ident is None:
        known = ", ".join(i.from_addr for i in registry.list())
        raise ValueError(f"unknown From address '{from_addr}'. Configured: {known}")

    msg = build_message(
        ident, to=to, subject=subject, body=body, cc=cc, bcc=bcc, html=html, attachments=attachments
    )
    recipients = _addr_list(to) + _addr_list(cc) + _addr_list(bcc)
    if not recipients:
        raise ValueError("no recipients (to/cc/bcc all empty)")

    preview = {
        "from": str(msg["From"]),
        "to": str(msg["To"]),
        "cc": str(msg.get("Cc", "")),
        "bcc": ", ".join(_addr_list(bcc)),
        "subject": subject,
        "transport": ident.transport_kind,
        "smtp_host": ident.smtp_host,
        "auth_login": ident.auth_login,
        "recipients": recipients,
        "attachments": [Path(a).name for a in (attachments or [])],
        "body_preview": body[:500],
    }

    if dry_run:
        return {"status": "dry_run", "would_send": preview}

    if not ident.available:
        raise TransportError(f"cannot send as {from_addr}: {ident.reason}")

    transport = registry.transport_for(ident)
    transport.send(msg, envelope_from=ident.from_addr, recipients=recipients)

    result = {"status": "sent", "sent": preview, "sent_copy": None, "warning": None}

    # File a copy in Sent (best effort).
    mbox = registry.credentials.mailbox_for(from_addr)
    if mbox and ident.imap_host:
        try:
            folder = _append_to_sent(ident, mbox.password, msg.as_bytes())
            result["sent_copy"] = folder
        except Exception as e:  # noqa: BLE001 — never fail a completed send
            result["warning"] = f"sent, but could not file a copy in Sent: {e}"
    else:
        result["warning"] = "sent, but no IMAP details to file a copy in Sent"

    return result
