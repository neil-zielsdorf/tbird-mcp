"""Identity resolution and send orchestration (transport + IMAP mocked)."""

from __future__ import annotations

import pytest

from tbird_mcp import sender
from tbird_mcp.config import (
    Account,
    Credentials,
    Identity,
    Mailbox,
    Profile,
    SmtpServer,
)
from tbird_mcp.registry import IdentityRegistry
from tbird_mcp.transports import TransportError


def _profile() -> Profile:
    p = Profile()
    p.accounts.append(
        Account("server8", "you@example.com", "imap.migadu.com", None)  # type: ignore[arg-type]
    )
    p.smtp_servers["smtp8"] = SmtpServer("smtp8", "smtp.migadu.com", "you@example.com", 465)
    p.smtp_servers["smtp2"] = SmtpServer("smtp2", "smtp-mail.outlook.com", "you@outlook.com", 465)
    p.identities.append(Identity("id8", "you@example.com", "Jane Doe", "smtp8"))
    p.identities.append(Identity("id7", "team@example.com", "Team", "smtp8"))
    p.identities.append(Identity("id2", "you@outlook.com", "Jane Doe", "smtp2"))
    return p


def _creds() -> Credentials:
    c = Credentials()
    c.mailboxes["you@example.com"] = Mailbox(
        login="you@example.com",
        password="app-pass",
        imap_host="imap.migadu.com",
        imap_port=993,
    )
    c.auth_map["team@example.com"] = "you@example.com"
    return c


def _registry() -> IdentityRegistry:
    return IdentityRegistry(_profile(), _creds())


def test_registry_classifies_transports():
    reg = _registry()
    by = {i.from_addr: i for i in reg.list()}
    assert by["you@example.com"].transport_kind == "smtp"
    assert by["you@example.com"].available is True
    assert by["you@outlook.com"].transport_kind == "graph"
    assert by["you@outlook.com"].available is False


def test_alias_authenticates_as_real_mailbox():
    reg = _registry()
    ident = reg.get("team@example.com")
    assert ident.available is True
    assert ident.auth_login == "you@example.com"
    t = reg.transport_for(ident)
    assert t.login == "you@example.com"
    assert t.password == "app-pass"


def test_dry_run_does_not_send(monkeypatch):
    reg = _registry()
    called = {"sent": False}

    def boom(*a, **k):
        called["sent"] = True
        raise AssertionError("must not send on dry_run")

    monkeypatch.setattr("tbird_mcp.transports.SmtpTransport.send", boom)
    res = sender.send(
        reg,
        from_addr="you@example.com",
        to="biller@example.org",
        subject="Re: your invoice",
        body="Paid, thanks.",
        dry_run=True,
    )
    assert res["status"] == "dry_run"
    assert res["would_send"]["auth_login"] == "you@example.com"
    assert called["sent"] is False


def test_send_calls_transport_and_files_sent(monkeypatch):
    reg = _registry()
    sent = {}

    def fake_send(self, msg, *, envelope_from, recipients):
        sent["from"] = envelope_from
        sent["recipients"] = recipients
        sent["subject"] = msg["Subject"]

    appended = {}

    def fake_append(ident, password, raw):
        appended["folder"] = "Sent"
        appended["login"] = ident.auth_login
        return "Sent"

    monkeypatch.setattr("tbird_mcp.transports.SmtpTransport.send", fake_send)
    monkeypatch.setattr("tbird_mcp.sender._append_to_sent", fake_append)

    res = sender.send(
        reg,
        from_addr="you@example.com",
        to="biller@example.org, also@example.org",
        cc="cc@example.org",
        subject="Re: your invoice",
        body="Paid, thanks.",
        dry_run=False,
    )
    assert res["status"] == "sent"
    assert res["sent_copy"] == "Sent"
    assert set(sent["recipients"]) == {"biller@example.org", "also@example.org", "cc@example.org"}
    assert appended["login"] == "you@example.com"


def test_send_as_graph_identity_rejected(monkeypatch):
    reg = _registry()
    monkeypatch.setattr("tbird_mcp.transports.SmtpTransport.send", lambda *a, **k: None)
    with pytest.raises(TransportError):
        sender.send(
            reg,
            from_addr="you@outlook.com",
            to="x@example.org",
            subject="hi",
            body="hi",
            dry_run=False,
        )


def test_send_failed_append_still_reports_sent(monkeypatch):
    reg = _registry()
    monkeypatch.setattr("tbird_mcp.transports.SmtpTransport.send", lambda *a, **k: None)

    def bad_append(*a, **k):
        raise RuntimeError("imap down")

    monkeypatch.setattr("tbird_mcp.sender._append_to_sent", bad_append)
    res = sender.send(
        reg,
        from_addr="you@example.com",
        to="x@example.org",
        subject="hi",
        body="hi",
        dry_run=False,
    )
    assert res["status"] == "sent"
    assert "could not file a copy" in res["warning"]


def test_unknown_from_rejected():
    reg = _registry()
    with pytest.raises(ValueError):
        sender.send(reg, from_addr="nobody@example.org", to="x@example.org", subject="s", body="b")
