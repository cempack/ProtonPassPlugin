#!/usr/bin/env python3
"""Read-only Proton Pass passkey loader & WebAuthn/CTAP2 signer.

Decodes Proton Pass's versioned MessagePack v1 passkey envelopes on demand via
`pass-cli`, without ever writing passkey private keys to disk.

Supported algorithms:
  - ES256 (COSE -7, EC2 / P-256)
  - ES384 (COSE -35, EC2 / P-384)
  - ES512 (COSE -36, EC2 / P-521)
  - EdDSA / Ed25519 (COSE -8, OKP / Ed25519)
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import os
import shutil
import struct
import subprocess
import threading
import time
from typing import Any

import msgpack
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

# Official Proton Pass AAGUID: 50726f74-6f6e-5061-7373-50726f746f6e
PROTON_PASS_AAGUID = bytes.fromhex("50726f746f6e5061737350726f746f6e")

# Authenticator data flags (WebAuthn Level 3 / CTAP2)
FLAG_UP = 0x01  # User Present
FLAG_UV = 0x04  # User Verified
FLAG_BE = 0x08  # Backup Eligibility (synced passkey)
FLAG_BS = 0x10  # Backup State (synced passkey)

# The plugin's private pass-cli session (same resolution as fetch.py and PassService.qml).
DEFAULT_SESSION_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
    "omarchy-proton-pass",
)

CURVE_BY_COSE_ID = {
    1: (ec.SECP256R1(), hashes.SHA256(), -7),   # P-256 / ES256
    2: (ec.SECP384R1(), hashes.SHA384(), -35),  # P-384 / ES384
    3: (ec.SECP521R1(), hashes.SHA512(), -36),  # P-521 / ES512
}

ALG_NAME_TO_COSE = {
    "ES256": -7,
    "ESP256": -9,
    "ES384": -35,
    "ES512": -36,
    "EdDSA": -8,
    "Ed25519": -19,
}


@dataclasses.dataclass(frozen=True)
class PasskeyMeta:
    """Non-secret passkey index entry held in memory for fast RP matching."""

    share_id: str
    item_id: str
    title: str
    rp_id: str
    rp_name: str
    credential_id: bytes
    user_handle: bytes
    user_name: str
    user_display_name: str
    algorithm: int

    def to_ui_dict(self) -> dict[str, Any]:
        return {
            "credentialId": base64.urlsafe_b64encode(self.credential_id).decode("ascii").rstrip("="),
            "rpId": self.rp_id,
            "rpName": self.rp_name or self.title or self.rp_id,
            "title": self.title or self.rp_name or self.rp_id,
            "userName": self.user_name,
            "userDisplayName": self.user_display_name or self.user_name,
        }


@dataclasses.dataclass
class DecodedPasskey:
    """Decoded passkey with private signing material (kept transient in RAM)."""

    rp_id: str
    rp_name: str
    credential_id: bytes
    user_handle: bytes
    user_name: str
    user_display_name: str
    counter: int
    algorithm: int
    kty: str          # "EC2" | "OKP"
    curve_id: int     # 1=P-256, 2=P-384, 3=P-521, 6=Ed25519
    private_bytes: bytearray

    def wipe(self) -> None:
        for i in range(len(self.private_bytes)):
            self.private_bytes[i] = 0
        self.private_bytes.clear()


def _to_bytes(val: Any) -> bytes:
    if isinstance(val, (bytes, bytearray)):
        return bytes(val)
    if isinstance(val, list):
        return bytes(int(x) & 0xFF for x in val)
    if isinstance(val, str):
        padded = val + "=" * (-len(val) % 4)
        try:
            return base64.urlsafe_b64decode(padded)
        except Exception:
            return val.encode("utf-8")
    return b""


def _decode_proton_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, dict) and "inner" in val:
        raw = _to_bytes(val["inner"])
        if len(raw) == 16:
            return int.from_bytes(raw, byteorder="little", signed=True)
    return None


def _extract_cose_param(params: list[Any], label_int: int) -> dict[str, Any] | None:
    for entry in params:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            continue
        lbl, val = entry
        if isinstance(lbl, dict) and lbl.get("t") == "int" and lbl.get("c") == label_int:
            if isinstance(val, dict):
                return val
    return None


def decode_proton_passkey(pk: dict[str, Any]) -> DecodedPasskey | None:
    """Decode a Proton Pass JSON passkey dict into a DecodedPasskey.

    Returns None for unsupported algorithms (e.g. post-quantum ML-DSA) and for
    any entry whose fields are not the expected types.
    """
    try:
        return _decode_proton_passkey(pk)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return None


def _decode_proton_passkey(pk: dict[str, Any]) -> DecodedPasskey | None:
    raw = _to_bytes(pk.get("content"))
    if not raw or len(raw) > 65536:
        return None

    try:
        envelope = msgpack.unpackb(raw, raw=False)
    except Exception:
        return None
    if not isinstance(envelope, dict) or envelope.get("v") != 1:
        return None

    inner_bytes = _to_bytes(envelope.get("c"))
    if not inner_bytes:
        return None
    try:
        inner = msgpack.unpackb(inner_bytes, raw=False)
    except Exception:
        return None
    if not isinstance(inner, dict):
        return None

    cred_id = _to_bytes(inner.get("cid")) or _to_bytes(pk.get("credential_id"))
    rp_id = str(inner.get("rid") or pk.get("rp_id") or pk.get("domain") or "").strip().lower()
    if not cred_id or not rp_id:
        return None

    key_obj = inner.get("key")
    if not isinstance(key_obj, dict):
        return None

    kty_obj = key_obj.get("kty")
    kty = str(kty_obj.get("c") or "") if isinstance(kty_obj, dict) else ""
    alg_obj = key_obj.get("alg")
    alg_name = str(alg_obj.get("c") or "") if isinstance(alg_obj, dict) else ""
    alg_int = ALG_NAME_TO_COSE.get(alg_name)
    if alg_int is None and isinstance(alg_obj, dict) and alg_obj.get("t") == "priv":
        alg_int = _decode_proton_int(alg_obj.get("c"))

    params = key_obj.get("par")
    if not isinstance(params, list):
        return None

    crv_param = _extract_cose_param(params, -1)
    d_param = _extract_cose_param(params, -4)
    if not crv_param or not d_param or d_param.get("t") != "bytes":
        return None

    curve_id = _decode_proton_int(crv_param.get("c")) if crv_param.get("t") == "int" else None
    priv_bytes = bytearray(_to_bytes(d_param.get("c")))
    if not priv_bytes or curve_id is None:
        return None

    if kty == "EC2" and curve_id in CURVE_BY_COSE_ID:
        if alg_int is None:
            alg_int = CURVE_BY_COSE_ID[curve_id][2]
    elif kty == "OKP" and curve_id == 6 and len(priv_bytes) == 32:
        if alg_int is None:
            alg_int = -8
    else:
        for i in range(len(priv_bytes)):
            priv_bytes[i] = 0
        return None

    user_handle = _to_bytes(inner.get("uhd")) or _to_bytes(pk.get("user_handle")) or _to_bytes(pk.get("user_id"))
    user_name = str(inner.get("un") or pk.get("user_name") or "")
    user_display = str(inner.get("udn") or pk.get("user_display_name") or user_name)
    rp_name = str(pk.get("rp_name") or rp_id)
    counter = int(inner.get("cnt") or 0)

    return DecodedPasskey(
        rp_id=rp_id,
        rp_name=rp_name,
        credential_id=cred_id,
        user_handle=user_handle,
        user_name=user_name,
        user_display_name=user_display,
        counter=counter,
        algorithm=alg_int,
        kty=kty,
        curve_id=curve_id,
        private_bytes=priv_bytes,
    )


def sign_assertion(
    passkey: DecodedPasskey,
    rp_id: str,
    client_data_hash: bytes,
    *,
    up: bool = True,
    uv: bool = True,
) -> dict[str, Any]:
    """Produce a CTAP2 authenticatorGetAssertion response payload."""
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = FLAG_BE | FLAG_BS
    if up:
        flags |= FLAG_UP
    if uv:
        flags |= FLAG_UV
    auth_data = rp_hash + bytes([flags]) + struct.pack(">I", passkey.counter & 0xFFFFFFFF)
    signed_data = auth_data + client_data_hash

    if passkey.kty == "EC2":
        curve, hash_alg, _ = CURVE_BY_COSE_ID[passkey.curve_id]
        priv_int = int.from_bytes(passkey.private_bytes, byteorder="big")
        priv_key = ec.derive_private_key(priv_int, curve)
        signature = priv_key.sign(signed_data, ec.ECDSA(hash_alg))
    elif passkey.kty == "OKP" and passkey.curve_id == 6:
        priv_key = ed25519.Ed25519PrivateKey.from_private_bytes(bytes(passkey.private_bytes))
        signature = priv_key.sign(signed_data)
    else:
        raise ValueError(f"Unsupported passkey type: {passkey.kty}/{passkey.curve_id}")

    user_entity: dict[str, Any] = {"id": passkey.user_handle}
    if passkey.user_name:
        user_entity["name"] = passkey.user_name
    if passkey.user_display_name:
        user_entity["displayName"] = passkey.user_display_name

    return {
        1: {"id": passkey.credential_id, "type": "public-key"},
        2: auth_data,
        3: signature,
        4: user_entity,
    }


def pass_cli_env(session_dir: str = DEFAULT_SESSION_DIR) -> dict[str, str]:
    env = dict(os.environ)
    env["PROTON_PASS_LINUX_KEYRING"] = "dbus"
    env["PROTON_PASS_SESSION_DIR"] = session_dir
    return env


def resolve_pass_cli(explicit: str = "") -> str | None:
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    return shutil.which("pass-cli")


class ProtonPasskeyStore:
    """In-memory metadata index + on-demand pass-cli private key loader.

    Private keys are never cached on disk or retained in memory between signings.
    """

    def __init__(
        self,
        pass_cli: str = "",
        session_dir: str = DEFAULT_SESSION_DIR,
        index_ttl_s: float = 300.0,
    ) -> None:
        self._cli_explicit = pass_cli
        self._session_dir = session_dir
        self._index_ttl_s = index_ttl_s
        # `_lock` guards the index for readers; `_refresh_lock` lets one rebuild
        # run at a time without blocking sign-ins that can use the current index.
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._index: list[PasskeyMeta] = []
        self._last_refresh: float = 0.0
        self._build_started_at: float = 0.0

    def _run_cli(self, args: list[str], timeout: float = 25.0) -> dict[str, Any] | None:
        cli = resolve_pass_cli(self._cli_explicit)
        if not cli:
            return None
        try:
            proc = subprocess.run(
                [cli, *args, "--output", "json"],
                capture_output=True,
                text=True,
                env=pass_cli_env(self._session_dir),
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def refresh_index(self, force: bool = False) -> list[PasskeyMeta]:
        """Return the passkey index, rebuilding it from pass-cli when stale or forced.

        Readers keep using the current index while a rebuild runs. A forced
        request that arrives during a rebuild waits for it and then rebuilds
        once more, so it always sees items synced after it was made; requests
        already covered by a newer rebuild return without calling pass-cli.
        """
        requested_at = time.monotonic()
        with self._lock:
            if not force and self._is_fresh(requested_at):
                return list(self._index)
        with self._refresh_lock:
            with self._lock:
                covered = self._last_refresh >= self._build_started_at >= requested_at
                if covered or (not force and self._is_fresh(time.monotonic())):
                    return list(self._index)
                previous = list(self._index)
                self._build_started_at = time.monotonic()
            entries = self._build_index(previous)
            with self._lock:
                if entries is not None:
                    self._index = entries
                    self._last_refresh = time.monotonic()
                return list(self._index)

    def _is_fresh(self, now: float) -> bool:
        # An empty index is still an answer: a vault without passkeys must not
        # relist every item on each WebAuthn request.
        return self._last_refresh > 0 and (now - self._last_refresh) < self._index_ttl_s

    def _build_index(self, previous: list[PasskeyMeta]) -> list[PasskeyMeta] | None:
        """List every active login's passkeys. None when the vaults cannot be listed."""
        vaults_doc = self._run_cli(["vault", "list"], timeout=15.0)
        if not vaults_doc:
            return None

        entries: list[PasskeyMeta] = []
        for vault in vaults_doc.get("vaults") or []:
            if not isinstance(vault, dict):
                continue
            share_id = str(vault.get("share_id") or "")
            if not share_id:
                continue
            # `--flag=value` keeps ids that start with a dash from parsing as options.
            items_doc = self._run_cli(
                [
                    "item", "list", f"--share-id={share_id}",
                    "--filter-type", "login", "--filter-state", "active", "--show-secrets",
                ],
                timeout=30.0,
            )
            if not items_doc:
                # One vault failing to list must not forget its passkeys.
                entries.extend(entry for entry in previous if entry.share_id == share_id)
                continue
            for item in items_doc.get("items") or []:
                if not isinstance(item, dict):
                    continue
                item_id = str(item.get("id") or "")
                content_wrap = item.get("content")
                if not item_id or not isinstance(content_wrap, dict):
                    continue
                title = str(content_wrap.get("title") or "")
                inner = content_wrap.get("content")
                if not isinstance(inner, dict):
                    continue
                for val in inner.values():
                    if not isinstance(val, dict):
                        continue
                    for pk in val.get("passkeys") or []:
                        if not isinstance(pk, dict):
                            continue
                        decoded = decode_proton_passkey(pk)
                        if decoded is None:
                            continue
                        try:
                            entries.append(
                                PasskeyMeta(
                                    share_id=share_id,
                                    item_id=item_id,
                                    title=title,
                                    rp_id=decoded.rp_id,
                                    rp_name=decoded.rp_name,
                                    credential_id=decoded.credential_id,
                                    user_handle=decoded.user_handle,
                                    user_name=decoded.user_name,
                                    user_display_name=decoded.user_display_name,
                                    algorithm=decoded.algorithm,
                                )
                            )
                        finally:
                            decoded.wipe()
        return entries

    def find_matches(
        self,
        rp_id: str,
        allow_ids: list[bytes] | None = None,
    ) -> list[PasskeyMeta]:
        target_rp = str(rp_id or "").strip().lower()
        if not target_rp:
            return []

        entries = self.refresh_index(force=False)
        matches = _filter_matches(entries, target_rp, allow_ids)
        with self._lock:
            index_age = time.monotonic() - self._last_refresh
        if not matches and index_age > 15.0:
            entries = self.refresh_index(force=True)
            matches = _filter_matches(entries, target_rp, allow_ids)
        return matches

    def load_for_signing(self, meta: PasskeyMeta) -> DecodedPasskey | None:
        """Fetch and decode the private key for one specific passkey on demand."""
        doc = self._run_cli(
            ["item", "view", f"--share-id={meta.share_id}", f"--item-id={meta.item_id}"],
            timeout=15.0,
        )
        if not doc:
            return None
        item = doc.get("item") if isinstance(doc.get("item"), dict) else doc
        content_wrap = item.get("content") if isinstance(item, dict) else None
        inner = content_wrap.get("content") if isinstance(content_wrap, dict) else None
        if not isinstance(inner, dict):
            return None
        for val in inner.values():
            if not isinstance(val, dict):
                continue
            for pk in val.get("passkeys") or []:
                if not isinstance(pk, dict):
                    continue
                decoded = decode_proton_passkey(pk)
                if decoded is None:
                    continue
                if decoded.credential_id == meta.credential_id and decoded.rp_id == meta.rp_id:
                    return decoded
                decoded.wipe()
        return None


def _filter_matches(
    entries: list[PasskeyMeta],
    rp_id: str,
    allow_ids: list[bytes] | None,
) -> list[PasskeyMeta]:
    allow_set = set(allow_ids) if allow_ids else None
    out: list[PasskeyMeta] = []
    seen: set[bytes] = set()
    for entry in entries:
        if entry.rp_id != rp_id:
            continue
        if allow_set is not None and entry.credential_id not in allow_set:
            continue
        if entry.credential_id in seen:
            continue
        seen.add(entry.credential_id)
        out.append(entry)
    return out
