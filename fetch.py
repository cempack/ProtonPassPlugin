#!/usr/bin/env python3
"""List Proton Pass item metadata in one shot.

pass-cli only returns usernames, URLs and the 2FA flag together with the secrets
(`--show-secrets`), so this script asks for full items and immediately reduces each
one to metadata. Passwords, notes, TOTP seeds and custom field values never leave
this process: they are not printed, cached or passed to the shell.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import IO


DEFAULT_CLI_TIMEOUT = 60
MAX_VAULT_WORKERS = 4
LOCK_NAME = "proton-pass-fetch.lock"
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def cache_dir() -> str:
    home = os.environ.get("HOME") or os.path.expanduser("~")
    return os.path.join(home, ".cache", "omarchy")


def lock_file_path() -> str:
    return os.path.join(cache_dir(), LOCK_NAME)


class LockOpenError(Exception):
    """Fetch lock could not be opened safely."""


_keyring_ready = False
_keyring_lock = threading.Lock()


def ensure_omarchy_keyring() -> None:
    """Use Omarchy's unlocked Default keyring before pass-cli talks to D-Bus."""
    global _keyring_ready
    if _keyring_ready:
        return
    with _keyring_lock:
        if _keyring_ready:
            return
        try:
            import ensure_keyring

            ensure_keyring.repair_file()
            ensure_keyring.ensure_collection()
        except Exception:
            # pass-cli still runs; a missing collection is reported as locked/unauthenticated.
            return
        _keyring_ready = True


def session_dir() -> str:
    """The plugin's private pass-cli session, kept apart from any terminal login."""
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.environ.get("HOME") or os.path.expanduser("~"), ".local", "share"
    )
    return os.path.join(data, "omarchy-proton-pass")


def cli_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PROTON_PASS_LINUX_KEYRING"] = "dbus"
    env.setdefault("PROTON_PASS_SESSION_DIR", session_dir())
    ensure_omarchy_keyring()
    return env


def _timeout_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", "replace")
    return ""


