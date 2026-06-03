"""mbox streaming, deleted-message filtering, id round-trip, attachments."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from tbird_mcp import mbox

FIXTURE = Path(__file__).parent / "fixtures" / "sample.mbox"


def _mbox_bytes(messages: list[bytes]) -> bytes:
    out = bytearray()
    for m in messages:
        out += b"From - Mon Jan 01 00:00:00 2026\n"
        out += m
        if not m.endswith(b"\n"):
            out += b"\n"
        out += b"\n"
    return bytes(out)


def _write(tmp_path: Path, data: bytes) -> Path:
    p = tmp_path / "INBOX"
    p.write_bytes(data)
    return p


def test_iter_skips_deleted(tmp_path):
    live = b"X-Mozilla-Status: 0001\nFrom: a@x.com\nSubject: live\n\nhi\n"
    deleted = b"X-Mozilla-Status: 0009\nFrom: b@x.com\nSubject: gone\n\nbye\n"
    p = _write(tmp_path, _mbox_bytes([live, deleted]))

    subjects = [m.parse()["Subject"] for m in mbox.iter_messages(p)]
    assert subjects == ["live"]

    all_subjects = [m.parse()["Subject"] for m in mbox.iter_messages(p, include_deleted=True)]
    assert all_subjects == ["live", "gone"]


def test_imap_deleted_flag_filtered(tmp_path):
    msg = b"X-Mozilla-Status2: 00200000\nFrom: c@x.com\nSubject: imapdel\n\nx\n"
    p = _write(tmp_path, _mbox_bytes([msg]))
    assert list(mbox.iter_messages(p)) == []


def test_read_at_matches_iter(tmp_path):
    msgs = [
        b"From: a@x.com\nSubject: one\n\nbody one\n",
        b"From: b@x.com\nSubject: two\n\nbody two\n",
    ]
    p = _write(tmp_path, _mbox_bytes(msgs))
    items = list(mbox.iter_messages(p))
    assert len(items) == 2
    for it in items:
        again = mbox.read_at(p, it.offset)
        assert again.parse()["Subject"] == it.parse()["Subject"]


def test_body_text_not_split_by_from_in_body(tmp_path):
    # A line starting with "From " mid-body must not split the message,
    # because it is not preceded by a blank line.
    msg = b"From: a@x.com\nSubject: s\n\nFrom here on\nFrom the desk of X\n"
    p = _write(tmp_path, _mbox_bytes([msg]))
    items = list(mbox.iter_messages(p))
    assert len(items) == 1


def test_id_round_trip():
    mid = mbox.make_id("you@example.com", "INBOX", 12345)
    assert mbox.parse_id(mid) == ("you@example.com", "INBOX", 12345)


def test_attachments_extract(tmp_path):
    m = EmailMessage()
    m["From"] = "biller@x.com"
    m["Subject"] = "bill"
    m.set_content("see attached")
    m.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="eob.pdf")
    p = _write(tmp_path, _mbox_bytes([m.as_bytes()]))

    raw = next(iter(mbox.iter_messages(p)))
    msg = raw.parse()
    assert mbox.attachment_names(msg) == ["eob.pdf"]

    dest = tmp_path / "out"
    written = mbox.extract_attachments(msg, dest)
    assert len(written) == 1
    assert (dest / "eob.pdf").read_bytes() == b"%PDF-1.4 fake"


def test_safe_name_blocks_traversal():
    assert "/" not in mbox._safe_name("../../etc/passwd")
    assert ".." not in mbox._safe_name("a..b")


def test_fixture_parses():
    assert FIXTURE.exists(), "run tests/make_fixture.py to generate the fixture"
    live = [m.parse()["Subject"] for m in mbox.iter_messages(FIXTURE)]
    # the deleted message must not appear
    assert "Deleted statement" not in live
    assert any("Explanation of Benefits" in s for s in live)
