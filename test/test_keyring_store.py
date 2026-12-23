#!/usr/bin/env python3
"""Unit tests for Omarchy keyring file repair. Never asserts on secret values."""

from __future__ import annotations

import configparser
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import keyring_store  # noqa: E402


MULTILINE_JSON = """\
[keyring]
display-name=Default keyring
ctime=1
mtime=0
lock-on-idle=false
lock-after=false

[1]
item-type=0
display-name=Password for 'demo' on 'Proton'
secret={"UID": "abc", "vpn": "-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEANm3a
-----END PUBLIC KEY-----"}
mtime=2
ctime=2

[1:attribute0]
name=service
type=string
value=Proton

[2]
item-type=0
display-name=Chromium Safe Storage
secret=single-line-secret
mtime=3
ctime=3

[2:attribute0]
name=xdg:schema
type=string
value=chrome_libsecret_os_crypt_password_v2
"""


def unescape(value: str) -> str:
    table = {"s": " ", "t": "\t", "n": "\n", "r": "\r", "\\": "\\"}
    return re.sub(r"\\(.)", lambda m: table[m.group(1)], value)


class KeyringStoreTests(unittest.TestCase):
    def test_detects_multiline_secret(self) -> None:
        self.assertTrue(keyring_store.has_multiline_secrets(MULTILINE_JSON))
        self.assertFalse(
            keyring_store.has_multiline_secrets(
                "[keyring]\n[1]\nsecret=ok\nmtime=1\n"
            )
        )

    def test_repair_preserves_every_secret_and_other_line(self) -> None:
        tricky = ' lead\n[2]\n{"a":"x\\ny","b":"\\"q\\""}\r\nend\\\n'
        raw = MULTILINE_JSON.replace("secret=single-line-secret", "secret=" + tricky)
        raw = raw.replace("type=string\nvalue=Proton", "type=uint32\nvalue=7")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Default_keyring.keyring"
            path.write_bytes(raw.encode())
            before = keyring_store.has_multiline_secrets(raw)
            self.assertTrue(before and keyring_store.repair_keyring_file(path))
            parsed = configparser.RawConfigParser(strict=True)
            parsed.read_string(path.read_text())
            self.assertEqual(unescape(parsed["2"]["secret"]), tricky)
            self.assertIn("BEGIN PUBLIC KEY-----\n", unescape(parsed["1"]["secret"]))
            self.assertEqual(parsed["1:attribute0"]["type"], "uint32")
            self.assertFalse(keyring_store.repair_keyring_file(path))

    def test_unterminated_secret_is_left_alone(self) -> None:
        with self.assertRaises(ValueError):
            keyring_store.escape_secrets("[1]\nsecret=a\nb\n")

    def test_rewrite_is_noop_when_already_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Default_keyring.keyring"
            path.write_text(
                keyring_store.empty_keyring_text()
                + "\n[1]\nitem-type=0\ndisplay-name=x\nsecret=y\nmtime=1\nctime=1\n"
            )
            self.assertFalse(keyring_store.repair_keyring_file(path))

    def test_never_uses_gnome_create_label(self) -> None:
        self.assertEqual(keyring_store.OMARCHY_LABEL, "Default keyring")
        self.assertNotEqual(keyring_store.OMARCHY_LABEL, keyring_store.GNOME_CREATE_LABEL)

    def test_atomic_repair_sets_mode_0600_and_leaves_no_temp_files(self) -> None:
        import os
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Default_keyring.keyring"
            path.write_text(MULTILINE_JSON)
            os.chmod(path, 0o644)
            self.assertTrue(keyring_store.repair_keyring_file(path))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["Default_keyring.keyring"])

    def test_write_empty_keyring_creates_private_file_and_pointer(self) -> None:
        import os
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Default_keyring.keyring"
            self.assertTrue(keyring_store.repair_keyring_file(path))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual((Path(tmp) / "default").read_text(), "Default_keyring\n")


if __name__ == "__main__":
    unittest.main()
