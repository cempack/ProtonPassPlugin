#!/usr/bin/env python3
"""Unit tests for passkey_store.py and passkey_uhid.py."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import tempfile
import threading
import time
import unittest
import unittest.mock

import msgpack
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from fido2 import cbor

import passkey_store
import passkey_uhid


def _make_proton_es256_passkey(rp_id: str = "login.microsoft.com", user_name: str = "alice@example.com"):
    priv = ec.generate_private_key(ec.SECP256R1())
    nums = priv.private_numbers()
    pub_nums = nums.public_numbers
    d_bytes = nums.private_value.to_bytes(32, "big")
    x_bytes = pub_nums.x.to_bytes(32, "big")
    y_bytes = pub_nums.y.to_bytes(32, "big")
    cred_id = os.urandom(16)
    user_handle = b"user-handle-123"
    inner = {
        "cid": list(cred_id),
        "rid": rp_id,
        "uhd": list(user_handle),
        "cnt": None,
        "udn": "Alice",
        "un": user_name,
        "key": {
            "kty": {"t": "assign", "c": "EC2"},
            "alg": {"t": "assign", "c": "ES256"},
            "par": [
                [{"t": "int", "c": -1}, {"t": "int", "c": {"inner": list((1).to_bytes(16, "little", signed=True))}}],
                [{"t": "int", "c": -2}, {"t": "bytes", "c": list(x_bytes)}],
                [{"t": "int", "c": -3}, {"t": "bytes", "c": list(y_bytes)}],
                [{"t": "int", "c": -4}, {"t": "bytes", "c": list(d_bytes)}],
            ],
        },
    }
    envelope = {"v": 1, "c": list(msgpack.packb(inner))}
    pk_dict = {
        "rp_id": rp_id,
        "rp_name": "Microsoft",
        "domain": rp_id,
        "credential_id": list(cred_id),
        "user_handle": list(user_handle),
        "user_name": user_name,
        "user_display_name": "Alice",
        "content": list(msgpack.packb(envelope)),
    }
    return pk_dict, priv.public_key(), cred_id


def _make_proton_ed25519_passkey(rp_id: str = "github.com"):
    priv = ed25519.Ed25519PrivateKey.generate()
    d_bytes = priv.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    pub_bytes = priv.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    cred_id = os.urandom(16)
    inner = {
        "cid": list(cred_id),
        "rid": rp_id,
        "uhd": list(b"gh-user"),
        "cnt": 0,
        "un": "octocat",
        "udn": "Octocat",
        "key": {
            "kty": {"t": "assign", "c": "OKP"},
            "alg": {"t": "assign", "c": "EdDSA"},
            "par": [
                [{"t": "int", "c": -1}, {"t": "int", "c": 6}],
                [{"t": "int", "c": -2}, {"t": "bytes", "c": list(pub_bytes)}],
                [{"t": "int", "c": -4}, {"t": "bytes", "c": list(d_bytes)}],
            ],
        },
    }
    envelope = {"v": 1, "c": list(msgpack.packb(inner))}
    pk_dict = {
        "rp_id": rp_id,
        "rp_name": "GitHub",
        "credential_id": list(cred_id),
        "user_name": "octocat",
        "content": list(msgpack.packb(envelope)),
    }
    return pk_dict, priv.public_key(), cred_id


class _FakeStore:
    def __init__(self, entries):
        # entries: list of (PasskeyMeta, pk_dict)
        self._entries = entries

    def find_matches(self, rp_id, allow_ids=None):
        allow_set = set(allow_ids) if allow_ids else None
        out = []
        for meta, _ in self._entries:
            if meta.rp_id != rp_id.lower():
                continue
            if allow_set is not None and meta.credential_id not in allow_set:
                continue
            out.append(meta)
        return out

    def load_for_signing(self, meta):
        for m, pk_dict in self._entries:
            if m.credential_id == meta.credential_id:
                return passkey_store.decode_proton_passkey(pk_dict)
        return None


def _reassemble(packets: list[bytes]) -> list[tuple[int, int, bytes]]:
    """Decode outbound CTAPHID packets into [(cid, cmd, payload), ...]."""
    out = []
    cur = None
    for pkt in packets:
        cid = struct.unpack_from(">I", pkt, 0)[0]
        cmd_b = pkt[4]
        if cmd_b & passkey_uhid.TYPE_INIT:
            cmd = cmd_b & 0x7F
            bcnt = struct.unpack_from(">H", pkt, 5)[0]
            buf = bytearray(pkt[7:7 + min(bcnt, 57)])
            if len(buf) >= bcnt:
                out.append((cid, cmd, bytes(buf[:bcnt])))
            else:
                cur = [cid, cmd, bcnt, buf]
        elif cur is not None and cid == cur[0]:
            rem = cur[2] - len(cur[3])
            cur[3].extend(pkt[5:5 + min(rem, 59)])
            if len(cur[3]) >= cur[2]:
                out.append((cur[0], cur[1], bytes(cur[3][:cur[2]])))
                cur = None
    return out


class PasskeyStoreTest(unittest.TestCase):
    def test_decode_and_sign_es256(self) -> None:
        pk_dict, pub, cred_id = _make_proton_es256_passkey()
        decoded = passkey_store.decode_proton_passkey(pk_dict)
        self.assertIsNotNone(decoded)
        assert decoded is not None
        self.assertEqual(decoded.rp_id, "login.microsoft.com")
        self.assertEqual(decoded.credential_id, cred_id)
        self.assertEqual(decoded.algorithm, -7)

        cdh = hashlib.sha256(b"challenge-1").digest()
        resp = passkey_store.sign_assertion(decoded, "login.microsoft.com", cdh, up=True, uv=True)
        auth_data = resp[2]
        self.assertEqual(len(auth_data), 37)
        self.assertEqual(auth_data[32], 0x1D)  # UP | UV | BE | BS
        pub.verify(resp[3], auth_data + cdh, ec.ECDSA(hashes.SHA256()))

        decoded.wipe()
        self.assertEqual(len(decoded.private_bytes), 0)

    def test_decode_and_sign_ed25519(self) -> None:
        pk_dict, pub, _ = _make_proton_ed25519_passkey()
        decoded = passkey_store.decode_proton_passkey(pk_dict)
        self.assertIsNotNone(decoded)
        assert decoded is not None
        cdh = hashlib.sha256(b"challenge-ed").digest()
        resp = passkey_store.sign_assertion(decoded, "github.com", cdh, up=True, uv=False)
        self.assertEqual(resp[2][32], 0x19)  # UP | BE | BS
        pub.verify(resp[3], resp[2] + cdh)
        decoded.wipe()

    def test_skip_unsupported_mldsa_passkey(self) -> None:
        inner = {
            "cid": list(os.urandom(16)),
            "rid": "localhost",
            "key": {
                "kty": {"t": "assign", "c": "Reserved"},
                "alg": {"t": "assign", "c": "Reserved"},
                "par": [
                    [{"t": "int", "c": -1}, {"t": "bytes", "c": [0] * 1312}],
                    [{"t": "int", "c": -2}, {"t": "bytes", "c": [1] * 32}],
                ],
            },
        }
        pk_dict = {"rp_id": "localhost", "content": list(msgpack.packb({"v": 1, "c": list(msgpack.packb(inner))}))}
        self.assertIsNone(passkey_store.decode_proton_passkey(pk_dict))


class UhidProtocolTest(unittest.TestCase):
    def test_uhid_event_packing_and_parsing(self) -> None:
        c2 = passkey_uhid.pack_uhid_create2()
        self.assertEqual(len(c2), passkey_uhid.UHID_EVENT_SIZE)
        self.assertEqual(struct.unpack_from("<I", c2, 0)[0], passkey_uhid.UHID_CREATE2)

        in2 = passkey_uhid.pack_uhid_input2(b"\xaa" * 64)
        self.assertEqual(len(in2), passkey_uhid.UHID_EVENT_SIZE)
        self.assertEqual(struct.unpack_from("<IH", in2, 0), (passkey_uhid.UHID_INPUT2, 64))

        # UHID_OUTPUT with leading 0x00 report ID byte (65 bytes)
        raw65 = b"\x00" + b"\x55" * 64
        out_buf = struct.pack("<I", passkey_uhid.UHID_OUTPUT) + raw65.ljust(4096, b"\x00") + struct.pack("<HB", 65, 1)
        ev_type, pkt = passkey_uhid.parse_uhid_event(out_buf)
        self.assertEqual(ev_type, passkey_uhid.UHID_OUTPUT)
        self.assertEqual(pkt, b"\x55" * 64)

    def _init_channel(self, auth: passkey_uhid.VirtualAuthenticator, sent: list[bytes]) -> int:
        nonce = b"12345678"
        for pkt in passkey_uhid.encode_ctaphid_packets(passkey_uhid.CID_BROADCAST, passkey_uhid.CMD_INIT, nonce):
            auth.handle_packet(pkt)
        msgs = _reassemble(sent)
        sent.clear()
        self.assertEqual(len(msgs), 1)
        cid, cmd, payload = msgs[0]
        self.assertEqual(cid, passkey_uhid.CID_BROADCAST)
        self.assertEqual(cmd, passkey_uhid.CMD_INIT)
        self.assertEqual(payload[:8], nonce)
        return struct.unpack_from(">I", payload, 8)[0]

    def _send_cbor_and_wait(
        self,
        auth: passkey_uhid.VirtualAuthenticator,
        sent: list[bytes],
        cid: int,
        payload: bytes,
    ) -> tuple[int, dict | None]:
        sent.clear()
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CBOR, payload):
            auth.handle_packet(pkt)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            msgs = _reassemble(list(sent))
            cbor_msgs = [m for m in msgs if m[1] == passkey_uhid.CMD_CBOR]
            if cbor_msgs:
                body = cbor_msgs[-1][2]
                status = body[0]
                decoded = cbor.decode(body[1:]) if len(body) > 1 else None
                return status, decoded
            time.sleep(0.01)
        self.fail("Timed out waiting for CTAP2 CBOR response")

    def test_get_info_and_get_assertion_microsoft(self) -> None:
        pk_dict, pub, cred_id = _make_proton_es256_passkey("login.microsoft.com", "alice@example.com")
        meta = passkey_store.PasskeyMeta(
            share_id="s1",
            item_id="i1",
            title="Microsoft",
            rp_id="login.microsoft.com",
            rp_name="Microsoft",
            credential_id=cred_id,
            user_handle=b"user-handle-123",
            user_name="alice@example.com",
            user_display_name="Alice",
            algorithm=-7,
        )
        store = _FakeStore([(meta, pk_dict)])
        confirm_calls = []

        def fake_confirm(rp_id, matches, cancel_ev, **_kw):
            confirm_calls.append((rp_id, len(matches)))
            return passkey_uhid.ConfirmResult(approved=True, credential_id=cred_id, uv=True)

        sent: list[bytes] = []
        auth = passkey_uhid.VirtualAuthenticator(store, fake_confirm, sent.append)
        cid = self._init_channel(auth, sent)

        # GetInfo
        status, info = self._send_cbor_and_wait(auth, sent, cid, bytes([passkey_uhid.CTAP2_GET_INFO]))
        self.assertEqual(status, passkey_uhid.CTAP2_OK)
        self.assertEqual(info[0x03], passkey_store.PROTON_PASS_AAGUID)
        self.assertTrue(info[0x04]["rk"])
        self.assertTrue(info[0x04]["uv"])

        # Unknown RP silent probe (up=False) -> NO_CREDENTIALS immediately without prompting
        cdh = hashlib.sha256(b"ms-login").digest()
        req_unknown_probe = bytes([passkey_uhid.CTAP2_GET_ASSERTION]) + cbor.encode({
            1: "apple.com",
            2: cdh,
            5: {"up": False},
        })
        status, _ = self._send_cbor_and_wait(auth, sent, cid, req_unknown_probe)
        self.assertEqual(status, passkey_uhid.CTAP2_ERR_NO_CREDENTIALS)
        self.assertEqual(confirm_calls, [])

        # Unknown RP interactive (up=True) -> NEVER hijacks Chromium with immediate NO_CREDENTIALS;
        # waits silently until CTAPHID_CANCEL without prompting.
        sent.clear()
        req_unknown_interactive = bytes([passkey_uhid.CTAP2_GET_ASSERTION]) + cbor.encode({
            1: "apple.com",
            2: cdh,
            5: {"up": True, "uv": True},
        })
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CBOR, req_unknown_interactive):
            auth.handle_packet(pkt)
        time.sleep(0.15)
        self.assertEqual(confirm_calls, [])
        # Must NOT have returned NO_CREDENTIALS yet!
        early_cbor = [m for m in _reassemble(list(sent)) if m[1] == passkey_uhid.CMD_CBOR]
        self.assertEqual(early_cbor, [])
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CANCEL, b""):
            auth.handle_packet(pkt)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cbor_msgs = [m for m in _reassemble(list(sent)) if m[1] == passkey_uhid.CMD_CBOR]
            if cbor_msgs:
                self.assertEqual(cbor_msgs[-1][2][0], passkey_uhid.CTAP2_ERR_KEEPALIVE_CANCEL)
                break
            time.sleep(0.01)
        else:
            self.fail("Expected CTAP2_ERR_KEEPALIVE_CANCEL for cancelled unmatched up=True")

        # Silent pre-flight probe (up=False) for matching RP -> succeeds without prompting
        req_probe = bytes([passkey_uhid.CTAP2_GET_ASSERTION]) + cbor.encode({
            1: "login.microsoft.com",
            2: cdh,
            5: {"up": False},
        })
        status, resp_probe = self._send_cbor_and_wait(auth, sent, cid, req_probe)
        self.assertEqual(status, passkey_uhid.CTAP2_OK)
        self.assertEqual(resp_probe[2][32] & 0x01, 0)  # UP=0
        self.assertEqual(confirm_calls, [])

        # Real Microsoft discoverable sign-in (empty allowList, uv=True)
        req_ms = bytes([passkey_uhid.CTAP2_GET_ASSERTION]) + cbor.encode({
            1: "login.microsoft.com",
            2: cdh,
            5: {"up": True, "uv": True},
        })
        status, resp = self._send_cbor_and_wait(auth, sent, cid, req_ms)
        self.assertEqual(status, passkey_uhid.CTAP2_OK)
        self.assertEqual(confirm_calls, [("login.microsoft.com", 1)])
        self.assertEqual(resp[1]["id"], cred_id)
        self.assertEqual(resp[2][32], 0x1D)  # UP|UV|BE|BS
        pub.verify(resp[3], resp[2] + cdh, ec.ECDSA(hashes.SHA256()))

        # MakeCredential -> waits silently (never hijacks Chrome's create-passkey UI) until cancelled
        sent.clear()
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CBOR, bytes([passkey_uhid.CTAP2_MAKE_CREDENTIAL])):
            auth.handle_packet(pkt)
        time.sleep(0.15)
        self.assertEqual([m for m in _reassemble(list(sent)) if m[1] == passkey_uhid.CMD_CBOR], [])
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CANCEL, b""):
            auth.handle_packet(pkt)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cbor_msgs = [m for m in _reassemble(list(sent)) if m[1] == passkey_uhid.CMD_CBOR]
            if cbor_msgs:
                self.assertEqual(cbor_msgs[-1][2][0], passkey_uhid.CTAP2_ERR_KEEPALIVE_CANCEL)
                break
            time.sleep(0.01)
        else:
            self.fail("Expected CTAP2_ERR_KEEPALIVE_CANCEL for cancelled MakeCredential")

    def test_cancel_aborts_pending_assertion(self) -> None:
        pk_dict, _, cred_id = _make_proton_es256_passkey("login.microsoft.com")
        meta = passkey_store.PasskeyMeta(
            share_id="s1", item_id="i1", title="Epitech", rp_id="login.microsoft.com",
            rp_name="Microsoft", credential_id=cred_id, user_handle=b"u",
            user_name="a@b.c", user_display_name="A", algorithm=-7,
        )
        store = _FakeStore([(meta, pk_dict)])
        entered = threading.Event()

        def blocking_confirm(_rp_id, _matches, cancel_ev, **_kw):
            entered.set()
            cancel_ev.wait(timeout=2.0)
            return passkey_uhid.ConfirmResult(approved=False, cancelled=cancel_ev.is_set())

        sent: list[bytes] = []
        auth = passkey_uhid.VirtualAuthenticator(store, blocking_confirm, sent.append)
        cid = self._init_channel(auth, sent)

        cdh = hashlib.sha256(b"cancel-me").digest()
        req = bytes([passkey_uhid.CTAP2_GET_ASSERTION]) + cbor.encode({1: "login.microsoft.com", 2: cdh})
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CBOR, req):
            auth.handle_packet(pkt)
        self.assertTrue(entered.wait(timeout=1.0))

        # Send CTAPHID_CANCEL
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CANCEL, b""):
            auth.handle_packet(pkt)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            msgs = [m for m in _reassemble(list(sent)) if m[1] == passkey_uhid.CMD_CBOR]
            if msgs:
                self.assertEqual(msgs[-1][2][0], passkey_uhid.CTAP2_ERR_KEEPALIVE_CANCEL)
                return
            time.sleep(0.01)
        self.fail("Expected CTAP2_ERR_KEEPALIVE_CANCEL")

    def test_socket_reply_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "fido2.sock")
            broker = passkey_uhid.UserConfirmationBroker(sock_path)
            broker.start()
            try:
                ev = threading.Event()
                box = []
                broker._pending["req123"] = (ev, box)
                rc = passkey_uhid.send_reply(json.dumps({"id": "req123", "action": "approve"}), sock_path)
                self.assertEqual(rc, 0)
                self.assertTrue(ev.wait(timeout=1.0))
                self.assertEqual(box[0]["action"], "approve")
            finally:
                broker.stop()

    def test_refresh_action_rebuilds_index_without_answering_a_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "fido2.sock")
            refreshed = threading.Event()
            broker = passkey_uhid.UserConfirmationBroker(sock_path, on_refresh=refreshed.set)
            broker.start()
            try:
                ev = threading.Event()
                box: list = []
                # A single pending prompt accepts id-less replies; refresh must not be one.
                broker._pending["req123"] = (ev, box)
                self.assertEqual(passkey_uhid.send_refresh(sock_path), 0)
                self.assertTrue(refreshed.wait(timeout=1.0))
                self.assertFalse(ev.is_set())
                self.assertEqual(box, [])
            finally:
                broker.stop()

    def test_refresh_is_silent_when_no_daemon_is_running(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(passkey_uhid.send_refresh(os.path.join(td, "missing.sock")), 0)
            stale = os.path.join(td, "stale.sock")
            import socket as _socket
            srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            srv.bind(stale)
            srv.close()
            self.assertEqual(passkey_uhid.send_refresh(stale), 0, "a dead socket file is not an error")

    def test_client_commands_route_before_the_daemon(self) -> None:
        calls: list = []
        with unittest.mock.patch.object(passkey_uhid, "send_refresh", lambda: calls.append("refresh") or 0), \
                unittest.mock.patch.object(passkey_uhid, "send_reply", lambda payload: calls.append(payload) or 0), \
                unittest.mock.patch.object(passkey_uhid, "run_daemon", lambda *a: calls.append("daemon") or 0):
            self.assertEqual(passkey_uhid.client_command(["--refresh"]), 0)
            self.assertEqual(passkey_uhid.client_command(["--reply", '{"id":"x"}']), 0)
            self.assertIsNone(passkey_uhid.client_command(["--session-dir", "/tmp/x"]))
            self.assertIsNone(passkey_uhid.client_command([]))
            self.assertEqual(passkey_uhid.main(["--refresh"]), 0)
            self.assertEqual(passkey_uhid.main([]), 0)
        self.assertEqual(calls, ["refresh", '{"id":"x"}', "refresh", "daemon"])

    def test_reinit_on_busy_channel_cancels_the_pending_request(self) -> None:
        pk_dict, _, cred_id = _make_proton_es256_passkey("login.microsoft.com")
        meta = passkey_store.PasskeyMeta(
            share_id="s1", item_id="i1", title="Epitech", rp_id="login.microsoft.com",
            rp_name="Microsoft", credential_id=cred_id, user_handle=b"u",
            user_name="a@b.c", user_display_name="A", algorithm=-7,
        )
        entered = threading.Event()
        cancelled = threading.Event()

        def blocking_confirm(_rp_id, _matches, cancel_ev, **_kw):
            entered.set()
            if cancel_ev.wait(timeout=2.0):
                cancelled.set()
            return passkey_uhid.ConfirmResult(approved=False, cancelled=cancel_ev.is_set())

        sent: list[bytes] = []
        auth = passkey_uhid.VirtualAuthenticator(_FakeStore([(meta, pk_dict)]), blocking_confirm, sent.append)
        cid = self._init_channel(auth, sent)
        req = bytes([passkey_uhid.CTAP2_GET_ASSERTION]) + cbor.encode({1: "login.microsoft.com", 2: hashlib.sha256(b"x").digest()})
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_CBOR, req):
            auth.handle_packet(pkt)
        self.assertTrue(entered.wait(timeout=1.0))
        for pkt in passkey_uhid.encode_ctaphid_packets(cid, passkey_uhid.CMD_INIT, os.urandom(8)):
            auth.handle_packet(pkt)
        self.assertTrue(cancelled.wait(timeout=1.0))


class AllowListMissTest(unittest.TestCase):
    """A site that names other passkeys gets silence on the wire and a hint in the bar."""

    def _request(self, allow_ids, entries):
        notes: list[tuple[str, dict]] = []
        sent: list[bytes] = []
        auth = passkey_uhid.VirtualAuthenticator(
            _FakeStore(entries),
            lambda *_a, **_k: self.fail("no prompt without a match"),
            sent.append,
            notify_fn=lambda method, payload: notes.append((method, payload)),
        )
        cancel = threading.Event()
        params = {1: "login.microsoft.com", 2: hashlib.sha256(b"x").digest(), 5: {"up": True}}
        if allow_ids is not None:
            params[3] = [{"type": "public-key", "id": cid} for cid in allow_ids]
        box = []
        worker = threading.Thread(
            target=lambda: box.append(auth._ctap2_get_assertion(cbor.encode(params), cancel, [0]))
        )
        worker.start()
        time.sleep(0.15)
        self.assertTrue(worker.is_alive(), "the request stays pending instead of answering NO_CREDENTIALS")
        cancel.set()
        worker.join(timeout=2.0)
        return box[0], notes

    def _entry(self):
        pk_dict, _, cred_id = _make_proton_es256_passkey("login.microsoft.com")
        meta = passkey_store.PasskeyMeta(
            share_id="s", item_id="i", title="Work", rp_id="login.microsoft.com", rp_name="Microsoft",
            credential_id=cred_id, user_handle=b"u", user_name="a@b.c", user_display_name="", algorithm=-7,
        )
        return meta, pk_dict

    def test_other_passkeys_for_a_site_we_know_are_explained_once(self):
        result, notes = self._request([b"someone-else-1", b"someone-else-2"], [self._entry()])
        self.assertEqual(result, (passkey_uhid.CTAP2_ERR_KEEPALIVE_CANCEL, None))
        self.assertEqual([method for method, _ in notes], ["flash"])
        self.assertEqual(notes[0][1]["tone"], "info")
        self.assertNotIn("a@b.c", json.dumps(notes), "the hint names no account")

    def test_sites_we_hold_nothing_for_stay_completely_silent(self):
        result, notes = self._request([b"someone-else-1"], [])
        self.assertEqual(result, (passkey_uhid.CTAP2_ERR_KEEPALIVE_CANCEL, None))
        self.assertEqual(notes, [])


class _ScriptedStore(passkey_store.ProtonPasskeyStore):
    """ProtonPasskeyStore with pass-cli replaced by scripted JSON documents."""

    def __init__(self, vaults, items_by_share, **kwargs):
        super().__init__(**kwargs)
        self.vaults = vaults
        self.items_by_share = items_by_share
        self.calls: list[list[str]] = []
        self.gate: threading.Event | None = None
        self.listing = threading.Event()

    def _run_cli(self, args, timeout=25.0):
        self.calls.append(list(args))
        if args[:2] == ["vault", "list"]:
            return self.vaults
        if args[:2] == ["item", "list"]:
            self.listing.set()
            if self.gate is not None:
                self.gate.wait(timeout=5.0)
            share = next(a.split("=", 1)[1] for a in args if a.startswith("--share-id="))
            return self.items_by_share.get(share)
        return None

    def list_calls(self) -> int:
        return sum(1 for call in self.calls if call[:2] == ["item", "list"])


def _login_with_passkey(item_id: str, title: str, pk_dict: dict) -> dict:
    return {"id": item_id, "content": {"title": title, "content": {"Login": {"passkeys": [pk_dict]}}}}


class PasskeyIndexTest(unittest.TestCase):
    def _store(self, **kwargs) -> _ScriptedStore:
        pk, _, _ = _make_proton_es256_passkey("github.com")
        return _ScriptedStore(
            {"vaults": [{"share_id": "-dash-share"}, {"share_id": "s2"}]},
            {"-dash-share": {"items": [_login_with_passkey("-dash-item", "GitHub", pk)]}, "s2": {"items": []}},
            **kwargs,
        )

    def test_listing_is_scoped_to_active_logins_and_dash_safe(self) -> None:
        store = self._store()
        entries = store.refresh_index(force=True)
        self.assertEqual([(e.share_id, e.item_id, e.rp_id) for e in entries], [("-dash-share", "-dash-item", "github.com")])
        listing = next(call for call in store.calls if call[:2] == ["item", "list"])
        self.assertIn("--share-id=-dash-share", listing)
        self.assertNotIn("--share-id", listing, "a dash-prefixed id must be joined to its flag")
        self.assertEqual(listing[listing.index("--filter-state") + 1], "active", "trashed items never sign in")
        self.assertEqual(listing[listing.index("--filter-type") + 1], "login")

        store.calls.clear()
        store.load_for_signing(entries[0])
        self.assertEqual(store.calls[0][:4], ["item", "view", "--share-id=-dash-share", "--item-id=-dash-item"])

    def test_empty_index_is_cached_instead_of_relisting(self) -> None:
        store = _ScriptedStore({"vaults": [{"share_id": "s1"}]}, {"s1": {"items": []}})
        self.assertEqual(store.find_matches("github.com"), [])
        self.assertEqual(store.find_matches("example.org"), [])
        self.assertEqual(store.list_calls(), 1, "a vault without passkeys is listed once per TTL")

    def test_failed_vault_keeps_its_known_passkeys(self) -> None:
        store = self._store()
        self.assertEqual(len(store.refresh_index(force=True)), 1)
        store.items_by_share["-dash-share"] = None
        self.assertEqual(len(store.refresh_index(force=True)), 1, "a vault that fails to list keeps its entries")
        store.vaults = None
        self.assertEqual(len(store.refresh_index(force=True)), 1, "a failed vault listing keeps the whole index")
        store.vaults = {"vaults": [{"share_id": "s2"}]}
        self.assertEqual(store.refresh_index(force=True), [], "a vault that is gone drops its entries")

    def test_new_passkey_is_visible_right_after_a_forced_refresh(self) -> None:
        store = self._store()
        self.assertEqual(store.find_matches("login.microsoft.com"), [])
        pk, _, _ = _make_proton_es256_passkey("login.microsoft.com")
        store.items_by_share["s2"] = {"items": [_login_with_passkey("i2", "Work", pk)]}
        self.assertEqual(store.refresh_index(force=False)[0].rp_id, "github.com", "the TTL still serves the old index")
        store.refresh_index(force=True)
        self.assertEqual([m.title for m in store.find_matches("login.microsoft.com")], ["Work"])

    def test_readers_are_not_blocked_and_refreshes_coalesce(self) -> None:
        store = self._store()
        store.refresh_index(force=True)
        baseline = store.list_calls()
        store.gate = threading.Event()
        store.listing.clear()

        first = threading.Thread(target=lambda: store.refresh_index(force=True))
        first.start()
        self.assertTrue(store.listing.wait(timeout=2.0))
        # A sign-in during the rebuild is answered from the current index at once.
        started = time.monotonic()
        self.assertEqual(len(store.find_matches("github.com")), 1)
        self.assertLess(time.monotonic() - started, 1.0)

        # Two more forced requests arrive mid-rebuild: together they cost one extra pass.
        waiters = [threading.Thread(target=lambda: store.refresh_index(force=True)) for _ in range(2)]
        for waiter in waiters:
            waiter.start()
        time.sleep(0.1)
        store.gate.set()
        for thread in [first, *waiters]:
            thread.join(timeout=5.0)
            self.assertFalse(thread.is_alive())
        self.assertEqual(store.list_calls() - baseline, 4, "two vaults listed twice: the rebuild plus one catch-up pass")

    def test_index_never_holds_key_material(self) -> None:
        store = self._store()
        entry = store.refresh_index(force=True)[0]
        fields = {f.name for f in passkey_store.dataclasses.fields(entry)}
        self.assertFalse(fields & {"private_bytes", "content", "key"})
        self.assertNotIn("content", entry.to_ui_dict())


class FingerprintStatusTest(unittest.TestCase):
    def _confirm(self, outputs: list[tuple[int, str]]) -> tuple[passkey_uhid.ConfirmResult, list[tuple[str, dict]]]:
        notes: list[tuple[str, dict]] = []
        runs = iter(outputs)

        class FakeProc:
            def __init__(self, *_a, **_k) -> None:
                self.returncode, self._out = next(runs)

            def communicate(self, timeout=None):
                return self._out, ""

            def poll(self):
                return self.returncode

            def terminate(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as td, \
                unittest.mock.patch.object(passkey_uhid, "has_enrolled_fingerprint", lambda: True), \
                unittest.mock.patch.object(passkey_uhid.subprocess, "Popen", FakeProc), \
                unittest.mock.patch.object(passkey_uhid.time, "sleep", lambda _s: None), \
                unittest.mock.patch.object(passkey_uhid, "_notify_omarchy_shell", lambda method, payload=None: notes.append((method, payload or {}))):
            broker = passkey_uhid.UserConfirmationBroker(os.path.join(td, "fp.sock"))
            result = broker.confirm("github.com", [], threading.Event(), timeout_s=0.4)
        return result, notes

    def test_exhausted_attempts_tell_the_bar_to_stop_waiting(self) -> None:
        result, notes = self._confirm([(1, "verify-no-match"), (1, "verify-no-match"), (1, "verify-no-match")])
        self.assertFalse(result.approved)
        statuses = [payload for method, payload in notes if method == "passkeyStatus"]
        self.assertEqual([s["status"] for s in statuses], ["No match — try again", "No match — try again", "Fingerprint not recognised"])
        self.assertNotIn("fingerprint", statuses[0], "a retry keeps the reader waiting")
        self.assertIs(statuses[-1]["fingerprint"], False)

    def test_reader_error_stops_the_pulse_and_keeps_the_prompt_open(self) -> None:
        result, notes = self._confirm([(1, "verify-disconnected")])
        self.assertFalse(result.approved)
        self.assertFalse(result.cancelled)
        statuses = [payload for method, payload in notes if method == "passkeyStatus"]
        self.assertEqual(statuses, [{"id": statuses[0]["id"], "status": "Fingerprint unavailable", "fingerprint": False}])
        self.assertEqual(notes[0][0], "passkeyPrompt")
        self.assertEqual(notes[-1][0], "passkeyClear")

    def test_match_approves_without_an_ended_status(self) -> None:
        result, notes = self._confirm([(0, "verify-match")])
        self.assertTrue(result.approved)
        self.assertEqual([method for method, _ in notes], ["passkeyPrompt", "passkeyClear"])


class AccountSelectionTest(unittest.TestCase):
    """The bar can switch account before a fingerprint touch or a click approves."""

    def setUp(self) -> None:
        self.metas = [
            passkey_store.PasskeyMeta(
                share_id="s", item_id=f"i{n}", title=f"Account {n}", rp_id="github.com", rp_name="GitHub",
                credential_id=bytes([n]) * 16, user_handle=b"u", user_name=f"user{n}@example.com",
                user_display_name="", algorithm=-7,
            )
            for n in (1, 2, 3)
        ]

    @staticmethod
    def _b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def _run(self, script, *, fingerprint: bool) -> passkey_uhid.ConfirmResult:
        """Run confirm(); `script(broker, req_id, touch)` plays the bar's part."""
        notes: list[tuple[str, dict]] = []
        prompted = threading.Event()
        touch = threading.Event()

        def notify(method, payload=None):
            notes.append((method, payload or {}))
            if method == "passkeyPrompt":
                prompted.set()

        class FakeProc:
            returncode = 0

            def __init__(self, *_a, **_k) -> None:
                pass

            def communicate(self, timeout=None):
                touch.wait(timeout=3.0)
                return ("verify-match" if touch.is_set() else ""), ""

            def poll(self):
                return 0 if touch.is_set() else None

            def terminate(self) -> None:
                touch.set()

        box: list[passkey_uhid.ConfirmResult] = []
        with tempfile.TemporaryDirectory() as td, \
                unittest.mock.patch.object(passkey_uhid, "has_enrolled_fingerprint", lambda: fingerprint), \
                unittest.mock.patch.object(passkey_uhid.subprocess, "Popen", FakeProc), \
                unittest.mock.patch.object(passkey_uhid, "_notify_omarchy_shell", notify):
            broker = passkey_uhid.UserConfirmationBroker(os.path.join(td, "sel.sock"))
            worker = threading.Thread(
                target=lambda: box.append(broker.confirm("github.com", self.metas, threading.Event(), timeout_s=3.0))
            )
            worker.start()
            self.assertTrue(prompted.wait(timeout=2.0))
            prompt = notes[0][1]
            self.assertIs(prompt["selectable"], True)
            script(broker, prompt["id"], touch)
            worker.join(timeout=4.0)
            self.assertFalse(worker.is_alive())
        return box[0]

    def test_fingerprint_signs_in_with_the_account_the_bar_shows(self) -> None:
        def script(broker, req_id, touch):
            broker._deliver({"id": req_id, "action": "select", "credentialId": self._b64(self.metas[2].credential_id)})
            time.sleep(0.15)
            touch.set()

        result = self._run(script, fingerprint=True)
        self.assertTrue(result.approved)
        self.assertEqual(result.credential_id, self.metas[2].credential_id)

    def test_fingerprint_without_a_selection_uses_the_first_account(self) -> None:
        result = self._run(lambda _broker, _req_id, touch: touch.set(), fingerprint=True)
        self.assertTrue(result.approved)
        self.assertEqual(result.credential_id, self.metas[0].credential_id)

    def test_select_never_approves_and_unknown_ids_are_ignored(self) -> None:
        def script(broker, req_id, _touch):
            broker._deliver({"id": req_id, "action": "select", "credentialId": self._b64(self.metas[1].credential_id)})
            broker._deliver({"id": req_id, "action": "select", "credentialId": self._b64(b"not-one-of-ours")})
            broker._deliver({"id": req_id, "action": "select", "credentialId": "%%%"})
            time.sleep(0.2)
            broker._deliver({"id": req_id, "action": "approve"})

        result = self._run(script, fingerprint=False)
        self.assertTrue(result.approved)
        self.assertEqual(result.credential_id, self.metas[1].credential_id, "approve without an id keeps the selection")

    def test_dismiss_after_a_selection_still_denies(self) -> None:
        def script(broker, req_id, _touch):
            broker._deliver({"id": req_id, "action": "select", "credentialId": self._b64(self.metas[1].credential_id)})
            broker._deliver({"id": req_id, "action": "cancel"})

        result = self._run(script, fingerprint=False)
        self.assertFalse(result.approved)
        self.assertFalse(result.cancelled)


if __name__ == "__main__":
    unittest.main()
