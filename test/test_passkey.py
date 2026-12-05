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


if __name__ == "__main__":
    unittest.main()
