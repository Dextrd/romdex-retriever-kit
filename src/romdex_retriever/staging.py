"""The staging volume: where fetches write, and how what they write is left for Romdex.

Romdex's core and its igir worker run as other users than the plugin, so everything written there is made readable
and writable by anyone.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .contract import error


def env(name: str, default: str) -> str:
    """An environment variable, or the default when it's unset or empty."""
    return os.environ.get(name) or default


def staging_path(root: str | Path, relative: str) -> Path:
    """The request's staging directory under the staging root, without making it. Refuses one that would leave it."""
    base = Path(root).resolve()
    directory = (base / relative).resolve()
    if directory == base or base not in directory.parents:
        raise error(400, "stagingDirectory must be inside the staging volume.", "invalid-staging-directory")
    return directory


def staging_directory(root: str | Path, relative: str) -> Path:
    """The request's staging directory under the staging root, made if it isn't there."""
    directory = staging_path(root, relative)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def safe_name(name: str) -> str:
    """The name with what no filesystem takes in a file name replaced, so it's one file and stays in its folder."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip()
    return "_" * len(name) if name in (".", "..") else name or "file"


def dump_folder(directory: Path, name: str) -> Path:
    """A folder of its own in the staging directory for a dump of several files, such as a disc's cue sheet and tracks."""
    folder = directory / safe_name(name)
    folder.mkdir(exist_ok=True)
    os.chmod(folder, 0o777)
    return folder


def share(path: Path) -> None:
    """Makes a file, or a folder and everything in it, readable and writable by the core and the igir worker."""
    if path.is_dir():
        os.chmod(path, 0o777)
        for root, folders, files in os.walk(path):
            for name in folders:
                os.chmod(Path(root) / name, 0o777)
            for name in files:
                os.chmod(Path(root) / name, 0o666)
    else:
        os.chmod(path, 0o666)


def fetched(path: Path, directory: Path) -> dict[str, Any]:
    """A file written into staging, as a fetch status lists it: its path relative to the directory, and its size."""
    return {"path": path.relative_to(directory).as_posix(), "size": path.stat().st_size}
