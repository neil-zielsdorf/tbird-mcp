"""prefs.js discovery + credentials parsing."""

from __future__ import annotations

from tbird_mcp import config

PREFS = '''\
user_pref("mail.server.server6.hostname", "outlook.office365.com");
user_pref("mail.server.server6.type", "imap");
user_pref("mail.server.server6.userName", "you@outlook.com");
user_pref("mail.server.server6.directory", "/home/you/.thunderbird/p/ImapMail/outlook.office365.com");
user_pref("mail.server.server8.hostname", "imap.migadu.com");
user_pref("mail.server.server8.type", "imap");
user_pref("mail.server.server8.userName", "you@example.com");
user_pref("mail.server.server8.directory", "/home/you/.thunderbird/p/ImapMail/imap.migadu.com");
user_pref("mail.server.server4.hostname", "Local Folders");
user_pref("mail.server.server4.type", "none");
user_pref("mail.smtpserver.smtp8.hostname", "smtp.migadu.com");
user_pref("mail.smtpserver.smtp8.username", "you@example.com");
user_pref("mail.smtpserver.smtp2.hostname", "smtp-mail.outlook.com");
user_pref("mail.smtpserver.smtp2.username", "you@outlook.com");
user_pref("mail.identity.id2.useremail", "you@outlook.com");
user_pref("mail.identity.id2.fullName", "Jane Doe");
user_pref("mail.identity.id2.smtpServer", "smtp2");
user_pref("mail.identity.id8.useremail", "you@example.com");
user_pref("mail.identity.id8.fullName", "Jane Doe");
user_pref("mail.identity.id8.smtpServer", "smtp8");
user_pref("mail.identity.id7.useremail", "team@example.com");
user_pref("mail.identity.id7.smtpServer", "smtp8");
'''


def test_discover_profile(tmp_path):
    p = tmp_path / "prefs.js"
    p.write_text(PREFS)
    prof = config.discover_profile(p)

    # Local Folders (type none) is excluded.
    emails = {a.email for a in prof.accounts}
    assert emails == {"you@outlook.com", "you@example.com"}

    assert len(prof.identities) == 3
    assert prof.smtp_servers["smtp8"].hostname == "smtp.migadu.com"
    assert prof.identity_by_email("you@example.com").smtp_key == "smtp8"


def test_credentials_alias_mapping(tmp_path):
    toml = '''
[mailbox."you@example.com"]
password = "app-pass-123"
imap_host = "imap.migadu.com"

[identity."team@example.com"]
auth_user = "you@example.com"
'''
    p = tmp_path / "credentials.toml"
    p.write_text(toml)
    creds = config.load_credentials(p)

    assert creds.auth_login_for("team@example.com") == "you@example.com"
    mb = creds.mailbox_for("team@example.com")
    assert mb is not None and mb.password == "app-pass-123"
    # a direct (non-alias) address authenticates as itself
    assert creds.auth_login_for("you@example.com") == "you@example.com"


def test_coerce_types():
    assert config._coerce("true") is True
    assert config._coerce("465") == 465
    assert config._coerce('"hello"') == "hello"
    assert config._coerce(r'"a\"b"') == 'a"b'
