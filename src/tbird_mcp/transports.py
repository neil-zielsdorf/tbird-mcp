"""Outgoing transports.

A transport knows how to put a built :class:`email.message.EmailMessage` on
the wire. v1 ships :class:`SmtpTransport`. :class:`GraphTransport` is the seam
for v2 (Microsoft Graph / OAuth2 for hotmail) — it raises a clear, actionable
error rather than half-working.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol


class TransportError(RuntimeError):
    pass


class Transport(Protocol):
    name: str

    def send(self, msg: EmailMessage, *, envelope_from: str, recipients: list[str]) -> None:
        ...


class SmtpTransport:
    name = "smtp"

    def __init__(self, host: str, port: int, login: str, password: str):
        self.host = host
        self.port = port
        self.login = login
        self.password = password

    def send(self, msg: EmailMessage, *, envelope_from: str, recipients: list[str]) -> None:
        ctx = ssl.create_default_context()
        try:
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, context=ctx, timeout=30) as s:
                    s.login(self.login, self.password)
                    s.send_message(msg, from_addr=envelope_from, to_addrs=recipients)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=30) as s:
                    s.ehlo()
                    s.starttls(context=ctx)
                    s.ehlo()
                    s.login(self.login, self.password)
                    s.send_message(msg, from_addr=envelope_from, to_addrs=recipients)
        except smtplib.SMTPAuthenticationError as e:
            raise TransportError(
                f"SMTP auth failed for {self.login} at {self.host}. "
                "Check the app password in credentials.toml. "
                "(Migadu/Zoho require a generated app password, not your login password.)"
            ) from e
        except (smtplib.SMTPException, OSError) as e:
            raise TransportError(f"SMTP send failed via {self.host}: {e}") from e


class GraphTransport:
    """v2 stub for hotmail/Outlook send via Microsoft Graph + OAuth2."""

    name = "graph"

    def __init__(self, from_addr: str):
        self.from_addr = from_addr

    def send(self, msg: EmailMessage, *, envelope_from: str, recipients: list[str]) -> None:
        raise TransportError(
            f"Sending as {self.from_addr} needs the Microsoft Graph transport, "
            "which is deferred to v2. Microsoft disabled basic SMTP auth for "
            "personal Outlook/hotmail accounts, so this requires an OAuth2 app "
            "registration. For now, reply from one of your Migadu/Zoho identities."
        )
