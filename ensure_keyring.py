#!/usr/bin/env python3
"""Point Secret Service at Omarchy's unlocked keyring. Never create 'Default Keyring'."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

import keyring_store

DROPIN_NAME = "omarchy-keyring-repair.conf"


def dropin_path(home: str | None = None) -> Path:
    base = Path(home or os.path.expanduser("~"))
    return base / ".config/systemd/user/gnome-keyring-daemon.service.d" / DROPIN_NAME


def dropin_text(script: Path) -> str:
    # gnome-keyring writes multiline secrets (e.g. Proton VPN's certificate) unescaped into its
    # plaintext keyring, then cannot parse the file at the next start: every app loses its key
    # and Chromium browsers delete their cookies. Repair the file before the daemon reads it.
    # The leading "-" keeps a missing or failing repair from ever stopping the daemon.
    return (
        "[Service]\n"
        "# Managed by the Proton Pass plugin (ensure_keyring.py); rewritten on every plugin load.\n"
        "# Escapes multiline secrets so gnome-keyring can load Omarchy's unlocked Default keyring.\n"
        f"ExecStartPre=-/usr/bin/python3 {script} --repair-file\n"
    )


def install_repair_dropin(home: str | None = None, script: Path | None = None) -> str:
    """Point the gnome-keyring pre-start repair at this installed script. Idempotent."""
    script = (script or Path(__file__)).resolve()
    plugins = Path(home or os.path.expanduser("~")) / ".config/omarchy/plugins"
    if plugins.resolve() not in script.parents:
        return "dropin=skipped"
    path = dropin_path(home)
    text = dropin_text(script)
    try:
        if path.read_text() == text:
            return "dropin=ok"
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "dropin=installed"


def repair_file(home: str | None = None) -> str:
    path = keyring_store.keyring_path(home)
    if keyring_store.repair_keyring_file(path):
        return "repaired"
    return "ok"


def _load_secret():
    import gi

    gi.require_version("Secret", "1")
    from gi.repository import Secret

    return Secret


def ensure_collection() -> str:
    Secret = _load_secret()
    svc = Secret.Service.get_sync(
        Secret.ServiceFlags.OPEN_SESSION | Secret.ServiceFlags.LOAD_COLLECTIONS,
        None,
    )
    omarchy = None
    gnome_created = None
    for collection in svc.get_collections():
        label = collection.get_label()
        if label == keyring_store.OMARCHY_LABEL:
            omarchy = collection
        elif label == keyring_store.GNOME_CREATE_LABEL:
            gnome_created = collection
    if omarchy is None:
        raise SystemExit(
            "Omarchy keyring 'Default keyring' is not loaded. "
            "Do not create a password-protected 'Default Keyring'."
        )
    if omarchy.get_locked():
        svc.unlock_sync([omarchy], None)
    if omarchy.get_locked():
        raise SystemExit("Omarchy keyring is locked")
    svc.set_alias_sync("default", omarchy, None)
    pointer = keyring_store.default_pointer_path()
    pointer.parent.mkdir(mode=0o700, exist_ok=True)
    pointer.write_text("Default_keyring\n")
    pointer.chmod(0o644)
    extra = ""
    if gnome_created is not None:
        extra = " ignored-gnome-Default-Keyring"
    return f"default={keyring_store.OMARCHY_LABEL} unlocked=1{extra}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Use Omarchy's unlocked Default keyring")
    parser.add_argument(
        "--repair-file",
        action="store_true",
        help="Rewrite a corrupt keyring file only (safe before gnome-keyring starts)",
    )
    args = parser.parse_args(argv)
    status = repair_file()
    if args.repair_file:
        print(status)
        return 0
    dropin = install_repair_dropin()
    print(f"{status} {dropin} {ensure_collection()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
