"""Generate tests/fixtures/sample.mbox deterministically.

Run:  python tests/make_fixture.py
Produces a small, realistic Thunderbird-style mbox: one plain message, one
with a PDF attachment, and one flagged deleted (must be skipped on read).
"""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

OUT = Path(__file__).parent / "fixtures" / "sample.mbox"
SEP = b"From - Mon Jan 05 09:00:00 2026\n"


def _msg(status: str, frm: str, subj: str, body: str, pdf: bytes | None = None) -> bytes:
    m = EmailMessage()
    m["X-Mozilla-Status"] = status
    m["From"] = frm
    m["To"] = "you@example.com"
    m["Subject"] = subj
    m["Date"] = "Mon, 05 Jan 2026 09:00:00 -0800"
    m.set_content(body)
    if pdf is not None:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="EOB-2026-01.pdf")
    return m.as_bytes()


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    parts = [
        _msg("0001", "Acme Health <noreply@example.org>", "Your Explanation of Benefits is Available Online",
             "Your EOB is ready to view."),
        _msg("0001", "billing@example.org", "Your bill statement is ready",
             "See attached statement.", pdf=b"%PDF-1.4 fake eob bytes\n%%EOF\n"),
        _msg("0009", "old@example.com", "Deleted statement", "this was deleted"),
    ]
    data = bytearray()
    for p in parts:
        data += SEP + p
        if not p.endswith(b"\n"):
            data += b"\n"
        data += b"\n"
    OUT.write_bytes(bytes(data))
    print(f"wrote {OUT} ({len(data)} bytes, {len(parts)} messages)")


if __name__ == "__main__":
    main()
