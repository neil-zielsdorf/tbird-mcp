"""Read/search service over the local mbox store.

Thin, testable layer the MCP server calls. Folder resolution maps an account
(by email) to its on-disk store directory, then to individual mbox files.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import mbox
from .config import Account, Profile

# Files in a store dir that are never mbox folders.
_SKIP_SUFFIXES = (".msf", ".dat", ".html", ".json")


class MailStore:
    def __init__(self, profile: Profile):
        self.profile = profile

    # -- account / folder discovery ----------------------------------------

    def accounts(self) -> list[Account]:
        return self.profile.accounts

    def _account(self, email: str) -> Account:
        a = self.profile.account_by_email(email)
        if a is None:
            known = ", ".join(x.email for x in self.profile.accounts)
            raise ValueError(f"unknown account '{email}'. Known: {known}")
        return a

    def folders(self, account_email: str) -> list[str]:
        a = self._account(account_email)
        if not a.store_dir.exists():
            return []
        out = []
        for p in sorted(a.store_dir.iterdir()):
            if not p.is_file():
                continue
            if p.suffix.lower() in _SKIP_SUFFIXES:
                continue
            if p.name.startswith("."):
                continue
            out.append(p.name)
        return out

    def _folder_path(self, account_email: str, folder: str) -> Path:
        a = self._account(account_email)
        p = a.store_dir / folder
        if not p.is_file():
            raise FileNotFoundError(f"no such folder '{folder}' in {a.store_dir}")
        return p

    # -- search ------------------------------------------------------------

    def search(
        self,
        *,
        account: str | None = None,
        folder: str = "INBOX",
        since: str | None = None,
        before: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        subject: str | None = None,
        body: str | None = None,
        has_attachment: bool | None = None,
        limit: int = 50,
    ) -> list[dict]:
        accounts = (
            [self._account(account)] if account else self.profile.accounts
        )
        since_dt = _parse_date(since)
        before_dt = _parse_date(before)
        need_full = bool(body) or has_attachment is not None
        results: list[dict] = []

        for a in accounts:
            try:
                path = self._folder_path(a.email, folder)
            except FileNotFoundError:
                continue
            for raw in mbox.iter_messages(path):
                # Fast path: match on headers only, parsing the MIME body tree
                # (needed for attachments/body) just for survivors.
                hmsg = raw.parse_headers()
                hdr = mbox.header_summary(hmsg)
                if from_ and from_.lower() not in hdr["from"].lower():
                    continue
                if to and to.lower() not in hdr["to"].lower():
                    continue
                if subject and subject.lower() not in hdr["subject"].lower():
                    continue
                dt = _hdr_date(hmsg)
                if since_dt and (dt is None or dt < since_dt):
                    continue
                if before_dt and (dt is None or dt >= before_dt):
                    continue

                atts = None
                if need_full:
                    fmsg = raw.parse()
                    atts = mbox.attachment_names(fmsg)
                    if has_attachment is True and not atts:
                        continue
                    if has_attachment is False and atts:
                        continue
                    if body:
                        _, text = mbox.best_body(fmsg)
                        if body.lower() not in text.lower():
                            continue

                results.append(
                    {
                        "id": mbox.make_id(a.email, folder, raw.offset),
                        "account": a.email,
                        "folder": folder,
                        "date": hdr["date"],
                        "from": hdr["from"],
                        "to": hdr["to"],
                        "subject": hdr["subject"],
                        "size": len(raw.raw),
                        # null = not scanned for attachments (header-only match);
                        # use read_message/list_attachments to inspect.
                        "attachments": atts,
                    }
                )
                if len(results) >= limit:
                    return results
        return results

    # -- single message ----------------------------------------------------

    def read(self, msg_id: str, prefer_html: bool = False) -> dict:
        account_email, folder, offset = mbox.parse_id(msg_id)
        path = self._folder_path(account_email, folder)
        raw = mbox.read_at(path, offset)
        msg = raw.parse()
        ctype, text = mbox.best_body(msg, prefer_html=prefer_html)
        hdr = mbox.header_summary(msg)
        return {
            "id": msg_id,
            "account": account_email,
            "folder": folder,
            **hdr,
            "cc": str(msg.get("Cc", "")),
            "body_content_type": ctype,
            "body": text,
            "attachments": mbox.attachment_names(msg),
        }

    def list_attachments(self, msg_id: str) -> list[str]:
        account_email, folder, offset = mbox.parse_id(msg_id)
        path = self._folder_path(account_email, folder)
        msg = mbox.read_at(path, offset).parse()
        return mbox.attachment_names(msg)

    def extract_attachments(self, msg_id: str, dest_dir: str) -> list[str]:
        account_email, folder, offset = mbox.parse_id(msg_id)
        path = self._folder_path(account_email, folder)
        msg = mbox.read_at(path, offset).parse()
        return mbox.extract_attachments(msg, Path(dest_dir).expanduser())


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        dt = datetime.strptime(value, "%Y-%m-%d")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _hdr_date(msg) -> datetime | None:
    val = msg.get("Date")
    if not val:
        return None
    try:
        dt = parsedate_to_datetime(val)
    except (TypeError, ValueError):
        return None
    if dt is not None and dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
