"""A caller must opt into a directory. Default state never lives in the checkout."""

from __future__ import annotations

import os
import stat
from pathlib import Path


def state_dir(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path).expanduser().absolute()
    root = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".local" / "state"
    return root / "afterthought"


def private_root(root: Path, *, create: bool = True) -> Path:
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise PermissionError("use a dedicated, owned state directory without shared write access")
    return root


def private_file(path: Path, *, create: bool = True) -> None:
    if create:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
    ):
        raise PermissionError("state files must be private regular files")
