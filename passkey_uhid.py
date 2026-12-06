#!/usr/bin/env python3
"""Virtual FIDO2 / CTAP2 USB HID authenticator over Linux /dev/uhid.

Exposes Proton Pass passkeys (via passkey_store.py) as a real USB FIDO2/CTAP2
security key so unmodified Electron apps (Lunar Client, Discord, VS Code),
browsers (Brave, Chrome, Firefox), and libfido2 tools can sign in with passkeys.

User presence & verification (UP/UV):
  - Runs fprintd-verify (fingerprint reader) and an Omarchy shell confirmation
    prompt in parallel while emitting CTAPHID_KEEPALIVE(UPNEEDED) every 100ms.
  - Touching the enrolled fingerprint sensor or clicking Confirm in the Omarchy
    floating bar approves the sign-in; Cancel or CTAPHID_CANCEL aborts cleanly.

Client commands for the running daemon (they only talk to its private socket):
  --reply JSON   answer a pending confirmation prompt
  --refresh      rebuild the passkey index now, e.g. right after a vault sync
"""

from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import json
import os
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from typing import Any
from collections.abc import Callable


def runtime_socket_path() -> str:
    xdg = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(xdg, "omarchy-proton-pass-fido2.sock")


# ── Client commands (socket only; no crypto imports) ──────────────────────────


def send_socket_message(message: dict[str, Any], sock_path: str | None = None) -> None:
    raw = json.dumps(message, separators=(",", ":")).encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(2.0)
        s.connect(sock_path or runtime_socket_path())
        s.sendall(raw)


def send_reply(payload_json: str, sock_path: str | None = None) -> int:
    try:
        data = json.loads(payload_json)
        if not isinstance(data, dict):
            return 1
        send_socket_message(data, sock_path)
        return 0
    except Exception as exc:
        print(f"passkey_uhid --reply error: {exc}", file=sys.stderr)
        return 1


def send_refresh(sock_path: str | None = None) -> int:
    """Ask the running daemon to rebuild its passkey index.

    A machine without the authenticator set up has no socket; that is not an
    error, so every vault sync can call this unconditionally.
    """
    try:
        # The id matches no prompt, so a daemon older than this command ignores it.
        send_socket_message({"id": "refresh", "action": "refresh"}, sock_path)
    except (FileNotFoundError, ConnectionRefusedError):
        return 0
    except OSError as exc:
        print(f"passkey_uhid --refresh error: {exc}", file=sys.stderr)
        return 1
    return 0


