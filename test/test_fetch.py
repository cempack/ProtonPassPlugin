#!/usr/bin/env python3
"""Unit tests for fetch.py lock, timeout, and vault failure behavior."""

from __future__ import annotations

import fcntl
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fetch  # noqa: E402


def share_id_from_args(args: list[str]) -> str:
    for arg in args:
        if arg.startswith("--share-id="):
            return arg.split("=", 1)[1]
    if "--share-id" in args:
        return args[args.index("--share-id") + 1]
    raise AssertionError(f"missing share-id in {args}")


def _login_item(item_id: str, share_id: str, title: str) -> dict:
    return {
        "id": item_id,
        "share_id": share_id,
        "title": title,
        "item_type": "login",
        "state": "Active",
    }


class FetchTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._old_home = os.environ.get("HOME")
        self._old_xdg = os.environ.get("XDG_CACHE_HOME")
        os.environ["HOME"] = self._tmp.name
        # Ensure XDG does not divert the lock/cache root away from PassService.
        os.environ["XDG_CACHE_HOME"] = os.path.join(self._tmp.name, "xdg-cache-should-be-ignored")
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        if self._old_xdg is None:
            os.environ.pop("XDG_CACHE_HOME", None)
        else:
            os.environ["XDG_CACHE_HOME"] = self._old_xdg

    def _capture_main(self, argv: list[str] | None = None) -> tuple[int, dict]:
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv or ["fetch.py", "pass-cli"]):
            with mock.patch.object(sys, "stdout", buf):
                code = fetch.main()
        line = (buf.getvalue().strip().splitlines() or [""])[-1]
        payload = json.loads(line) if line else {}
        return code, payload


