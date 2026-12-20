"""Secret redaction shared by the server (job logs) and the worker (yt-dlp messages).

No yt_dlp import: the server process uses this module too (security review S-09).
"""

from __future__ import annotations

import re

# Header name, optional closing quote (dict or JSON dumps: {'Cookie': 'x'}), `:` or `=`,
# then the rest of the line.
_SECRET_HEADER_RE = re.compile(r"(?i)\b(cookie|set-cookie|authorization)\b[\"']?\s*[:=]\s*[^\n]*")


def redact_secrets(text: str) -> str:
    """Replace the value of Cookie, Set-Cookie and Authorization headers (to end of line)."""
    return _SECRET_HEADER_RE.sub(lambda m: f"{m.group(1)}: [ukryte]", text)
