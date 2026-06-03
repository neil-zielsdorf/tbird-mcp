"""Configuration discovery.

Two sources of truth:

* Thunderbird ``prefs.js`` — auto-discovers incoming accounts (mbox store
  locations), send identities (From addresses), and outgoing SMTP servers.
  This is *read only*; we never write to the Thunderbird profile.
* ``credentials.toml`` — a user-managed file (chmod 600, outside any repo)
  holding the app passwords. Thunderbird's own secret store (NSS / key4.db)
  is deliberately NOT scraped — it is fragile and changes on every token
  refresh.

Nothing here ever logs a secret.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# prefs.js parsing
# ---------------------------------------------------------------------------

_PREF_RE = re.compile(r'user_pref\("([^"]+)",\s*(.*?)\);\s*$')


def _coerce(raw: str):
    raw = raw.strip()
    if raw == "true":
        return True
    if raw == "false":
        return False
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        # Thunderbird stores JS string escapes; the only ones that matter here
        # are \" and \\.
        return raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    try:
        return int(raw)
    except ValueError:
        return raw


def parse_prefs(prefs_path: Path) -> dict[str, object]:
    """Parse a Thunderbird ``prefs.js`` into a flat ``{pref_name: value}`` dict."""
    prefs: dict[str, object] = {}
    text = prefs_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        m = _PREF_RE.match(line.strip())
        if m:
            prefs[m.group(1)] = _coerce(m.group(2))
    return prefs


# ---------------------------------------------------------------------------
# Discovered objects
# ---------------------------------------------------------------------------


@dataclass
class Account:
    """An incoming account whose mail lives on disk as mbox files."""

    server_key: str          # e.g. "server6"
    email: str               # userName, e.g. "you@example.com"
    hostname: str            # imap host, e.g. "imap.migadu.com"
    store_dir: Path          # directory holding the mbox files
    imap_port: int = 993


@dataclass
class SmtpServer:
    smtp_key: str            # e.g. "smtp1"
    hostname: str
    username: str
    port: int = 465


@dataclass
class Identity:
    """A From address you can send as."""

    id_key: str              # e.g. "id1"
    email: str               # useremail
    full_name: str
    smtp_key: str            # which SmtpServer it sends through


@dataclass
class Profile:
    accounts: list[Account] = field(default_factory=list)
    identities: list[Identity] = field(default_factory=list)
    smtp_servers: dict[str, SmtpServer] = field(default_factory=dict)

    def account_by_email(self, email: str) -> Account | None:
        for a in self.accounts:
            if a.email.lower() == email.lower():
                return a
        return None

    def identity_by_email(self, email: str) -> Identity | None:
        for i in self.identities:
            if i.email.lower() == email.lower():
                return i
        return None


def _server_keys(prefs: dict, kind: str) -> set[str]:
    keys = set()
    pat = re.compile(rf"^mail\.{kind}\.([^.]+)\.")
    for name in prefs:
        m = pat.match(name)
        if m:
            keys.add(m.group(1))
    return keys


def discover_profile(prefs_path: Path) -> Profile:
    """Build a :class:`Profile` from a Thunderbird ``prefs.js``."""
    prefs = parse_prefs(prefs_path)
    prof = Profile()

    # --- incoming servers -> accounts (imap only; skip Local Folders / none) ---
    for key in sorted(_server_keys(prefs, "server")):
        base = f"mail.server.{key}"
        host = prefs.get(f"{base}.hostname")
        stype = prefs.get(f"{base}.type")
        directory = prefs.get(f"{base}.directory")
        username = prefs.get(f"{base}.userName")
        if stype not in ("imap", "pop3"):
            continue
        if not directory or not username:
            continue
        prof.accounts.append(
            Account(
                server_key=key,
                email=str(username),
                hostname=str(host),
                store_dir=Path(str(directory)),
                imap_port=int(prefs.get(f"{base}.port", 993) or 993),
            )
        )

    # --- outgoing smtp servers ---
    for key in sorted(_server_keys(prefs, "smtpserver")):
        base = f"mail.smtpserver.{key}"
        host = prefs.get(f"{base}.hostname")
        if not host:
            continue
        prof.smtp_servers[key] = SmtpServer(
            smtp_key=key,
            hostname=str(host),
            username=str(prefs.get(f"{base}.username", "")),
            port=int(prefs.get(f"{base}.port", 465) or 465),
        )

    # --- identities (From addresses) ---
    for key in sorted(_server_keys(prefs, "identity")):
        base = f"mail.identity.{key}"
        email = prefs.get(f"{base}.useremail")
        if not email:
            continue
        prof.identities.append(
            Identity(
                id_key=key,
                email=str(email),
                full_name=str(prefs.get(f"{base}.fullName", "")),
                smtp_key=str(prefs.get(f"{base}.smtpServer", "")),
            )
        )

    return prof


# ---------------------------------------------------------------------------
# Profile location
# ---------------------------------------------------------------------------


def default_thunderbird_root() -> Path:
    for cand in (
        Path.home() / ".thunderbird",
        Path.home() / ".icedove",
        Path.home() / ".var/app/org.mozilla.Thunderbird/.thunderbird",
    ):
        if cand.exists():
            return cand
    raise FileNotFoundError("No Thunderbird profile root found")


def resolve_profile_dir(root: Path | None = None) -> Path:
    """Return the active Thunderbird profile directory.

    Honours ``TBIRD_PROFILE`` (an absolute path) when set, otherwise reads
    ``profiles.ini`` and follows the ``Default=`` install pointer.
    """
    env = os.environ.get("TBIRD_PROFILE")
    if env:
        return Path(env)

    root = root or default_thunderbird_root()
    ini = root / "profiles.ini"
    chosen: str | None = None
    if ini.exists():
        section: dict[str, str] = {}
        sections: list[dict[str, str]] = []
        for line in ini.read_text(errors="replace").splitlines():
            line = line.strip()
            if line.startswith("["):
                section = {}
                sections.append(section)
            elif "=" in line:
                k, _, v = line.partition("=")
                section[k.strip()] = v.strip()
        # An [InstallXXXX] section's Default= points at the live profile path.
        for s in sections:
            if "Default" in s and "Path" not in s:
                chosen = s["Default"]
                break
        if chosen is None:
            # Fall back to the [ProfileN] flagged Default=1.
            for s in sections:
                if s.get("Default") == "1" and "Path" in s:
                    chosen = s["Path"]
                    break
        if chosen is None:
            for s in sections:
                if "Path" in s:
                    chosen = s["Path"]
                    break
    if chosen is None:
        raise FileNotFoundError(f"Could not determine active profile from {ini}")
    p = Path(chosen)
    return p if p.is_absolute() else root / p


def prefs_path(profile_dir: Path | None = None) -> Path:
    profile_dir = profile_dir or resolve_profile_dir()
    return profile_dir / "prefs.js"


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


@dataclass
class Mailbox:
    """A real authenticating mailbox (SMTP/IMAP login + password)."""

    login: str
    password: str
    smtp_host: str | None = None
    smtp_port: int | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    sent_folder: str | None = None


@dataclass
class Credentials:
    mailboxes: dict[str, Mailbox] = field(default_factory=dict)
    # from-address -> mailbox login it should authenticate as (for aliases)
    auth_map: dict[str, str] = field(default_factory=dict)

    def auth_login_for(self, from_addr: str) -> str:
        return self.auth_map.get(from_addr.lower(), from_addr.lower())

    def mailbox_for(self, from_addr: str) -> Mailbox | None:
        return self.mailboxes.get(self.auth_login_for(from_addr))


def credentials_path() -> Path:
    env = os.environ.get("TBIRD_CREDENTIALS")
    if env:
        return Path(env)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "tbird-mcp" / "credentials.toml"


def load_credentials(path: Path | None = None) -> Credentials:
    path = path or credentials_path()
    creds = Credentials()
    if not path.exists():
        return creds
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for login, m in (data.get("mailbox") or {}).items():
        creds.mailboxes[login.lower()] = Mailbox(
            login=login,
            password=str(m.get("password", "")),
            smtp_host=m.get("smtp_host"),
            smtp_port=m.get("smtp_port"),
            imap_host=m.get("imap_host"),
            imap_port=m.get("imap_port"),
            sent_folder=m.get("sent_folder"),
        )
    # [identity."alias@dom"] auth_user = "real@dom"
    for addr, spec in (data.get("identity") or {}).items():
        if isinstance(spec, dict) and spec.get("auth_user"):
            creds.auth_map[addr.lower()] = str(spec["auth_user"]).lower()
    return creds