class SessionDirTests(FetchTestCase):
    def test_default_session_dir_is_private_to_the_plugin(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "", "HOME": "/home/u"}):
            self.assertEqual(fetch.session_dir(), "/home/u/.local/share/omarchy-proton-pass")

    def test_xdg_data_home_is_respected(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/data"}):
            self.assertEqual(fetch.session_dir(), "/data/omarchy-proton-pass")

    def test_cli_env_uses_private_session_and_dbus_keyring(self) -> None:
        env = {"HOME": "/home/u", "XDG_DATA_HOME": ""}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(fetch, "ensure_omarchy_keyring"):
            cli_env = fetch.cli_env()
        self.assertEqual(cli_env["PROTON_PASS_SESSION_DIR"], "/home/u/.local/share/omarchy-proton-pass")
        self.assertEqual(cli_env["PROTON_PASS_LINUX_KEYRING"], "dbus")

    def test_session_dir_from_the_service_is_not_overridden(self) -> None:
        env = {"PROTON_PASS_SESSION_DIR": "/custom"}
        with mock.patch.dict(os.environ, env), mock.patch.object(fetch, "ensure_omarchy_keyring"):
            self.assertEqual(fetch.cli_env()["PROTON_PASS_SESSION_DIR"], "/custom")


def _secret_login(item_id: str = "i1", share_id: str = "s1") -> dict:
    return {
        "id": item_id,
        "share_id": share_id,
        "vault_id": "v1",
        "state": "Active",
        "flags": ["Pinned"],
        "create_time": "2026-01-01T00:00:00",
        "modify_time": "2026-01-02T00:00:00",
        "content": {
            "title": "GitHub",
            "note": "NOTE-SECRET",
            "content": {
                "Login": {
                    "username": "octo",
                    "email": "octo@example.com",
                    "password": "PASSWORD-SECRET",
                    "urls": ["https://github.com", ""],
                    "totp_uri": "otpauth://totp/x?secret=TOTPSECRETSEED",
                    "passkeys": [],
                }
            },
            "extra_fields": [{"name": "pin", "content": {"Hidden": "FIELD-SECRET"}}],
        },
    }


class SanitizeTests(unittest.TestCase):
    def test_login_keeps_metadata_and_drops_every_secret(self) -> None:
        clean = fetch.sanitize_item(_secret_login(), "Personal")
        self.assertEqual(clean["title"], "GitHub")
        self.assertEqual(clean["item_type"], "login")
        self.assertEqual(clean["username"], "octo")
        self.assertEqual(clean["email"], "octo@example.com")
        self.assertEqual(clean["urls"], ["https://github.com"])
        self.assertTrue(clean["has_totp"])
        self.assertTrue(clean["complete"])
        self.assertEqual(clean["flags"], ["Pinned"])
        text = json.dumps(clean)
        for secret in ("PASSWORD-SECRET", "TOTPSECRETSEED", "NOTE-SECRET", "FIELD-SECRET", "totp_uri", "password"):
            self.assertNotIn(secret, text)

    def test_passkeys_reduce_to_count_and_domains_only(self) -> None:
        raw = _secret_login()
        raw["content"]["content"]["Login"]["passkeys"] = [
            {
                "key_id": "KEY-ID-SECRET",
                "rp_id": "GitHub.com",
                "domain": "github.com",
                "rp_name": "GitHub",
                "user_name": "octo-handle",
                "credential_id": [1, 2, 3],
                "user_handle": [4, 5, 6],
                "content": [222, 173, 190, 239],
            },
            {"domain": "github.com", "content": [1]},
            {"rp_id": "login.microsoft.com", "content": [2]},
            {"rp_id": "bad domain\x1b[31m", "content": [3]},
            "not-a-passkey",
        ]
        clean = fetch.sanitize_item(raw, "Personal")
        self.assertTrue(clean["has_passkey"])
        self.assertEqual(clean["passkey_count"], 4)
        self.assertEqual(clean["passkey_domains"], ["github.com", "login.microsoft.com"])
        text = json.dumps(clean)
        for secret in ("KEY-ID-SECRET", "octo-handle", "credential_id", "user_handle", "222", "content"):
            self.assertNotIn(secret, text)

    def test_logins_without_passkeys_carry_no_passkey_keys(self) -> None:
        clean = fetch.sanitize_item(_secret_login(), "Personal")
        for key in ("has_passkey", "passkey_count", "passkey_domains"):
            self.assertNotIn(key, clean)
        listing_only = fetch.sanitize_item({"id": "x", "title": "T", "item_type": "login", "passkeys": "nope"}, "V")
        self.assertNotIn("has_passkey", listing_only)

    def test_passkey_domain_list_is_bounded(self) -> None:
        raw = _secret_login()
        raw["content"]["content"]["Login"]["passkeys"] = [
            {"rp_id": f"site{i}.example", "content": [i]} for i in range(40)
        ]
        clean = fetch.sanitize_item(raw, "Personal")
        self.assertEqual(clean["passkey_count"], 40)
        self.assertEqual(len(clean["passkey_domains"]), fetch.MAX_PASSKEY_DOMAINS)

    def test_type_comes_from_the_content_tag(self) -> None:
        for tag, kind in fetch.CONTENT_TAGS.items():
            raw = {"id": "x", "content": {"title": "t", "content": {tag: {"number": "4111111111111111"}}}}
            clean = fetch.sanitize_item(raw, "V")
            self.assertEqual(clean["item_type"], kind)
            self.assertNotIn("4111111111111111", json.dumps(clean))

    def test_metadata_only_listing_still_works(self) -> None:
        clean = fetch.sanitize_item({"id": "x", "title": "T", "item_type": "login"}, "V")
        self.assertEqual(clean["title"], "T")
        self.assertFalse(clean["has_totp"])
        self.assertFalse(clean["complete"])

    def test_items_without_an_id_are_dropped(self) -> None:
        self.assertIsNone(fetch.sanitize_item({"title": "no id"}, "V"))
        self.assertIsNone(fetch.sanitize_item("nope", "V"))

    def test_mixed_case_item_type_and_flat_content_and_extra_totp(self) -> None:
        raw = {
            "id": "i-extra",
            "share_id": "s1",
            "item_type": "Login",
            "content": {
                "title": "Portal",
                "Login": {"username": "u1", "email": "u1@example.com", "urls": ["https://portal.example"]},
                "extra_fields": [{"name": "Backup 2FA", "content": {"Totp": "otpauth://totp/x?secret=GEZDGNBV"}}],
            },
        }
        clean = fetch.sanitize_item(raw, "Work")
        self.assertIsNotNone(clean)
        self.assertEqual(clean["item_type"], "login")
        self.assertEqual(clean["username"], "u1")
        self.assertTrue(clean["has_totp"])
        self.assertNotIn("GEZDGNBV", json.dumps(clean))

    def test_alias_email_extracted_from_nested_payload(self) -> None:
        clean = fetch.sanitize_item({
            "id": "al2",
            "share_id": "s1",
            "content": {"title": "News", "content": {"Alias": {"email": "news.99@passmail.net"}}},
        }, "Personal")
        self.assertIsNotNone(clean)
        self.assertEqual(clean["item_type"], "alias")
        self.assertEqual(clean["email"], "news.99@passmail.net")
        self.assertTrue(clean["complete"])


class ShowSecretsFallbackTests(FetchTestCase):
    def test_falls_back_to_metadata_when_show_secrets_is_refused(self) -> None:
        calls = []

        def fake(cli, args, timeout=None):
            calls.append(args)
            if "--show-secrets" in args:
                return subprocess.CompletedProcess(args, 1, "", "show-secrets is not allowed")
            return subprocess.CompletedProcess(args, 0, json.dumps({"items": [_login_item("a", "s1", "A")]}), "")

        with mock.patch.object(fetch, "run_cli", side_effect=fake):
            result = fetch.list_vault_items("pass-cli", {"share_id": "s1", "name": "V"})
        self.assertTrue(result["ok"])
        self.assertEqual([item["title"] for item in result["items"]], ["A"])
        self.assertEqual(len(calls), 2)

    def test_session_errors_do_not_retry(self) -> None:
        calls = []

        def fake(cli, args, timeout=None):
            calls.append(args)
            return subprocess.CompletedProcess(args, 1, "", "This operation requires an authenticated client. Run pass-cli login")

        with mock.patch.object(fetch, "run_cli", side_effect=fake):
            result = fetch.list_vault_items("pass-cli", {"share_id": "s1", "name": "V"})
        self.assertEqual(result["status"], "unauthenticated")
        self.assertEqual(len(calls), 1)

    def test_timeout_does_not_retry_without_show_secrets(self) -> None:
        calls = []

        def fake(cli, args, timeout=None):
            calls.append(args)
            return subprocess.CompletedProcess(args, 124, "", "timeout waiting for pass-cli")

        with mock.patch.object(fetch, "run_cli", side_effect=fake):
            result = fetch.list_vault_items("pass-cli", {"share_id": "s1", "name": "V"})
        self.assertFalse(result["ok"])
        self.assertEqual(len(calls), 1)


class LockTests(FetchTestCase):
    def test_lock_path_matches_home_cache_omarchy(self) -> None:
        expected = os.path.join(self._tmp.name, ".cache", "omarchy", "proton-pass-fetch.lock")
        self.assertEqual(fetch.lock_file_path(), expected)
        self.assertEqual(
            fetch.cache_dir(),
            os.path.join(self._tmp.name, ".cache", "omarchy"),
        )
        self.assertNotIn("xdg-cache-should-be-ignored", fetch.lock_file_path())

    def test_contending_process_returns_busy_without_cli(self) -> None:
        lock_path = fetch.lock_file_path()
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        holder = open(lock_path, "a+", encoding="utf-8")
        self.addCleanup(holder.close)
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        with mock.patch.object(fetch, "run_cli") as run_cli:
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code, payload = self._capture_main()

        self.assertEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertEqual(payload.get("status"), "busy")
        self.assertEqual(payload.get("items"), [])
        self.assertNotIn("password", json.dumps(payload))
        run_cli.assert_not_called()

    def test_lock_releases_so_second_run_can_acquire(self) -> None:
        info = subprocess.CompletedProcess(
            ["pass-cli", "info"], 0, '{"email":"a@b.c"}', ""
        )
        vaults = subprocess.CompletedProcess(
            ["pass-cli", "vault", "list"], 0, "[]", ""
        )

        def fake_run(cli: str, args: list[str], timeout=None):
            if args[:1] == ["info"]:
                return info
            if args[:2] == ["vault", "list"]:
                return vaults
            raise AssertionError(f"unexpected args: {args}")

        with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code1, payload1 = self._capture_main()
                code2, payload2 = self._capture_main()

        self.assertEqual(code1, 0)
        self.assertEqual(payload1.get("ok"), True)
        self.assertEqual(code2, 0)
        self.assertEqual(payload2.get("ok"), True)

        lock_path = fetch.lock_file_path()
        with open(lock_path, "a+", encoding="utf-8") as fd:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd.fileno(), fcntl.LOCK_UN)

    def test_lock_file_created_mode_0600(self) -> None:
        info = subprocess.CompletedProcess(
            ["pass-cli", "info"], 0, '{"email":"a@b.c"}', ""
        )
        vaults = subprocess.CompletedProcess(
            ["pass-cli", "vault", "list"], 0, "[]", ""
        )

        def fake_run(cli: str, args: list[str], timeout=None):
            if args[:1] == ["info"]:
                return info
            if args[:2] == ["vault", "list"]:
                return vaults
            raise AssertionError(f"unexpected args: {args}")

        with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code, payload = self._capture_main()

        self.assertEqual(code, 0)
        self.assertTrue(payload.get("ok"))
        mode = stat.S_IMODE(os.stat(fetch.lock_file_path()).st_mode)
        self.assertEqual(mode, 0o600)

    def test_wrong_owner_fails_safely_without_cli(self) -> None:
        lock_path = fetch.lock_file_path()
        os.makedirs(os.path.dirname(lock_path), mode=0o700, exist_ok=True)
        with open(lock_path, "w", encoding="utf-8"):
            pass

        real_fstat = os.fstat

        def fake_fstat(fd):
            st = real_fstat(fd)
            return os.stat_result(
                (st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid + 1, st.st_gid,
                 st.st_size, st.st_atime, st.st_mtime, st.st_ctime)
            )

        with mock.patch.object(os, "fstat", side_effect=fake_fstat):
            with mock.patch.object(fetch, "run_cli") as run_cli:
                with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                    code, payload = self._capture_main()

        self.assertEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertEqual(payload.get("status"), "error")
        self.assertNotEqual(payload.get("status"), "busy")
        self.assertEqual(payload.get("items"), [])
        run_cli.assert_not_called()

    def test_symlink_lock_path_fails_safely(self) -> None:
        if not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("O_NOFOLLOW unavailable")
        lock_path = fetch.lock_file_path()
        os.makedirs(os.path.dirname(lock_path), mode=0o700, exist_ok=True)
        target = os.path.join(self._tmp.name, "evil-target")
        with open(target, "w", encoding="utf-8") as fd:
            fd.write("x")
        os.symlink(target, lock_path)

        with mock.patch.object(fetch, "run_cli") as run_cli:
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code, payload = self._capture_main()

        self.assertEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertEqual(payload.get("status"), "error")
        self.assertEqual(payload.get("items"), [])
        run_cli.assert_not_called()

    def test_non_regular_lock_path_fails_safely(self) -> None:
        lock_path = fetch.lock_file_path()
        os.makedirs(lock_path, mode=0o700, exist_ok=True)
        with mock.patch.object(fetch, "run_cli") as run_cli:
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code, payload = self._capture_main()
        self.assertEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertEqual(payload.get("status"), "error")
        run_cli.assert_not_called()