def run_cli(cli: str, args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    limit = DEFAULT_CLI_TIMEOUT if timeout is None else timeout
    try:
        return subprocess.run(
            [cli, *args],
            capture_output=True,
            text=True,
            env=cli_env(),
            timeout=limit,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            [cli, *args],
            returncode=124,
            stdout=_timeout_text(exc.stdout),
            stderr=_timeout_text(exc.stderr) or "timeout waiting for pass-cli",
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(
            [cli, *args],
            returncode=127,
            stdout="",
            stderr=str(exc) or "command not found",
        )
    except OSError as exc:
        return subprocess.CompletedProcess(
            [cli, *args],
            returncode=126,
            stdout="",
            stderr=str(exc) or "could not execute pass-cli",
        )


def classify(stderr: str, code: int) -> str:
    text = (stderr or "").lower()
    if code == 127 or "command not found" in text or "no such file" in text:
        return "missing"
    if (
        "sqlcipher_page_cipher" in text
        or "hmac check failed" in text
        or "sqlite3codec: error decrypting" in text
        or "failed to open encrypted database" in text
        or "file is not a database" in text
        or "encryption key may not match" in text
        or "encryption key mismatch" in text
        or (
            "database" in text
            and ("decrypt" in text or "decryption" in text)
            and ("key" in text or "sqlite" in text or "codec" in text)
        )
        or (
            "database key" in text
            and any(word in text for word in ("incorrect", "invalid", "mismatch", "wrong"))
        )
    ):
        return "migration-required"
    if (
        "session is locked" in text
        or "session lock" in text
        or "unlock the session" in text
        or "pass-cli session unlock" in text
    ):
        return "locked"
    if (
        "no session" in text
        or "not logged in" in text
        or "unauthenticated" in text
        or "please login" in text
        or "login first" in text
        or "login required" in text
        or "must login" in text
        or "run pass-cli login" in text
        or "pass-cli login" in text
        or "local encryption key not found" in text
        or "forcing logout" in text
    ):
        return "unauthenticated"
    return "error"


def fail(status: str, message: str, code: int = 1) -> None:
    emit({"ok": False, "status": status, "message": message, "exitCode": code, "items": []})


def vault_id(vault: dict) -> str:
    return str(vault.get("share_id") or vault.get("shareId") or vault.get("id") or "")


def vault_name(vault: dict) -> str:
    return str(vault.get("name") or vault.get("vault_name") or vault.get("vaultName") or "")


def sanitized_vault_name(vault: dict) -> str:
    name = ANSI_ESCAPE_RE.sub("", vault_name(vault))
    name = "".join(char if char.isprintable() else " " for char in name)
    name = " ".join(name.split())
    if not name:
        name = "Unnamed vault"
    return name[:64]


CONTENT_TAGS = {
    "Login": "login",
    "Note": "note",
    "Alias": "alias",
    "CreditCard": "credit-card",
    "Identity": "identity",
    "SshKey": "ssh-key",
    "Wifi": "wifi",
    "Custom": "custom",
}
METADATA_KEYS = ("id", "share_id", "vault_id", "state", "create_time", "modify_time")


def _canonical_item_type(value: str) -> str:
    cleaned = value.strip().lower().replace("_", "-")
    cleaned = "-".join(cleaned.split())
    if cleaned == "creditcard":
        return "credit-card"
    if cleaned in ("sshkey", "ssh"):
        return "ssh-key"
    return cleaned


def _content(item: dict) -> dict:
    content = item.get("content")
    return content if isinstance(content, dict) else {}


def _tagged(item: dict) -> tuple[str, dict]:
    content = _content(item)
    inner = content.get("content")
    container = inner if isinstance(inner, dict) else content
    if isinstance(container, dict):
        for tag, kind in CONTENT_TAGS.items():
            if tag in container:
                payload = container.get(tag)
                return kind, payload if isinstance(payload, dict) else {}
            lower_tag = tag[0].lower() + tag[1:]
            if lower_tag in container:
                payload = container.get(lower_tag)
                return kind, payload if isinstance(payload, dict) else {}
    return "", {}


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _extra_totp_uri(item: dict) -> str:
    extras = _content(item).get("extra_fields")
    if not isinstance(extras, list):
        extras = item.get("extra_fields")
    if not isinstance(extras, list):
        return ""
    for entry in extras:
        if not isinstance(entry, dict):
            continue
        field_content = entry.get("content")
        if not isinstance(field_content, dict):
            continue
        for key in ("Totp", "totp"):
            uri = _text(field_content.get(key))
            if uri:
                return uri
    return ""


MAX_PASSKEY_DOMAINS = 16
PASSKEY_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")


def passkey_metadata(payload: dict) -> tuple[int, list[str]]:
    """Count a login's passkeys and list their relying-party domains.

    Only the public `rp_id` / `domain` strings are read. The key envelope
    (`content`), credential ids and user handles are never touched.
    """
    passkeys = payload.get("passkeys") if isinstance(payload, dict) else None
    if not isinstance(passkeys, list):
        return 0, []
    count = 0
    domains: list[str] = []
    for entry in passkeys:
        if not isinstance(entry, dict):
            continue
        count += 1
        domain = (_text(entry.get("rp_id")) or _text(entry.get("domain"))).lower()
        if (
            domain
            and domain not in domains
            and len(domains) < MAX_PASSKEY_DOMAINS
            and PASSKEY_DOMAIN_RE.match(domain)
        ):
            domains.append(domain)
    return count, domains


def sanitize_item(item: dict, vault_name: str) -> dict | None:
    """Reduce a pass-cli item (with or without secrets) to display metadata only."""
    if not isinstance(item, dict) or not _text(item.get("id")):
        return None
    tagged_type, payload = _tagged(item)
    item_type = _canonical_item_type(_text(item.get("item_type"))) or tagged_type or "custom"
    out = {key: _text(item.get(key)) for key in METADATA_KEYS}
    out["title"] = _text(item.get("title")) or _text(_content(item).get("title"))
    out["item_type"] = item_type
    out["vault_name"] = vault_name
    flags = item.get("flags")
    out["flags"] = [str(flag) for flag in flags if isinstance(flag, (str, int))] if isinstance(flags, list) else []
    if item_type == "login":
        out["username"] = _text(payload.get("username")) or _text(item.get("username"))
        out["email"] = _text(payload.get("email")) or _text(item.get("email"))
        urls = payload.get("urls") if isinstance(payload.get("urls"), list) else item.get("urls")
        out["urls"] = [_text(url) for url in urls if _text(url)] if isinstance(urls, list) else []
        out["has_totp"] = bool(
            _text(payload.get("totp_uri"))
            or _text(payload.get("totpUri"))
            or _extra_totp_uri(item)
            or item.get("has_totp") is True
        )
        out["complete"] = bool(payload)
        passkey_count, passkey_domains = passkey_metadata(payload)
        if passkey_count > 0:
            out["has_passkey"] = True
            out["passkey_count"] = passkey_count
            out["passkey_domains"] = passkey_domains
    elif item_type == "alias":
        out["email"] = (
            _text(item.get("alias_email"))
            or _text(item.get("aliasEmail"))
            or _text(payload.get("email"))
            or _text(payload.get("alias_email"))
            or _text(payload.get("aliasEmail"))
            or _text(_content(item).get("alias_email"))
            or _text(item.get("email"))
        )
        out["complete"] = bool(out["email"])
    elif _extra_totp_uri(item) or item.get("has_totp") is True:
        out["has_totp"] = True
    return out


def as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("items"), list):
            return value["items"]
        if isinstance(value.get("vaults"), list):
            return value["vaults"]
    return []


def list_vault_items(cli: str, vault: dict) -> dict:
    share_id = vault_id(vault)
    name = sanitized_vault_name(vault)
    if not share_id:
        return {"ok": False, "status": "error", "name": name, "shareId": "", "items": []}
    args = ["item", "list", f"--share-id={share_id}", "--filter-state", "active", "--output", "json"]
    result = run_cli(cli, [*args, "--show-secrets"])
    if result.returncode not in (0, 124) and classify(result.stderr or result.stdout or "", result.returncode) == "error":
        # Some sessions (agent / access-token logins) refuse --show-secrets; metadata still lists.
        result = run_cli(cli, args)
    if result.returncode != 0:
        detail = result.stderr or result.stdout or ""
        return {
            "ok": False,
            "status": classify(detail, result.returncode),
            "name": name,
            "shareId": share_id,
            "items": [],
        }
    try:
        parsed = json.loads(result.stdout or "[]")
    except json.JSONDecodeError:
        return {"ok": False, "status": "error", "name": name, "shareId": share_id, "items": []}
    items = [clean for clean in (sanitize_item(item, name) for item in as_list(parsed)) if clean]
    del parsed
    return {"ok": True, "status": "ready", "name": name, "shareId": share_id, "items": items}


def vault_failure_warning(failures: list[dict]) -> dict:
    names = [str(failure.get("name") or "Unnamed vault") for failure in failures]
    share_ids = [str(failure.get("shareId") or "") for failure in failures]
    share_ids = [share_id for share_id in share_ids if share_id]
    count = len(failures)
    noun = "vault" if count == 1 else "vaults"
    return {
        "kind": "partial-vault-failure",
        "failedVaultCount": count,
        "failedVaultNames": names,
        "failedShareIds": share_ids,
        "message": f"Could not refresh {count} {noun}: {', '.join(names)}.",
    }


def try_acquire_lock() -> IO[str] | None:
    """Acquire a non-blocking exclusive lock.

    Returns an open file object on success, None when another process holds the
    lock (busy). Raises LockOpenError when the lock path is unsafe.
    """
    path = lock_file_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)

    flags = os.O_RDWR | os.O_CREAT
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if nofollow:
        flags |= nofollow

    raw_fd = -1
    try:
        raw_fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise LockOpenError("Could not open fetch lock") from exc

    fd: IO[str] | None = None
    try:
        st = os.fstat(raw_fd)
        if not stat.S_ISREG(st.st_mode):
            raise LockOpenError("Fetch lock is not a regular file")
        if st.st_uid != os.getuid():
            raise LockOpenError("Fetch lock owned by another user")
        os.fchmod(raw_fd, 0o600)
        fd = os.fdopen(raw_fd, "r+", encoding="utf-8")
        raw_fd = -1
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fd.close()
            fd = None
            return None
        return fd
    except Exception:
        if fd is not None:
            fd.close()
        elif raw_fd >= 0:
            os.close(raw_fd)
        raise


