"""Identity registry: resolve a From address to a concrete transport.

Built from the discovered :class:`~tbird_mcp.config.Profile` (prefs.js) plus
the user's :class:`~tbird_mcp.config.Credentials`. The From address is the
key; the value carries everything :mod:`tbird_mcp.sender` needs to send and
to file a copy in the Sent folder.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import Credentials, Profile
from .transports import GraphTransport, SmtpTransport, Transport

# Hosts that require the (deferred) Graph transport rather than SMTP.
_GRAPH_HOSTS = ("outlook.office365.com", "smtp-mail.outlook.com", "smtp.office365.com")


def _needs_graph(host: str) -> bool:
    h = host.lower()
    return any(g in h for g in _GRAPH_HOSTS) or "hotmail" in h


@dataclass
class ResolvedIdentity:
    from_addr: str
    full_name: str
    transport_kind: str          # "smtp" | "graph"
    smtp_host: str | None
    smtp_port: int | None
    auth_login: str | None       # mailbox we authenticate as (alias-aware)
    imap_host: str | None
    imap_port: int
    sent_folder: str | None
    available: bool              # can we actually send right now?
    reason: str | None           # why not, if unavailable


class IdentityRegistry:
    def __init__(self, profile: Profile, credentials: Credentials):
        self.profile = profile
        self.credentials = credentials
        self._by_addr: dict[str, ResolvedIdentity] = {}
        self._build()

    def _build(self) -> None:
        for ident in self.profile.identities:
            smtp = self.profile.smtp_servers.get(ident.smtp_key)
            host = smtp.hostname if smtp else ""
            kind = "graph" if _needs_graph(host) else "smtp"

            auth_login = self.credentials.auth_login_for(ident.email)
            mbox = self.credentials.mailbox_for(ident.email)

            # Pick an IMAP host for the Sent copy: prefer an explicit override,
            # else the matching incoming account, else derive from the SMTP host.
            acct = self.profile.account_by_email(auth_login) or self.profile.account_by_email(ident.email)
            imap_host = (mbox.imap_host if mbox else None) or (acct.hostname if acct else None)
            imap_port = (mbox.imap_port if mbox and mbox.imap_port else None) or (acct.imap_port if acct else 993)

            available = True
            reason = None
            if kind == "graph":
                available = False
                reason = "hotmail/Outlook send is deferred to v2 (needs Microsoft Graph OAuth2)"
            elif mbox is None or not mbox.password:
                available = False
                reason = (
                    f"no credentials for '{auth_login}' in credentials.toml "
                    "(add a [mailbox.\"…\"] entry with an app password)"
                )

            self._by_addr[ident.email.lower()] = ResolvedIdentity(
                from_addr=ident.email,
                full_name=ident.full_name,
                transport_kind=kind,
                smtp_host=host or (mbox.smtp_host if mbox else None),
                smtp_port=(mbox.smtp_port if mbox and mbox.smtp_port else None) or (smtp.port if smtp else 465),
                auth_login=auth_login,
                imap_host=imap_host,
                imap_port=imap_port,
                sent_folder=(mbox.sent_folder if mbox else None),
                available=available,
                reason=reason,
            )

    def list(self) -> list[ResolvedIdentity]:
        return list(self._by_addr.values())

    def get(self, from_addr: str) -> ResolvedIdentity | None:
        return self._by_addr.get(from_addr.lower())

    def transport_for(self, ident: ResolvedIdentity) -> Transport:
        if ident.transport_kind == "graph":
            return GraphTransport(ident.from_addr)
        mbox = self.credentials.mailbox_for(ident.from_addr)
        password = mbox.password if mbox else ""
        host = ident.smtp_host or (mbox.smtp_host if mbox else None)
        return SmtpTransport(
            host=str(host),
            port=int(ident.smtp_port or 465),
            login=str(ident.auth_login),
            password=password,
        )
