"""MCP stdio server exposing the Thunderbird mail tools.

Lazy-loads the profile/credentials on first use so the server starts even if
Thunderbird config is briefly unavailable, and so a bad credentials file
surfaces as a tool error rather than a crash on launch.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from . import config, sender
from .registry import IdentityRegistry
from .store import MailStore

mcp = FastMCP("tbird")

_state: dict[str, Any] = {}


def _store() -> MailStore:
    if "store" not in _state:
        profile = config.discover_profile(config.prefs_path())
        _state["profile"] = profile
        _state["store"] = MailStore(profile)
    return _state["store"]


def _registry() -> IdentityRegistry:
    if "registry" not in _state:
        if "profile" not in _state:
            _store()
        creds = config.load_credentials()
        _state["registry"] = IdentityRegistry(_state["profile"], creds)
    return _state["registry"]


def _reset() -> None:
    _state.clear()


# --------------------------------------------------------------------------
# Read / search
# --------------------------------------------------------------------------


@mcp.tool()
def list_accounts() -> list[dict]:
    """List incoming mail accounts discovered from Thunderbird (with their on-disk store)."""
    return [
        {"email": a.email, "host": a.hostname, "store_dir": str(a.store_dir)}
        for a in _store().accounts()
    ]


@mcp.tool()
def list_folders(account: str) -> list[str]:
    """List mbox folder names for an account (by email address)."""
    return _store().folders(account)


@mcp.tool()
def search_mail(
    account: str | None = None,
    folder: str = "INBOX",
    since: str | None = None,
    before: str | None = None,
    from_address: str | None = None,
    to_address: str | None = None,
    subject: str | None = None,
    body: str | None = None,
    has_attachment: bool | None = None,
    limit: int = 50,
) -> list[dict]:
    """Search a folder's mbox.

    Filters are ANDed and case-insensitive substring matches. ``since``/``before``
    take ISO dates (YYYY-MM-DD). Without ``account``, searches every account's
    ``folder``. Returns summaries with an opaque ``id`` for read/extract.
    Note: searching a very large folder streams the whole file and can take a
    few seconds; narrow with ``account`` and a tight ``limit`` when possible.
    """
    return _store().search(
        account=account,
        folder=folder,
        since=since,
        before=before,
        from_=from_address,
        to=to_address,
        subject=subject,
        body=body,
        has_attachment=has_attachment,
        limit=limit,
    )


@mcp.tool()
def read_message(message_id: str, prefer_html: bool = False) -> dict:
    """Read one message by its ``id`` (from search_mail): headers + decoded body."""
    return _store().read(message_id, prefer_html=prefer_html)


@mcp.tool()
def list_attachments(message_id: str) -> list[str]:
    """List attachment filenames on a message."""
    return _store().list_attachments(message_id)


@mcp.tool()
def extract_attachments(message_id: str, dest_dir: str) -> dict:
    """Save a message's attachments to ``dest_dir``; returns the written file paths."""
    paths = _store().extract_attachments(message_id, dest_dir)
    return {"written": paths, "count": len(paths)}


# --------------------------------------------------------------------------
# Send identities
# --------------------------------------------------------------------------


@mcp.tool()
def list_identities() -> list[dict]:
    """List send-from identities and whether each can send right now."""
    out = []
    for i in _registry().list():
        out.append(
            {
                "from": i.from_addr,
                "name": i.full_name,
                "transport": i.transport_kind,
                "smtp_host": i.smtp_host,
                "auth_login": i.auth_login,
                "available": i.available,
                "reason": i.reason,
            }
        )
    return out


@mcp.tool()
def send_mail(
    from_address: str,
    to: str,
    subject: str,
    body: str,
    cc: str | None = None,
    bcc: str | None = None,
    html: str | None = None,
    attachments: list[str] | None = None,
    dry_run: bool = True,
) -> dict:
    """Send mail from one of your identities (SMTP), then file a copy in Sent.

    ``from_address`` must be a configured identity (see list_identities).
    Multiple recipients may be comma-separated. Hotmail/Outlook send is not
    available in v1 and returns a clear error.

    SAFETY: ``dry_run`` defaults to True — it returns a preview without sending.
    Pass ``dry_run=False`` to actually send.
    """
    return sender.send(
        _registry(),
        from_addr=from_address,
        to=to,
        subject=subject,
        body=body,
        cc=cc,
        bcc=bcc,
        html=html,
        attachments=attachments,
        dry_run=dry_run,
    )


@mcp.tool()
def reload_config() -> dict:
    """Re-read Thunderbird prefs.js and credentials.toml (after editing either)."""
    _reset()
    s = _store()
    r = _registry()
    return {"accounts": len(s.accounts()), "identities": len(r.list())}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
