"""Portable console output for terminals with restricted character encodings."""

from __future__ import annotations

import sys


def safe_print(
    *values: object,
    sep: str = " ",
    end: str = "\n",
    file=None,
    flush: bool = False,
) -> None:
    """Print Unicode, escaping unsupported characters instead of crashing."""
    stream = file if file is not None else sys.stdout
    message = sep.join(str(value) for value in values) + end
    try:
        stream.write(message)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        escaped = message.encode(encoding, errors="backslashreplace").decode(encoding)
        stream.write(escaped)
    if flush:
        stream.flush()
