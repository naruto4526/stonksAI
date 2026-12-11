"""Writing files that another process may be reading at the same moment.

The data folder is shared: the poller and decider containers mount it, and commands run on
Windows use it too. A file written in place can be read half-written, e.g. a security list
being refreshed while a container starts, or a PDF the decider is saving while a replay reads
it. atomic_write writes a temporary file beside the target, then renames it over the target in
one step: a reader sees the old file or the new one, never a mix, and a crash leaves at most a
stray hidden .tmp file. Two writers of the same file each rename a complete copy; the last wins.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

REPLACE_ATTEMPTS = 5  # Windows refuses to replace a file another process has open, briefly


def atomic_write(path: str | Path, data: bytes | str, encoding: str = "utf-8") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode(encoding)
    handle, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                return path
            except PermissionError:
                if attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.2 * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path
