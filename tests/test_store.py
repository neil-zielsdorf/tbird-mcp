"""Search/read service over a temp mbox store."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

import pytest

from tbird_mcp.config import Account, Profile
from tbird_mcp.store import MailStore

SEP = b"From - Mon Jan 05 09:00:00 2026\n"


def _msg(frm, subj, date, body="hi", pdf=None):
    m = EmailMessage()
    m["From"] = frm
    m["To"] = "you@example.com"
    m["Subject"] = subj
    m["Date"] = date
    m.set_content(body)
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="bill.pdf")
    return m.as_bytes()


@pytest.fixture
def store(tmp_path) -> MailStore:
    store_dir = tmp_path / "ImapMail" / "acct"
    store_dir.mkdir(parents=True)
    parts = [
        _msg("Acme Health <noreply@example.org>", "Explanation of Benefits", "Mon, 05 Jan 2026 09:00:00 -0800"),
        _msg("billing@example.org", "Your bill statement", "Wed, 12 Feb 2026 10:00:00 -0800",
             pdf=b"%PDF fake"),
        _msg("friend@example.net", "lunch?", "Sun, 15 Dec 2025 10:00:00 -0800"),
    ]
    data = bytearray()
    for p in parts:
        data += SEP + p + b"\n\n"
    (store_dir / "INBOX").write_bytes(bytes(data))
    # an unrelated .msf index that must be ignored
    (store_dir / "INBOX.msf").write_bytes(b"mork junk")

    prof = Profile()
    prof.accounts.append(Account("server1", "you@example.com", "imap.example.com", store_dir))
    return MailStore(prof)


def test_folders_ignores_msf(store):
    assert store.folders("you@example.com") == ["INBOX"]


def test_search_by_subject(store):
    res = store.search(subject="benefits")
    assert len(res) == 1
    assert "Explanation" in res[0]["subject"]


def test_search_since_filters_old(store):
    res = store.search(since="2026-01-01")
    subjects = {r["subject"] for r in res}
    assert "lunch?" not in subjects  # Dec 2025
    assert len(res) == 2


def test_search_has_attachment(store):
    res = store.search(has_attachment=True)
    assert len(res) == 1
    assert res[0]["attachments"] == ["bill.pdf"]


def test_read_and_extract_round_trip(store, tmp_path):
    hit = store.search(has_attachment=True)[0]
    full = store.read(hit["id"])
    assert "Your bill statement" == full["subject"]
    written = store.extract_attachments(hit["id"], str(tmp_path / "out"))
    assert len(written) == 1
    assert Path(written[0]).name == "bill.pdf"


def test_limit_respected(store):
    res = store.search(limit=1)
    assert len(res) == 1
