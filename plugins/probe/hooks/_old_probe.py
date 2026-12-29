"""An old pip-installed `probe` ahead of the current one on PATH: a Python install put it there, and it cannot know it
is old. A pip `probe` from HANDS_OVER_SINCE on hands each command to the Probe service, so it is never named.

STDLIB ONLY, PYTHON 3.9, COPIED BYTE FOR BYTE by `make -C agent sync-old-probe` (the hooks run without `probe`). The
version is read from the package's metadata folder: the old program is never run.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Optional

#: The first release whose `probe` command hands its work to the Probe service.
HANDS_OVER_SINCE = (0, 403, 0)
#: The current `probe`, as a person types it.
CURRENT_PROBE = "~/.local/bin/probe"
#: Installs Probe updates itself, by what their folder holds: uv's, its side-by-side versions, and pipx's.
_MANAGED = ("/uv/tools/", "/probe-versions/", "/pipx/venvs/")
_METADATA = re.compile(r"^probe_(?:research|agent)-(\d+)\.(\d+)\.(\d+)[^/]*\.dist-info$")


def get_old_probe_line(search_path: Optional[str] = None) -> Optional[str]:
    """What to tell an agent or a person about `find_old_probe`, or None."""
    found = find_old_probe(search_path)
    if found is None:
        return None
    path, version = found
    return f"`{path}` is an old Probe ({version}, a pip install) that comes first on PATH: use `{CURRENT_PROBE}`."


def find_old_probe(search_path: Optional[str] = None) -> Optional[tuple[str, str]]:
    """`(its path, its version)` when the first `probe` on `search_path` (PATH) is a pip install older than
    HANDS_OVER_SINCE and the current one is there to use instead. Never raises."""
    try:
        first = shutil.which("probe", path=search_path)
        current = os.path.expanduser(CURRENT_PROBE)
        if not first or not os.access(current, os.X_OK) or os.path.samefile(first, current):
            return None
        real = os.path.realpath(first)
        if any(mark in real.replace(os.sep, "/") for mark in _MANAGED):
            return None
        version = _read_version(Path(real).parent.parent)
    except (OSError, ValueError):
        return None
    if version is None or version >= HANDS_OVER_SINCE:
        return None
    return first, ".".join(map(str, version))


def _read_version(env: Path) -> Optional[tuple[int, ...]]:
    """The newest Probe `env`'s metadata folders name, or None without one: nothing says what its `probe` is."""
    found = [
        tuple(int(part) for part in match.groups())
        for packages in ("site-packages", "dist-packages")
        # `lib/python` with no version: macOS's own Python, `pip install --user`
        for folder in env.glob(f"lib/python*/{packages}/probe_*.dist-info")
        for match in [_METADATA.match(folder.name)]
        if match
    ]
    return max(found, default=None)
