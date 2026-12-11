#!/usr/bin/env python3
"""The gnome-keyring repair drop-in follows the installed script and never blocks the daemon."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ensure_keyring


class RepairDropinTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.plugin = self.home / ".config/omarchy/plugins/io.github.cempack.proton-pass"
        self.plugin.mkdir(parents=True)
        self.script = self.plugin / "ensure_keyring.py"
        self.script.write_text("")
        patcher = mock.patch.object(ensure_keyring.subprocess, "run")
        self.run = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def install(self, script: Path | None = None) -> str:
        return ensure_keyring.install_repair_dropin(str(self.home), script or self.script)

    def test_points_at_installed_script_and_is_non_fatal(self) -> None:
        self.assertEqual(self.install(), "dropin=installed")
        text = ensure_keyring.dropin_path(str(self.home)).read_text()
        self.assertIn(f"ExecStartPre=-/usr/bin/python3 {self.script.resolve()} --repair-file\n", text)
        self.run.assert_called_once_with(["systemctl", "--user", "daemon-reload"], check=False,
                                         stdout=mock.ANY, stderr=mock.ANY)

    def test_second_run_is_a_noop(self) -> None:
        self.install()
        self.run.reset_mock()
        self.assertEqual(self.install(), "dropin=ok")
        self.run.assert_not_called()

    def test_rewrites_a_stale_path_from_an_old_plugin_id(self) -> None:
        path = ensure_keyring.dropin_path(str(self.home))
        path.parent.mkdir(parents=True)
        path.write_text("[Service]\nExecStartPre=/usr/bin/python3 %h/.config/omarchy/plugins/"
                        "elliot.proton-pass/ensure_keyring.py --repair-file\n")
        self.assertEqual(self.install(), "dropin=installed")
        self.assertNotIn("elliot.proton-pass", path.read_text())
        self.assertFalse(path.with_suffix(".tmp").exists())

    def test_dev_checkout_never_touches_systemd(self) -> None:
        outside = self.home / "Projects/ProtonPassPlugin/ensure_keyring.py"
        outside.parent.mkdir(parents=True)
        outside.write_text("")
        self.assertEqual(self.install(outside), "dropin=skipped")
        self.assertFalse(ensure_keyring.dropin_path(str(self.home)).exists())
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