def client_command(argv: list[str]) -> int | None:
    """Run --reply / --refresh, or return None when argv asks for the daemon."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--reply", default="")
    parser.add_argument("--refresh", action="store_true")
    args, _ = parser.parse_known_args(argv)
    if args.reply:
        return send_reply(args.reply)
    if args.refresh:
        return send_refresh()
    return None


if __name__ == "__main__":
    # Answer client commands before importing the crypto stack: they run after
    # every vault sync and must stay fast and work without the daemon's deps.
    _client_status = client_command(sys.argv[1:])
    if _client_status is not None:
        raise SystemExit(_client_status)

from fido2 import cbor  # noqa: E402

import passkey_store  # noqa: E402

# ── Linux /dev/uhid ABI (<linux/uhid.h>, packed 4380-byte uhid_event) ─────────

UHID_EVENT_SIZE = 4380
UHID_DESTROY = 1
UHID_START = 2
UHID_STOP = 3
UHID_OPEN = 4
UHID_CLOSE = 5
UHID_OUTPUT = 6
UHID_CREATE2 = 11
UHID_INPUT2 = 12

BUS_USB = 0x03
# Open-source pid.codes test VID/PID (distinct from rosec's 1209:0053)
UHID_VENDOR_ID = 0x1209
UHID_PRODUCT_ID = 0x0054
UHID_DEVICE_NAME = b"Proton Pass Virtual FIDO2"

# Standard 34-byte FIDO Alliance CTAPHID 64-byte IN/OUT HID report descriptor.
FIDO_HID_REPORT_DESCRIPTOR = bytes([
    0x06, 0xD0, 0xF1,  # Usage Page (FIDO Alliance 0xF1D0)
    0x09, 0x01,        # Usage (U2F / CTAP HID 0x01)
    0xA1, 0x01,        # Collection (Application)
    0x09, 0x20,        #   Usage (Input Report Data)
    0x15, 0x00,        #   Logical Minimum (0)
    0x26, 0xFF, 0x00,  #   Logical Maximum (255)
    0x75, 0x08,        #   Report Size (8)
    0x95, 0x40,        #   Report Count (64)
    0x81, 0x02,        #   Input (Data, Var, Abs)
    0x09, 0x21,        #   Usage (Output Report Data)
    0x15, 0x00,        #   Logical Minimum (0)
    0x26, 0xFF, 0x00,  #   Logical Maximum (255)
    0x75, 0x08,        #   Report Size (8)
    0x95, 0x40,        #   Report Count (64)
    0x91, 0x02,        #   Output (Data, Var, Abs)
    0xC0,              # End Collection
])

# ── CTAPHID constants ─────────────────────────────────────────────────────────

PACKET_SIZE = 64
CID_BROADCAST = 0xFFFFFFFF

CMD_PING = 0x01
CMD_MSG = 0x03
CMD_LOCK = 0x04
CMD_INIT = 0x06
CMD_WINK = 0x08
CMD_CBOR = 0x10
CMD_CANCEL = 0x11
CMD_KEEPALIVE = 0x3B
CMD_ERROR = 0x3F

TYPE_INIT = 0x80
CAPABILITY_WINK = 0x01
CAPABILITY_CBOR = 0x04

HID_ERR_INVALID_CMD = 0x01
HID_ERR_INVALID_PAR = 0x02
HID_ERR_INVALID_LEN = 0x03
HID_ERR_INVALID_SEQ = 0x04
HID_ERR_MSG_TIMEOUT = 0x05
HID_ERR_CHANNEL_BUSY = 0x06
HID_ERR_INVALID_CHANNEL = 0x0B
HID_ERR_OTHER = 0x7F

KEEPALIVE_PROCESSING = 0x01
KEEPALIVE_UPNEEDED = 0x02

# ── CTAP2 constants ───────────────────────────────────────────────────────────

CTAP2_MAKE_CREDENTIAL = 0x01
CTAP2_GET_ASSERTION = 0x02
CTAP2_GET_INFO = 0x04
CTAP2_CLIENT_PIN = 0x06
CTAP2_GET_NEXT_ASSERTION = 0x08
CTAP2_SELECTION = 0x0B

CTAP2_OK = 0x00
CTAP2_ERR_INVALID_COMMAND = 0x01
CTAP2_ERR_INVALID_PARAMETER = 0x02
CTAP2_ERR_INVALID_CBOR = 0x12
CTAP2_ERR_MISSING_PARAMETER = 0x14
CTAP2_ERR_UNSUPPORTED_ALGORITHM = 0x26
CTAP2_ERR_OPERATION_DENIED = 0x27
CTAP2_ERR_UNSUPPORTED_OPTION = 0x2B
CTAP2_ERR_INVALID_OPTION = 0x2C
CTAP2_ERR_KEEPALIVE_CANCEL = 0x2D
CTAP2_ERR_NO_CREDENTIALS = 0x2E
CTAP2_ERR_USER_ACTION_TIMEOUT = 0x2F
CTAP2_ERR_NOT_ALLOWED = 0x30

CONFIRM_TIMEOUT_S = 60.0
KEEPALIVE_INTERVAL_S = 0.1


def pack_uhid_create2(
    name: bytes = UHID_DEVICE_NAME,
    vendor: int = UHID_VENDOR_ID,
    product: int = UHID_PRODUCT_ID,
    rd_data: bytes = FIDO_HID_REPORT_DESCRIPTOR,
) -> bytes:
    """Pack struct uhid_event for UHID_CREATE2 (exact 4380 bytes)."""
    body = struct.pack(
        "<I128s64s64sHHIIII4096s",
        UHID_CREATE2,
        name[:127],
        b"omarchy-proton-pass",
        f"uid-{os.getuid()}".encode("ascii"),
        len(rd_data),
        BUS_USB,
        vendor,
        product,
        0x0001,
        0,
        rd_data,
    )
    return body.ljust(UHID_EVENT_SIZE, b"\x00")


def pack_uhid_input2(report: bytes) -> bytes:
    """Pack struct uhid_event for UHID_INPUT2 (exact 4380 bytes)."""
    padded = report[:PACKET_SIZE].ljust(PACKET_SIZE, b"\x00")
    body = struct.pack("<IH4096s", UHID_INPUT2, len(padded), padded)
    return body.ljust(UHID_EVENT_SIZE, b"\x00")


def pack_uhid_destroy() -> bytes:
    return struct.pack("<I", UHID_DESTROY).ljust(UHID_EVENT_SIZE, b"\x00")


def parse_uhid_event(buf: bytes) -> tuple[int, bytes]:
    """Parse a raw read from /dev/uhid into (event_type, payload_bytes)."""
    if len(buf) < 4:
        return (0, b"")
    (ev_type,) = struct.unpack_from("<I", buf, 0)
    if ev_type == UHID_OUTPUT and len(buf) >= 4103:
        (size,) = struct.unpack_from("<H", buf, 4 + 4096)
        raw = buf[4:4 + min(size, 4096)]
        # Linux hidraw clients often prepend a 0x00 report ID byte (65 bytes total).
        if len(raw) == PACKET_SIZE + 1 and raw[0] == 0:
            raw = raw[1:]
        return (ev_type, raw[:PACKET_SIZE])
    return (ev_type, b"")


def encode_ctaphid_packets(cid: int, cmd: int, payload: bytes) -> list[bytes]:
    """Fragment a CTAPHID message into 64-byte HID packets."""
    packets: list[bytes] = []
    first_chunk = payload[:57]
    pkt0 = struct.pack(">IBH", cid, TYPE_INIT | (cmd & 0x7F), len(payload)) + first_chunk
    packets.append(pkt0.ljust(PACKET_SIZE, b"\x00"))
    offset = len(first_chunk)
    seq = 0
    while offset < len(payload):
        chunk = payload[offset:offset + 59]
        pkt = struct.pack(">IB", cid, seq & 0x7F) + chunk
        packets.append(pkt.ljust(PACKET_SIZE, b"\x00"))
        offset += len(chunk)
        seq += 1
    return packets


# ── User confirmation (Omarchy UI + Goodix fprintd in parallel) ───────────────


class ConfirmResult:
    def __init__(
        self,
        approved: bool,
        credential_id: bytes | None = None,
        cancelled: bool = False,
        uv: bool = True,
    ) -> None:
        self.approved = approved
        self.credential_id = credential_id
        self.cancelled = cancelled
        self.uv = uv


def has_enrolled_fingerprint() -> bool:
    """Return True if fprintd-list reports at least one enrolled finger."""
    if not shutil.which("fprintd-verify") or not shutil.which("fprintd-list"):
        return False
    user = os.environ.get("USER") or ""
    if not user:
        return False
    try:
        proc = subprocess.run(
            ["fprintd-list", user],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and " - #" in proc.stdout


def _notify_omarchy_shell(method: str, payload: dict[str, Any] | None = None) -> None:
    if not shutil.which("omarchy-shell"):
        return
    cmd = ["omarchy-shell", "-q", "io.github.cempack.proton-pass.autofill", method]
    if payload is not None:
        cmd.append(json.dumps(payload, separators=(",", ":")))
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


class UserConfirmationBroker:
    """Coordinates Omarchy UI confirmation + fprintd-verify over a local socket."""

    def __init__(
        self,
        sock_path: str | None = None,
        on_refresh: Callable[[], None] | None = None,
    ) -> None:
        self._sock_path = sock_path or runtime_socket_path()
        self._on_refresh = on_refresh
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self._server: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        try:
            if os.path.exists(self._sock_path):
                os.unlink(self._sock_path)
        except OSError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        previous_umask = os.umask(0o077)
        try:
            srv.bind(self._sock_path)
        finally:
            os.umask(previous_umask)
        os.chmod(self._sock_path, 0o600)
        srv.listen(8)
        srv.settimeout(0.5)
        self._server = srv
        self._thread = threading.Thread(target=self._serve, name="fido2-ui-sock", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._server:
            try:
                self._server.close()
            except OSError:
                pass
        try:
            if os.path.exists(self._sock_path):
                os.unlink(self._sock_path)
        except OSError:
            pass

    def _serve(self) -> None:
        assert self._server is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                conn.settimeout(1.0)
                data = conn.recv(4096)
                if data:
                    msg = json.loads(data.decode("utf-8"))
                    if isinstance(msg, dict):
                        self._deliver(msg)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _deliver(self, msg: dict[str, Any]) -> None:
        if str(msg.get("action") or "").lower() == "refresh":
            # Never a confirmation answer: it must not resolve a pending prompt.
            if self._on_refresh is not None:
                self._on_refresh()
            return
        req_id = str(msg.get("id") or "")
        with self._lock:
            slot = self._pending.get(req_id)
            if slot is None and req_id == "" and len(self._pending) == 1:
                slot = next(iter(self._pending.values()))
            if slot is not None:
                ev, box = slot
                box.append(msg)
                ev.set()

    def confirm(
        self,
        rp_id: str,
        matches: list[passkey_store.PasskeyMeta],
        cancel_event: threading.Event,
        *,
        is_selection: bool = False,
        timeout_s: float = CONFIRM_TIMEOUT_S,
    ) -> ConfirmResult:
        req_id = uuid.uuid4().hex[:12]
        ui_event = threading.Event()
        ui_box: list[dict[str, Any]] = []
        with self._lock:
            self._pending[req_id] = (ui_event, ui_box)

        use_fp = has_enrolled_fingerprint()
        fp_proc: subprocess.Popen[str] | None = None
        fp_done = threading.Event()
        fp_matched = [False]
        fp_stop = threading.Event()
        # Set once the bar gave a final answer; a "select" message is not one.
        ui_answered = threading.Event()
        known_ids = {m.credential_id for m in matches}
        # The account showing in the bar; a fingerprint touch signs in with it.
        selected_cid: bytes | None = matches[0].credential_id if matches else None

        def decode_credential_id(msg: dict[str, Any]) -> bytes | None:
            cid_b64 = str(msg.get("credentialId") or "")
            if not cid_b64:
                return None
            try:
                decoded = base64.urlsafe_b64decode(cid_b64 + "=" * (-len(cid_b64) % 4))
            except Exception:
                return None
            return decoded if decoded in known_ids else None

        def fingerprint_ended(status: str) -> None:
            # The reader is no longer waiting for a touch; the bar stops pulsing
            # and the request stays open for a click on "Use passkey".
            _notify_omarchy_shell(
                "passkeyStatus",
                {"id": req_id, "status": status, "fingerprint": False},
            )

        def run_fingerprint() -> None:
            nonlocal fp_proc
            # Allow up to 3 fingerprint attempts while the request stays active.
            for attempt in range(3):
                if fp_stop.is_set() or cancel_event.is_set() or ui_answered.is_set():
                    return
                try:
                    proc = subprocess.Popen(
                        ["fprintd-verify"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                    )
                    fp_proc = proc
                except OSError:
                    fingerprint_ended("Fingerprint unavailable")
                    return
                try:
                    out, _ = proc.communicate(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    return
                if fp_stop.is_set() or cancel_event.is_set() or ui_answered.is_set():
                    return
                if proc.returncode == 0 and "verify-match" in (out or ""):
                    fp_matched[0] = True
                    fp_done.set()
                    return
                no_match = "verify-no-match" in (out or "")
                if attempt < 2 and no_match:
                    _notify_omarchy_shell(
                        "passkeyStatus",
                        {"id": req_id, "status": "No match — try again"},
                    )
                    time.sleep(0.2)
                    continue
                fingerprint_ended("Fingerprint not recognised" if no_match else "Fingerprint unavailable")
                return

        accounts = [m.to_ui_dict() for m in matches]
        _notify_omarchy_shell(
            "passkeyPrompt",
            {
                "id": req_id,
                "rpId": rp_id,
                "rpName": (matches[0].rp_name or matches[0].title or rp_id) if matches else rp_id,
                "accounts": accounts,
                "hasFingerprint": use_fp,
                "isSelection": is_selection,
                # This daemon follows {"action": "select"} messages from the bar.
                "selectable": True,
            },
        )

        fp_thread: threading.Thread | None = None
        if use_fp:
            fp_thread = threading.Thread(target=run_fingerprint, name="fido2-fprintd", daemon=True)
            fp_thread.start()

        deadline = time.monotonic() + timeout_s
        result = ConfirmResult(approved=False, cancelled=False)
        try:
            while time.monotonic() < deadline:
                if cancel_event.is_set():
                    result = ConfirmResult(approved=False, cancelled=True)
                    break
                if ui_event.is_set():
                    with self._lock:
                        messages = list(ui_box)
                        ui_box.clear()
                        ui_event.clear()
                    answer: ConfirmResult | None = None
                    for msg in messages:
                        action = str(msg.get("action") or "").lower()
                        if action == "select":
                            # The bar switched account; nothing is approved yet.
                            selected_cid = decode_credential_id(msg) or selected_cid
                        elif action == "approve":
                            answer = ConfirmResult(
                                approved=True,
                                credential_id=decode_credential_id(msg) or selected_cid,
                                uv=True,
                            )
                            break
                        elif action in ("cancel", "deny", "dismiss"):
                            answer = ConfirmResult(approved=False, cancelled=False)
                            break
                        # Anything else is not an answer and leaves the prompt open.
                    if answer is not None:
                        ui_answered.set()
                        result = answer
                        break
                if fp_done.is_set() and fp_matched[0]:
                    result = ConfirmResult(approved=True, credential_id=selected_cid, uv=True)
                    break
                time.sleep(0.05)
        finally:
            fp_stop.set()
            if fp_proc is not None and fp_proc.poll() is None:
                try:
                    fp_proc.terminate()
                except OSError:
                    pass
            if fp_thread is not None:
                fp_thread.join(timeout=0.3)
            with self._lock:
                self._pending.pop(req_id, None)
            _notify_omarchy_shell("passkeyClear", {"id": req_id, "signed": bool(result.approved)})

        return result


# ── CTAP2 + CTAPHID Authenticator Engine ──────────────────────────────────────


class VirtualAuthenticator:
    """Protocol handler for CTAPHID + CTAP2 backed by ProtonPasskeyStore."""

    def __init__(
        self,
        store: passkey_store.ProtonPasskeyStore,
        confirm_fn: Callable[..., ConfirmResult],
        send_packet: Callable[[bytes], None],
        notify_fn: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._store = store
        self._confirm = confirm_fn
        self._send_packet = send_packet
        self._notify = notify_fn

        self._send_lock = threading.Lock()
        self._next_cid = 0x00010001
        self._channels: set[int] = set()

        # Reassembly state for active CTAPHID request
        self._rx_cid: int | None = None
        self._rx_cmd: int = 0
        self._rx_bcnt: int = 0
        self._rx_seq: int = 0
        self._rx_buf = bytearray()

        # Active async CBOR worker + cancellation handle
        self._busy_lock = threading.Lock()
        self._active_cid: int | None = None
        self._cancel_event: threading.Event | None = None

        # Multi-credential GetNextAssertion buffer
        self._next_assertions: list[dict[str, Any]] = []
        self._next_expiry: float = 0.0
        self._next_owner_cid: int = 0

    def _emit_message(self, cid: int, cmd: int, payload: bytes) -> None:
        packets = encode_ctaphid_packets(cid, cmd, payload)
        with self._send_lock:
            for pkt in packets:
                self._send_packet(pkt)

    def _emit_error(self, cid: int, err: int) -> None:
        self._emit_message(cid, CMD_ERROR, bytes([err]))

    def _emit_ctap2(self, cid: int, status: int, body: dict[int, Any] | None = None) -> None:
        payload = bytes([status])
        if body is not None:
            payload += cbor.encode(body)
        self._emit_message(cid, CMD_CBOR, payload)

    def handle_packet(self, packet: bytes) -> None:
        if len(packet) < 5:
            return
        cid = struct.unpack_from(">I", packet, 0)[0]
        cmd_byte = packet[4]

        if cmd_byte & TYPE_INIT:
            cmd = cmd_byte & 0x7F
            bcnt = struct.unpack_from(">H", packet, 5)[0]
            data = packet[7:7 + min(bcnt, 57)]

            if cmd == CMD_CANCEL:
                with self._busy_lock:
                    if self._active_cid == cid and self._cancel_event is not None:
                        self._cancel_event.set()
                return

            if cmd == CMD_INIT:
                if bcnt != 8:
                    self._emit_error(cid, HID_ERR_INVALID_LEN)
                    return
                self._handle_init(cid, data)
                return

            # A new message on this channel abandons one still being reassembled.
            if self._rx_cid == cid:
                self._rx_cid = None
                self._rx_buf.clear()

            if cid == CID_BROADCAST or cid not in self._channels:
                self._emit_error(cid, HID_ERR_INVALID_CHANNEL)
                return

            with self._busy_lock:
                if self._active_cid is not None:
                    self._emit_error(cid, HID_ERR_CHANNEL_BUSY)
                    return

            if len(data) >= bcnt:
                self._dispatch_message(cid, cmd, bytes(data[:bcnt]))
            else:
                self._rx_cid = cid
                self._rx_cmd = cmd
                self._rx_bcnt = bcnt
                self._rx_seq = 0
                self._rx_buf = bytearray(data)
        else:
            seq = cmd_byte & 0x7F
            if self._rx_cid is None or cid != self._rx_cid:
                return
            if seq != self._rx_seq:
                self._rx_cid = None
                self._emit_error(cid, HID_ERR_INVALID_SEQ)
                return
            remaining = self._rx_bcnt - len(self._rx_buf)
            self._rx_buf.extend(packet[5:5 + min(remaining, 59)])
            self._rx_seq += 1
            if len(self._rx_buf) >= self._rx_bcnt:
                msg_cmd = self._rx_cmd
                msg_data = bytes(self._rx_buf[:self._rx_bcnt])
                self._rx_cid = None
                self._rx_buf.clear()
                self._dispatch_message(cid, msg_cmd, msg_data)

    def _handle_init(self, cid: int, nonce: bytes) -> None:
        if cid == CID_BROADCAST:
            new_cid = self._next_cid
            self._next_cid += 1
            self._channels.add(new_cid)
        else:
            new_cid = cid
            self._channels.add(new_cid)
            # Re-init on an existing channel resets any in-flight reassembly and
            # aborts its pending request, as CTAPHID resynchronisation requires.
            if self._rx_cid == cid:
                self._rx_cid = None
            with self._busy_lock:
                if self._active_cid == cid and self._cancel_event is not None:
                    self._cancel_event.set()
        resp = nonce + struct.pack(
            ">IBBBBB",
            new_cid,
            2,  # CTAPHID protocol version
            1,  # Major device version
            0,  # Minor device version
            0,  # Build device version
            CAPABILITY_WINK | CAPABILITY_CBOR,
        )
        self._emit_message(cid, CMD_INIT, resp)

    def _dispatch_message(self, cid: int, cmd: int, payload: bytes) -> None:
        if cmd == CMD_PING:
            self._emit_message(cid, CMD_PING, payload)
        elif cmd == CMD_WINK:
            self._emit_message(cid, CMD_WINK, b"")
        elif cmd == CMD_LOCK:
            self._emit_message(cid, CMD_LOCK, b"")
        elif cmd == CMD_CBOR:
            if not payload:
                self._emit_ctap2(cid, CTAP2_ERR_INVALID_COMMAND)
                return
            cancel_ev = threading.Event()
            with self._busy_lock:
                self._active_cid = cid
                self._cancel_event = cancel_ev
            t = threading.Thread(
                target=self._run_cbor,
                args=(cid, payload, cancel_ev),
                name="fido2-cbor",
                daemon=True,
            )
            t.start()
        elif cmd == CMD_MSG:
            # U2F / CTAP1 APDU: respond cleanly with SW_INS_NOT_SUPPORTED (0x6D00).
            self._emit_message(cid, CMD_MSG, b"\x6d\x00")
        else:
            self._emit_error(cid, HID_ERR_INVALID_CMD)

    def _run_cbor(self, cid: int, payload: bytes, cancel_ev: threading.Event) -> None:
        ctap_cmd = payload[0]
        cbor_args = payload[1:]
        keepalive_stop = threading.Event()
        keepalive_status = [KEEPALIVE_PROCESSING]
        ka_thread: threading.Thread | None = None

        if ctap_cmd in (CTAP2_GET_ASSERTION, CTAP2_SELECTION, CTAP2_MAKE_CREDENTIAL):
            def keepalive_loop() -> None:
                while not keepalive_stop.wait(KEEPALIVE_INTERVAL_S):
                    self._emit_message(cid, CMD_KEEPALIVE, bytes([keepalive_status[0]]))

            ka_thread = threading.Thread(target=keepalive_loop, name="fido2-ka", daemon=True)
            ka_thread.start()

        status = CTAP2_ERR_OPERATION_DENIED
        body: dict[int, Any] | None = None
        try:
            if ctap_cmd == CTAP2_GET_INFO:
                status, body = self._ctap2_get_info()
            elif ctap_cmd == CTAP2_GET_ASSERTION:
                self._next_owner_cid = cid
                status, body = self._ctap2_get_assertion(cbor_args, cancel_ev, keepalive_status)
            elif ctap_cmd == CTAP2_GET_NEXT_ASSERTION:
                status, body = self._ctap2_get_next_assertion(cid)
            elif ctap_cmd == CTAP2_SELECTION:
                status, body = self._ctap2_selection(cancel_ev, keepalive_status)
            elif ctap_cmd == CTAP2_MAKE_CREDENTIAL:
                # Never immediately reject MakeCredential: wait silently for cancel
                # so Chromium/Brave's own passkey registration UI (extension/phone/YubiKey)
                # is never hijacked by an instant USB-key error.
                print("passkey_uhid: MakeCredential -> waiting silently (read-only)", file=sys.stderr, flush=True)
                keepalive_status[0] = KEEPALIVE_UPNEEDED
                if cancel_ev.wait(timeout=CONFIRM_TIMEOUT_S):
                    status, body = CTAP2_ERR_KEEPALIVE_CANCEL, None
                else:
                    status, body = CTAP2_ERR_USER_ACTION_TIMEOUT, None
            else:
                status, body = CTAP2_ERR_INVALID_COMMAND, None
        except Exception as exc:
            # Type only: an exception message could quote request or key material.
            print(f"passkey_uhid: CTAP2 handler error: {type(exc).__name__}", file=sys.stderr, flush=True)
            status, body = CTAP2_ERR_OPERATION_DENIED, None
        finally:
            # CRITICAL: stop and join keepalive BEFORE emitting the final CBOR
            # response so no stray KEEPALIVE packet can ever leak after CMD_CBOR.
            keepalive_stop.set()
            if ka_thread is not None:
                ka_thread.join(timeout=0.5)
            with self._busy_lock:
                if self._active_cid == cid:
                    self._active_cid = None
                    self._cancel_event = None
            self._emit_ctap2(cid, status, body)

    def _ctap2_get_info(self) -> tuple[int, dict[int, Any]]:
        info = {
            0x01: ["FIDO_2_0"],
            0x03: passkey_store.PROTON_PASS_AAGUID,
            0x04: {
                "rk": True,
                "up": True,
                "uv": True,
                "plat": False,
            },
            0x05: 1200,
            0x07: 8,
            0x08: 128,
        }
        return CTAP2_OK, info

    def _ctap2_selection(
        self,
        cancel_ev: threading.Event,
        keepalive_status: list[int],
    ) -> tuple[int, None]:
        keepalive_status[0] = KEEPALIVE_UPNEEDED
        res = self._confirm("Security key selection", [], cancel_ev, is_selection=True)
        if res.cancelled:
            print("passkey_uhid: Selection -> CANCELLED", file=sys.stderr, flush=True)
            return CTAP2_ERR_KEEPALIVE_CANCEL, None
        if res.approved:
            print("passkey_uhid: Selection -> OK", file=sys.stderr, flush=True)
            return CTAP2_OK, None
        print("passkey_uhid: Selection -> DENIED", file=sys.stderr, flush=True)
        return CTAP2_ERR_OPERATION_DENIED, None

    def _ctap2_get_assertion(
        self,
        cbor_args: bytes,
        cancel_ev: threading.Event,
        keepalive_status: list[int],
    ) -> tuple[int, dict[int, Any] | None]:
        if not cbor_args:
            return CTAP2_ERR_MISSING_PARAMETER, None
        try:
            params = cbor.decode(cbor_args)
        except Exception:
            return CTAP2_ERR_INVALID_CBOR, None
        if not isinstance(params, dict):
            return CTAP2_ERR_INVALID_CBOR, None

        rp_id = params.get(1)
        client_data_hash = params.get(2)
        allow_list = params.get(3) or []
        options = params.get(5) or {}

        if not isinstance(rp_id, str) or not rp_id or not isinstance(client_data_hash, bytes) or len(client_data_hash) != 32:
            return CTAP2_ERR_INVALID_PARAMETER, None

        up_opt = options.get("up", True)
        uv_opt = options.get("uv", False)
        if not isinstance(up_opt, bool) or not isinstance(uv_opt, bool):
            return CTAP2_ERR_INVALID_OPTION, None
        # CTAP2 §6.2: uv=true with up=false is invalid.
        if uv_opt and not up_opt:
            return CTAP2_ERR_INVALID_OPTION, None

        allow_ids: list[bytes] | None = None
        if isinstance(allow_list, list) and len(allow_list) > 0:
            allow_ids = []
            for desc in allow_list:
                if isinstance(desc, dict) and isinstance(desc.get("id"), bytes):
                    allow_ids.append(desc["id"])

        matches = self._store.find_matches(rp_id, allow_ids)
        if not matches:
            if not up_opt:
                print(
                    f"passkey_uhid: GetAssertion rp={rp_id} allow={len(allow_ids or [])} up=False -> NO_CREDENTIALS",
                    file=sys.stderr,
                    flush=True,
                )
                return CTAP2_ERR_NO_CREDENTIALS, None
            # CRITICAL: on interactive up=True requests with NO matching passkey,
            # NEVER return NO_CREDENTIALS immediately — Chromium interprets an
            # immediate NO_CREDENTIALS as "user tapped an unregistered USB key"
            # and aborts the whole WebAuthn picker ("Try a different security key").
            # Instead, wait silently on cancel_ev so the user can pick their phone,
            # browser extension, or another key undisturbed.
            print(
                f"passkey_uhid: GetAssertion rp={rp_id} allow={len(allow_ids or [])} up=True -> no match, waiting silently",
                file=sys.stderr,
                flush=True,
            )
            self._explain_allow_list_miss(rp_id, allow_ids)
            keepalive_status[0] = KEEPALIVE_UPNEEDED
            if cancel_ev.wait(timeout=CONFIRM_TIMEOUT_S):
                return CTAP2_ERR_KEEPALIVE_CANCEL, None
            return CTAP2_ERR_USER_ACTION_TIMEOUT, None

        # Silent pre-flight probe (up=False): never prompt user.
        if not up_opt:
            pk = self._store.load_for_signing(matches[0])
            if pk is None:
                return CTAP2_ERR_NO_CREDENTIALS, None
            try:
                resp = passkey_store.sign_assertion(pk, rp_id, client_data_hash, up=False, uv=False)
            finally:
                pk.wipe()
            print(
                f"passkey_uhid: GetAssertion rp={rp_id} up=False -> OK (probe)",
                file=sys.stderr,
                flush=True,
            )
            return CTAP2_OK, resp

        # Interactive sign-in: prompt Omarchy UI + fingerprint reader in parallel.
        keepalive_status[0] = KEEPALIVE_UPNEEDED
        res = self._confirm(rp_id, matches, cancel_ev, is_selection=False)
        keepalive_status[0] = KEEPALIVE_PROCESSING
        if res.cancelled:
            print(f"passkey_uhid: GetAssertion rp={rp_id} -> CANCELLED", file=sys.stderr, flush=True)
            return CTAP2_ERR_KEEPALIVE_CANCEL, None
        if not res.approved:
            # User dismissed our Omarchy prompt (e.g. wants to use their phone or
            # another key instead). Wait silently for browser cancel so Chromium
            # stays on its picker instead of showing an error dialog.
            print(f"passkey_uhid: GetAssertion rp={rp_id} -> dismissed by user, waiting silently", file=sys.stderr, flush=True)
            keepalive_status[0] = KEEPALIVE_UPNEEDED
            if cancel_ev.wait(timeout=CONFIRM_TIMEOUT_S):
                return CTAP2_ERR_KEEPALIVE_CANCEL, None
            return CTAP2_ERR_USER_ACTION_TIMEOUT, None

        ordered = list(matches)
        if res.credential_id is not None:
            for m in ordered:
                if m.credential_id == res.credential_id:
                    ordered = [m]
                    break

        assertions: list[dict[str, Any]] = []
        for meta in ordered:
            pk = self._store.load_for_signing(meta)
            if pk is None:
                continue
            try:
                assertions.append(
                    passkey_store.sign_assertion(
                        pk,
                        rp_id,
                        client_data_hash,
                        up=True,
                        uv=bool(res.uv),
                    )
                )
            finally:
                pk.wipe()

        if not assertions:
            print(f"passkey_uhid: GetAssertion rp={rp_id} -> LOAD_FAILED", file=sys.stderr, flush=True)
            return CTAP2_ERR_NO_CREDENTIALS, None

        first = assertions[0]
        if len(assertions) > 1 and not allow_ids:
            first[5] = len(assertions)
            self._next_assertions = assertions[1:]
            self._next_expiry = time.monotonic() + 30.0
        else:
            self._next_assertions = []
            self._next_expiry = 0.0

        print(
            f"passkey_uhid: GetAssertion rp={rp_id} allow={len(allow_ids or [])} uv={res.uv} -> OK (count={len(assertions)})",
            file=sys.stderr,
            flush=True,
        )
        return CTAP2_OK, first

    def _explain_allow_list_miss(self, rp_id: str, allow_ids: list[bytes] | None) -> None:
        """The site named specific passkeys and none is ours, though we hold one for it.

        That is the case that looks broken from the outside (the app waits and
        nothing appears), so say so in the bar and leave a trace that tells the
        two lists apart. Credential ids are public identifiers; only their
        length and a short digest are logged.
        """
        if not allow_ids:
            return
        try:
            held = self._store.find_matches(rp_id, None)
        except Exception:
            return
        if not held:
            return

        def digest(raw: bytes) -> str:
            return f"{len(raw)}:{hashlib.sha256(raw).hexdigest()[:8]}"

        asked = " ".join(digest(cid) for cid in allow_ids[:8])
        ours = " ".join(digest(meta.credential_id) for meta in held[:8])
        print(
            f"passkey_uhid: rp={rp_id} asked for [{asked}] but Proton Pass holds [{ours}]",
            file=sys.stderr,
            flush=True,
        )
        if self._notify is not None:
            self._notify(
                "flash",
                {
                    "tone": "info",
                    "text": "This sign-in asks for a passkey that is not the one in Proton Pass",
                    "durationMs": 4000,
                },
            )

    def _ctap2_get_next_assertion(self, cid: int = 0) -> tuple[int, dict[int, Any] | None]:
        # Only the channel that ran GetAssertion may collect the rest.
        if cid != self._next_owner_cid:
            return CTAP2_ERR_NOT_ALLOWED, None
        if not self._next_assertions or time.monotonic() > self._next_expiry:
            self._next_assertions = []
            return CTAP2_ERR_NOT_ALLOWED, None
        nxt = self._next_assertions.pop(0)
        return CTAP2_OK, nxt


# ── CLI entry points ──────────────────────────────────────────────────────────


def run_daemon(session_dir: str, pass_cli: str) -> int:
    if not os.path.exists("/dev/uhid"):
        print("passkey_uhid: /dev/uhid does not exist (run `sudo modprobe uhid`).", file=sys.stderr)
        return 2
    try:
        uhid_fd = os.open("/dev/uhid", os.O_RDWR | os.O_CLOEXEC)
    except PermissionError:
        print(
            "passkey_uhid: permission denied opening /dev/uhid. "
            "Run the one-time setup script install-passkey-uhid.sh first.",
            file=sys.stderr,
        )
        return 3

    store = passkey_store.ProtonPasskeyStore(pass_cli=pass_cli, session_dir=session_dir)

    def refresh_index_async() -> None:
        # Off the socket and UHID threads; the store coalesces overlapping requests.
        def rebuild() -> None:
            try:
                count = len(store.refresh_index(force=True))
                print(f"passkey_uhid: passkey index refreshed ({count} passkeys)", file=sys.stderr, flush=True)
            except Exception as exc:
                print(f"passkey_uhid: index refresh failed: {type(exc).__name__}", file=sys.stderr, flush=True)

        threading.Thread(target=rebuild, name="fido2-index", daemon=True).start()

    # Pre-warm passkey index in background so UHID device comes up immediately.
    refresh_index_async()

    broker = UserConfirmationBroker(on_refresh=refresh_index_async)
    broker.start()

    stop_flag = threading.Event()

    def on_signal(_signum: int, _frame: Any) -> None:
        stop_flag.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    def send_report(pkt: bytes) -> None:
        try:
            os.write(uhid_fd, pack_uhid_input2(pkt))
        except OSError:
            pass

    auth = VirtualAuthenticator(store, broker.confirm, send_report, notify_fn=_notify_omarchy_shell)

    try:
        os.write(uhid_fd, pack_uhid_create2())
        print("passkey_uhid: virtual FIDO2 device active on /dev/uhid", flush=True)
        while not stop_flag.is_set():
            try:
                ready, _, _ = select.select([uhid_fd], [], [], 0.5)
            except (InterruptedError, OSError) as exc:
                if getattr(exc, "errno", None) == errno.EINTR:
                    continue
                break
            if not ready:
                continue
            buf = os.read(uhid_fd, UHID_EVENT_SIZE)
            if not buf:
                break
            ev_type, packet = parse_uhid_event(buf)
            if ev_type == UHID_OUTPUT and packet:
                auth.handle_packet(packet)
    finally:
        try:
            os.write(uhid_fd, pack_uhid_destroy())
        except OSError:
            pass
        try:
            os.close(uhid_fd)
        except OSError:
            pass
        broker.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Proton Pass virtual FIDO2/CTAP2 UHID authenticator")
    parser.add_argument("--session-dir", default=passkey_store.DEFAULT_SESSION_DIR)
    parser.add_argument("--pass-cli", default="")
    parser.add_argument("--reply", default="", help="Send JSON reply to running passkey_uhid daemon")
    parser.add_argument("--refresh", action="store_true", help="Ask the running daemon to rebuild its passkey index")
    args = parser.parse_args(argv)

    if args.reply:
        return send_reply(args.reply)
    if args.refresh:
        return send_refresh()
    return run_daemon(args.session_dir, args.pass_cli)


if __name__ == "__main__":
    raise SystemExit(main())