def release_lock(fd: IO[str] | None) -> None:
    if fd is None:
        return
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
    finally:
        fd.close()


def scan(cli: str) -> int:
    if shutil.which(cli) is None and not (os.path.isfile(cli) and os.access(cli, os.X_OK)):
        fail("missing", "pass-cli is not installed", 127)
        return 0

    info = run_cli(cli, ["info", "--output", "json"])
    if info.returncode != 0:
        stderr = (info.stderr or info.stdout or "").strip()
        fail(classify(stderr, info.returncode), stderr, info.returncode)
        return 0

    try:
        info_json = json.loads(info.stdout or "{}")
    except json.JSONDecodeError:
        info_json = {}
    email = str(info_json.get("email") or info_json.get("username") or "")

    vaults_result = run_cli(cli, ["vault", "list", "--output", "json"])
    if vaults_result.returncode != 0:
        stderr = (vaults_result.stderr or vaults_result.stdout or "").strip()
        fail(classify(stderr, vaults_result.returncode), stderr, vaults_result.returncode)
        return 0

    try:
        vaults = as_list(json.loads(vaults_result.stdout or "[]"))
    except json.JSONDecodeError:
        fail("error", "Could not read vault list")
        return 0

    valid_vaults = [vault for vault in vaults if isinstance(vault, dict)]
    items: list[dict] = []
    failures: list[dict] = []
    successful_vaults = 0
    if valid_vaults:
        workers = min(MAX_VAULT_WORKERS, len(valid_vaults))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(list_vault_items, cli, vault): vault
                for vault in valid_vaults
            }
            for future in as_completed(futures):
                vault = futures[future]
                try:
                    result = future.result()
                except Exception:
                    result = {
                        "ok": False,
                        "status": "error",
                        "name": sanitized_vault_name(vault),
                        "shareId": vault_id(vault),
                        "items": [],
                    }
                if result.get("ok"):
                    successful_vaults += 1
                    items.extend(result.get("items") or [])
                else:
                    failures.append(result)

    if failures:
        warning = vault_failure_warning(failures)
        blocking = next(
            (
                failure.get("status")
                for failure in failures
                if failure.get("status") in {"migration-required", "locked", "unauthenticated", "missing"}
            ),
            "",
        )
        if blocking:
            emit({
                "ok": False,
                "status": blocking,
                "message": warning["message"],
                "exitCode": 1,
                "items": [],
                "warning": warning,
            })
            return 0
        if successful_vaults == 0:
            emit({
                "ok": False,
                "status": "error",
                "message": warning["message"],
                "exitCode": 1,
                "items": [],
                "warning": warning,
            })
            return 0
        emit({
            "ok": True,
            "status": "partial",
            "email": email,
            "items": items,
            "warning": warning,
        })
        return 0

    emit({"ok": True, "status": "ready", "email": email, "items": items})
    return 0


def main() -> int:
    try:
        lock_fd = try_acquire_lock()
    except LockOpenError as exc:
        fail("error", str(exc) or "Could not open fetch lock")
        return 0
    if lock_fd is None:
        emit({"ok": False, "status": "busy", "message": "", "items": []})
        return 0
    try:
        cli = sys.argv[1] if len(sys.argv) > 1 else "pass-cli"
        return scan(cli)
    finally:
        release_lock(lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())