class TimeoutTests(FetchTestCase):
    def test_run_cli_passes_timeout_and_maps_expiry(self) -> None:
        expired = subprocess.TimeoutExpired(cmd=["pass-cli", "info"], timeout=12)

        with mock.patch("subprocess.run", side_effect=expired) as run:
            result = fetch.run_cli("pass-cli", ["info", "--output", "json"], timeout=12)

        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs.get("timeout"), 12)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timeout", (result.stderr or "").lower())

    def test_info_timeout_returns_structured_error(self) -> None:
        timed_out = subprocess.CompletedProcess(
            ["pass-cli", "info"], 1, "", "timeout waiting for pass-cli"
        )

        with mock.patch.object(fetch, "run_cli", return_value=timed_out):
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code, payload = self._capture_main()

        self.assertEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertEqual(payload.get("status"), "error")
        self.assertNotIn("password", json.dumps(payload).lower())

    def test_every_cli_path_has_a_finite_default_timeout(self) -> None:
        vaults = [
            {"share_id": "share-1", "name": "Personal"},
            {"share_id": "share-2", "name": "Work"},
        ]

        def fake_subprocess_run(command, **kwargs):
            if command[1:2] == ["info"]:
                stdout = '{"email":"a@b.c"}'
            elif command[1:3] == ["vault", "list"]:
                stdout = json.dumps(vaults)
            elif command[1:3] == ["item", "list"]:
                stdout = '{"items":[]}'
            else:
                raise AssertionError(f"unexpected command: {command}")
            return subprocess.CompletedProcess(command, 0, stdout, "")

        buf = io.StringIO()
        with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
            with mock.patch.object(subprocess, "run", side_effect=fake_subprocess_run) as run:
                with mock.patch.object(sys, "stdout", buf):
                    fetch.scan("pass-cli")

        self.assertGreaterEqual(run.call_count, 4)
        for call in run.call_args_list:
            timeout = call.kwargs.get("timeout")
            self.assertIsNotNone(timeout)
            self.assertGreater(timeout, 0)

    def test_run_cli_maps_file_not_found_and_permission_error(self) -> None:
        with mock.patch.object(fetch, "cli_env", return_value={}):
            with mock.patch("subprocess.run", side_effect=FileNotFoundError("no such file")):
                res1 = fetch.run_cli("pass-cli", ["info"])
            with mock.patch("subprocess.run", side_effect=PermissionError("permission denied")):
                res2 = fetch.run_cli("pass-cli", ["info"])
        self.assertEqual(res1.returncode, 127)
        self.assertEqual(fetch.classify(res1.stderr, res1.returncode), "missing")
        self.assertEqual(res2.returncode, 126)
        self.assertIn("permission", res2.stderr.lower())

    def test_non_executable_cli_path_reports_missing(self) -> None:
        fake_cli = os.path.join(self._tmp.name, "not-exec")
        with open(fake_cli, "w", encoding="utf-8") as fd:
            fd.write("#!/bin/sh\n")
        os.chmod(fake_cli, 0o600)
        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            fetch.scan(fake_cli)
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["status"], "missing")


