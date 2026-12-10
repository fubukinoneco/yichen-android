"""Installation admission only; never a substitute for per-store migrations."""
from pathlib import Path
import json
import os
import stat


RELEASE_VERSION_CODE = 90
BRIDGE_VERSION_CODE = 83
BRIDGE_VERSION = "0.2.0"
_NAME = ".android-upgrade-checkpoint.json"
_BODY = {"schema_version": 1, "baseline": BRIDGE_VERSION}
_BYTES = (json.dumps(_BODY, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _ordinary(path):
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    except FileNotFoundError:
        return False


def _confirmed(root):
    path = root / _NAME
    return _ordinary(path) and path.stat().st_size == len(_BYTES) and path.read_bytes() == _BYTES


def _existing_identity_data(root):
    identity = root / "identity"
    try:
        if not stat.S_ISDIR(identity.lstat().st_mode):
            return True
    except FileNotFoundError:
        return False
    for directory in identity.iterdir():
        if directory.name not in {"Identities", "Workspaces"} or not stat.S_ISDIR(directory.lstat().st_mode):
            return True
        for entry in directory.iterdir():
            if (directory.name, entry.name) != ("Identities", "catalog.json.mutation.lock"):
                return True
            # Native registry open leaves this empty lock inode even before any identity exists.
            info = entry.lstat()
            if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 0):
                return True
    return False


def preflight(root: Path, *, version_code=RELEASE_VERSION_CODE):
    """Refuse future direct upgrades before constructing or opening identity stores."""
    root = Path(root)
    if version_code <= BRIDGE_VERSION_CODE:
        return
    try:
        admitted = _confirmed(root) or not _existing_identity_data(root)
    except OSError:
        admitted = False
    if not admitted:
        raise RuntimeError("mobile.upgrade.bridge_020_required")


def confirm_opened(root: Path):
    """Record admitted startup; an interrupted own temp file can be safely replaced.

    This is not evidence that every identity has been unlocked or migrated.
    Their existing migration, import and recovery contracts remain in place.
    """
    root = Path(root)
    target, pending = root / _NAME, root / (_NAME + ".next")
    try:
        if _confirmed(root):
            return {"baseline": BRIDGE_VERSION, "confirmed": True}
        for path in (target, pending):
            if path.is_symlink() or (path.exists() and not _ordinary(path)):
                raise OSError("Checkpoint is not an owned regular file")
        root.mkdir(parents=True, exist_ok=True)
        pending.unlink(missing_ok=True)
        with pending.open("xb") as stream:
            stream.write(_BYTES)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, target)
        if os.name != "nt":
            descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        return {"baseline": BRIDGE_VERSION, "confirmed": True}
    except OSError:
        # Failure to save installation metadata must not hide account recovery.
        return {"baseline": BRIDGE_VERSION, "confirmed": False,
            "reason_code": "mobile.upgrade.checkpoint_unavailable"}
