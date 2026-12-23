"""Repair Omarchy's unlocked GNOME keyring file. Never print secret values."""

from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path

OMARCHY_LABEL = "Default keyring"
GNOME_CREATE_LABEL = "Default Keyring"
ITEM_FIELD = re.compile(r"^(item-type|display-name|secret|mtime|ctime)=")


def keyring_dir(home: str | None = None) -> Path:
    root = home if home is not None else os.environ.get("HOME") or os.path.expanduser("~")
    return Path(root) / ".local/share/keyrings"


def keyring_path(home: str | None = None) -> Path:
    return keyring_dir(home) / "Default_keyring.keyring"


def default_pointer_path(home: str | None = None) -> Path:
    return keyring_dir(home) / "default"


def empty_keyring_text() -> str:
    return (
        "[keyring]\n"
        f"display-name={OMARCHY_LABEL}\n"
        f"ctime={int(time.time())}\n"
        "mtime=0\n"
        "lock-on-idle=false\n"
        "lock-after=false\n"
    )


def has_multiline_secrets(text: str) -> bool:
    in_secret = False
    for line in text.splitlines():
        if line.startswith("[") and line.endswith("]"):
            in_secret = False
            continue
        if line.startswith("secret="):
            in_secret = True
            continue
        if in_secret:
            if ITEM_FIELD.match(line):
                in_secret = False
            else:
                return True
    return False


def escape_value(value: str) -> str:
    """Escape a raw value the way g_key_file_set_string() would."""
    escaped = value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
    if escaped[:1] in (" ", "\t"):
        escaped = ("\\s" if escaped[0] == " " else "\\t") + escaped[1:]
    return escaped


def escape_secrets(text: str) -> str:
    """Escape every secret of a file gnome-keyring wrote raw; leave all other lines untouched.

    A secret runs from "secret=" to the item's "mtime=" line. Only that marker ends it,
    because a secret may itself contain lines that look like headers or keys.
    """
    out: list[str] = []
    secret: list[str] | None = None
    for line in text.split("\n"):
        if secret is None:
            if line.startswith("secret="):
                secret = [line[len("secret=") :]]
            else:
                out.append(line)
        elif line.startswith("mtime="):
            out.append("secret=" + escape_value("\n".join(secret)))
            out.append(line)
            secret = None
        else:
            secret.append(line)
    if secret is not None:
        raise ValueError("unterminated secret; keyring file left untouched")
    return "\n".join(out)


def _atomic_write_private(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_empty_keyring(path: Path) -> None:
    _atomic_write_private(path, empty_keyring_text())
    pointer = path.parent / "default"
    if not pointer.exists():
        pointer.write_text("Default_keyring\n")
        pointer.chmod(0o644)


def repair_keyring_file(path: Path) -> bool:
    if not path.exists():
        write_empty_keyring(path)
        return True
    # newline="" keeps any carriage return inside a secret exactly as it was.
    with path.open(encoding="utf-8", newline="") as handle:
        text = handle.read()
    if not has_multiline_secrets(text):
        return False
    _atomic_write_private(path, escape_secrets(text))
    return True
