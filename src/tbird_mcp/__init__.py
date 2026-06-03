"""Thunderbird-aware Mail MCP.

Reads mail from the local Thunderbird mbox store and sends mail over SMTP
from any configured send identity. Hotmail/Outlook send (Microsoft Graph)
is deferred to v2 via the transport-plugin seam in ``transports``.
"""

__version__ = "0.1.0"