class ClassificationTests(unittest.TestCase):
    def test_sqlcipher_and_database_key_failures_require_migration(self) -> None:
        messages = [
            "sqlcipher_page_cipher: hmac check failed for pgno=1",
            "Failed to open encrypted database: file is not a database. The encryption key may not match",
            "sqlite3Codec: error decrypting page 1 data",
            "Database decryption failed because the database key is incorrect",
        ]
        for message in messages:
            with self.subTest(message=message):
                self.assertEqual(fetch.classify(message, 1), "migration-required")

    def test_generic_login_network_and_password_text_are_not_session_errors(self) -> None:
        messages = [
            "Could not load login item",
            "Network login request failed",
            "Password authentication failed",
            "Unauthorized network response",
        ]
        for message in messages:
            with self.subTest(message=message):
                self.assertEqual(fetch.classify(message, 1), "error")

    def test_precise_session_messages_remain_unauthenticated(self) -> None:
        for message in [
            "Please login first",
            "There is no session",
            "Not logged in",
            "Error: Local encryption key not found but local data exists. Forcing logout for security.\nRun 'pass-cli login' to authenticate again.",
        ]:
            with self.subTest(message=message):
                self.assertEqual(fetch.classify(message, 1), "unauthenticated")


class PartialVaultTests(FetchTestCase):
    def test_one_vault_failure_keeps_other_vault_items(self) -> None:
        info = subprocess.CompletedProcess(
            ["pass-cli", "info"], 0, '{"email":"a@b.c"}', ""
        )
        vaults = subprocess.CompletedProcess(
            ["pass-cli", "vault", "list"],
            0,
            json.dumps(
                [
                    {"share_id": "share-ok", "name": "Personal"},
                    {"share_id": "share-bad", "name": "Broken"},
                ]
            ),
            "",
        )
        ok_items = subprocess.CompletedProcess(
            ["pass-cli", "item", "list"],
            0,
            json.dumps({"items": [_login_item("item-1", "share-ok", "GitHub")]}),
            "",
        )
        bad_items = subprocess.CompletedProcess(
            ["pass-cli", "item", "list"], 1, "", "vault unavailable"
        )

        def fake_run(cli: str, args: list[str], timeout=None):
            if args[:1] == ["info"]:
                return info
            if args[:2] == ["vault", "list"]:
                return vaults
            if args[:2] == ["item", "list"]:
                share = share_id_from_args(args)
                if share == "share-ok":
                    return ok_items
                if share == "share-bad":
                    return bad_items
            raise AssertionError(f"unexpected args: {args}")

        with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                code, payload = self._capture_main()

        self.assertEqual(code, 0)
        self.assertEqual(payload.get("ok"), True)
        self.assertEqual(payload.get("status"), "partial")
        self.assertEqual(payload.get("email"), "a@b.c")
        items = payload.get("items") or []
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "GitHub")
        self.assertEqual(items[0]["vault_name"], "Personal")
        warning = payload.get("warning") or {}
        self.assertEqual(warning.get("kind"), "partial-vault-failure")
        self.assertEqual(warning.get("failedVaultCount"), 1)
        self.assertEqual(warning.get("failedVaultNames"), ["Broken"])
        self.assertEqual(warning.get("failedShareIds"), ["share-bad"])
        self.assertIn("Broken", warning.get("message", ""))
        self.assertNotIn("vault unavailable", json.dumps(warning))
        dumped = json.dumps(payload)
        self.assertNotIn("password", dumped)
        self.assertNotIn("--show-secrets", dumped)

    def test_vault_timeout_is_a_sanitized_partial_warning(self) -> None:
        info = subprocess.CompletedProcess(["pass-cli", "info"], 0, '{"email":"a@b.c"}', "")
        vaults = subprocess.CompletedProcess(
            ["pass-cli", "vault", "list"],
            0,
            json.dumps([
                {"share_id": "ok", "name": "Personal"},
                {"share_id": "slow", "name": "Slow\nVault\u001b[31m"},
            ]),
            "",
        )

        def fake_run(cli: str, args: list[str], timeout=None):
            if args[:1] == ["info"]:
                return info
            if args[:2] == ["vault", "list"]:
                return vaults
            share = share_id_from_args(args)
            if share == "ok":
                return subprocess.CompletedProcess(
                    args, 0, json.dumps({"items": [_login_item("item-1", "ok", "GitHub")]}), ""
                )
            return subprocess.CompletedProcess(args, 124, "", "timeout waiting for pass-cli: internal detail")

        with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                _, payload = self._capture_main()

        self.assertTrue(payload.get("ok"))
        self.assertEqual(payload.get("status"), "partial")
        warning = payload.get("warning") or {}
        self.assertEqual(warning.get("failedVaultCount"), 1)
        self.assertEqual(warning.get("failedVaultNames"), ["Slow Vault"])
        self.assertNotIn("internal detail", json.dumps(payload))

    def test_worker_count_is_capped_at_four_and_vault_count(self) -> None:
        vaults = [{"share_id": f"share-{idx}", "name": f"Vault {idx}"} for idx in range(7)]
        info = subprocess.CompletedProcess(["pass-cli", "info"], 0, '{"email":"a@b.c"}', "")
        vault_result = subprocess.CompletedProcess(
            ["pass-cli", "vault", "list"], 0, json.dumps(vaults), ""
        )
        real_executor = fetch.ThreadPoolExecutor
        seen_workers = []

        def recording_executor(*args, **kwargs):
            seen_workers.append(kwargs.get("max_workers", args[0] if args else None))
            return real_executor(*args, **kwargs)

        def fake_run(cli: str, args: list[str], timeout=None):
            if args[:1] == ["info"]:
                return info
            if args[:2] == ["vault", "list"]:
                return vault_result
            return subprocess.CompletedProcess(args, 0, '{"items":[]}', "")

        with mock.patch.object(fetch, "ThreadPoolExecutor", side_effect=recording_executor):
            with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
                with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                    _, payload = self._capture_main()

        self.assertTrue(payload.get("ok"))
        self.assertEqual(seen_workers, [4])

    def test_all_vault_failures_are_not_reported_as_success(self) -> None:
        info = subprocess.CompletedProcess(["pass-cli", "info"], 0, '{"email":"a@b.c"}', "")
        vaults = subprocess.CompletedProcess(
            ["pass-cli", "vault", "list"],
            0,
            json.dumps([{"share_id": "bad", "name": "Broken"}]),
            "",
        )

        def fake_run(cli: str, args: list[str], timeout=None):
            if args[:1] == ["info"]:
                return info
            if args[:2] == ["vault", "list"]:
                return vaults
            return subprocess.CompletedProcess(args, 1, "", "private backend detail")

        with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
            with mock.patch.object(fetch.shutil, "which", return_value="/usr/bin/pass-cli"):
                _, payload = self._capture_main()

        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("status"), "error")
        self.assertEqual((payload.get("warning") or {}).get("failedVaultNames"), ["Broken"])
        self.assertNotIn("private backend detail", json.dumps(payload))

    def test_share_id_starting_with_dash_is_joined_to_flag(self) -> None:
        share_id = "-XMlw7-WpkQabc"
        vault = {"share_id": share_id, "name": "Personal"}
        captured: list[list[str]] = []

        def fake_run(cli: str, args: list[str], timeout=None):
            captured.append(list(args))
            return subprocess.CompletedProcess(args, 0, '{"items":[]}', "")

        with mock.patch.object(fetch, "run_cli", side_effect=fake_run):
            result = fetch.list_vault_items("pass-cli", vault)

        self.assertTrue(result.get("ok"))
        self.assertEqual(len(captured), 1)
        args = captured[0]
        self.assertIn(f"--share-id={share_id}", args)
        self.assertNotIn("--share-id", args)
        self.assertNotIn(share_id, args)
        self.assertNotIn("--filter-type", args)
        self.assertIn("--filter-state", args)
        self.assertIn("active", args)

    def test_alias_keeps_alias_email(self) -> None:
        cleaned = fetch.sanitize_item({
            "id": "al1",
            "share_id": "s1",
            "alias_email": "shop.abc@passmail.net",
            "content": {"title": "Shop", "content": {"Alias": None}},
        }, "Personal")
        self.assertIsNotNone(cleaned)
        self.assertEqual(cleaned["item_type"], "alias")
        self.assertEqual(cleaned["email"], "shop.abc@passmail.net")
        self.assertTrue(cleaned["complete"])


if __name__ == "__main__":
    unittest.main()
