#!/usr/bin/env python3
"""Unit tests for autofill.py and field_watch.py."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import autofill
import field_watch


class BrowserDetectionTests(unittest.TestCase):
    def test_hyprland_browser_tags_are_excluded(self):
        self.assertTrue(autofill.is_browser_window({"class": "custom-browser", "tags": ["chromium-based-browser*"]}))
        self.assertTrue(autofill.is_browser_window({"class": "custom-ff", "tags": ["firefox-based-browser"]}))

    def test_known_browser_classes_and_webapps_are_excluded(self):
        for cls in [
            "brave-origin",
            "com.brave.Browser",
            "google-chrome",
            "com.google.Chrome",
            "chromium",
            "org.chromium.Chromium",
            "firefox",
            "org.mozilla.firefox",
            "librewolf",
            "io.gitlab.librewolf-community",
            "zen",
            "app.zen_browser.zen",
            "vivaldi-stable",
            "microsoft-edge",
            "brave-x.com__-Default",
            "chrome-lumo.proton.me__-Default",
        ]:
            self.assertTrue(autofill.is_browser_window({"class": cls, "tags": []}), cls)

    def test_desktop_apps_and_terminals_are_not_browsers(self):
        for cls in ["antigravity", "code", "discord", "slack", "threema", "obsidian", "org.omarchy.agent", "Alacritty", "ghostty"]:
            self.assertFalse(autofill.is_browser_window({"class": cls, "tags": ["omarchy-titlebar*"]}), cls)

    def test_extra_excluded_apps_setting(self):
        extras = autofill.parse_excluded_apps("Signal, keepassxc\n")
        self.assertTrue(autofill.is_browser_window({"class": "signal", "tags": []}, extras))
        self.assertTrue(autofill.is_browser_window({"class": "KeePassXC", "tags": []}, extras))
        self.assertFalse(autofill.is_browser_window({"class": "obsidian", "tags": []}, extras))

    def test_terminal_detection(self):
        self.assertTrue(autofill.is_terminal_window({"class": "anything", "tags": ["terminal*"]}))
        self.assertTrue(autofill.is_terminal_window({"class": "org.omarchy.agent", "tags": []}))
        self.assertTrue(autofill.is_terminal_window({"class": "ghostty", "tags": []}))
        self.assertTrue(autofill.is_terminal_window({"class": "org.gnome.Ptyxis", "tags": []}))
        self.assertTrue(autofill.is_terminal_window({"class": "rio", "tags": []}))
        self.assertFalse(autofill.is_terminal_window({"class": "antigravity", "tags": []}))

    def test_chat_mail_and_editor_classes_recognized(self):
        for cls in [
            "threema", "ch.threema.desktop", "whatsapp-for-linux", "beeper",
            "element", "cinny", "fractal", "dino", "gajim", "zulip", "mattermost",
            "rocketchat", "ferdium", "rambox", "thunderbird", "org.mozilla.Thunderbird",
            "betterbird", "geary", "mailspring", "tutanota", "proton-mail", "protonmail",
            "session", "simplex", "wire", "viber", "guilded", "revolt", "nheko",
            "fluffychat", "neochat", "schildichat", "chatterino", "hexchat", "halloy",
            "caprine", "bluebubbles",
        ]:
            self.assertTrue(autofill.is_chat_window({"class": cls}), cls)

        for cls in ["antigravity", "code", "cursor", "windsurf", "neovide", "jetbrains-idea", "obsidian"]:
            self.assertTrue(autofill.is_editor_window({"class": cls}), cls)


class FcitxAndFieldClassificationTests(unittest.TestCase):
    SAMPLE = (
        "Group [wayland:] has 3 InputContext(s)\n"
        "  IC [aaa] program:antigravity frontend:wayland_v2 cap:80072 focus:0\n"
        "  IC [bbb] program:polkit frontend:wayland_v2 cap:8007a focus:1\n"
        "  IC [ccc] program:org.omarchy.agent frontend:wayland_v2 cap:100000072 focus:0\n"
    )

    def test_parses_focused_password_context(self):
        ic = autofill.parse_fcitx_debug_info(self.SAMPLE)
        self.assertIsNotNone(ic)
        self.assertEqual(ic["program"], "polkit")
        self.assertTrue(ic["isPassword"])
        self.assertFalse(ic["isSensitive"])
        self.assertFalse(ic["isTerminal"])
        self.assertEqual(autofill.classify_field_kind(ic, None, False), ("password", "explicit"))

    def test_separates_sensitive_from_password_and_parses_flags(self):
        # FCITX_CAP_SENSITIVE (1<<36 = 0x1000000000) MUST NOT set isPassword!
        sensitive = autofill.parse_fcitx_debug_info(
            "  IC [1] program:app frontend:wayland_v2 cap:1000000000 focus:1\n"
        )
        self.assertFalse(sensitive["isPassword"])
        self.assertTrue(sensitive["isSensitive"])
        self.assertEqual(autofill.classify_field_kind(sensitive, None, False), ("login-text", "sensitive"))
        self.assertEqual(autofill.classify_field_kind(sensitive, None, False, auth_dialog=True), ("login-text", "dialog"))

        # Explicit Email + Sensitive -> email, never password
        email_sens = autofill.parse_fcitx_debug_info(
            "  IC [2] program:app frontend:wayland_v2 cap:1000000080 focus:1\n"
        )
        self.assertTrue(email_sens["isEmail"])
        self.assertTrue(email_sens["isSensitive"])
        self.assertFalse(email_sens["isPassword"])
        self.assertEqual(autofill.classify_field_kind(email_sens, None, False), ("email", "explicit"))

        term = autofill.parse_fcitx_debug_info(
            "  IC [3] program:ghostty frontend:wayland_v2 cap:100000072 focus:1\n"
        )
        self.assertTrue(term["isTerminal"])
        self.assertEqual(autofill.classify_field_kind(term, None, True), ("terminal", "generic"))

        disabled = autofill.parse_fcitx_debug_info(
            "  IC [4] program:app frontend:wayland_v2 cap:10000000000 focus:1\n"
        )
        self.assertIsNone(disabled)

        multiline = autofill.parse_fcitx_debug_info(
            "  IC [5] program:antigravity frontend:wayland_v2 cap:800000072 focus:1\n"
        )
        self.assertTrue(multiline["isMultiline"])
        self.assertEqual(autofill.classify_field_kind(multiline, None, False), ("multiline", "generic"))

    def test_multiline_always_rejects_login_email_password_and_otp(self):
        # Even if Sensitive + Email + Password bits or auth_dialog are set on a multiline field.
        multi_sens = autofill.parse_fcitx_debug_info(
            "  IC [5] program:threema frontend:wayland_v2 cap:180000008a focus:1\n"
        )
        self.assertTrue(multi_sens["isMultiline"])
        self.assertEqual(
            autofill.classify_field_kind(
                multi_sens,
                {"role": "entry", "label": "Email", "editable": True},
                False,
                auth_dialog=True,
            ),
            ("multiline", "generic"),
        )

    def test_unescape_gvariant_string_handles_quotes_and_backslashes(self):
        raw = r"('IC [1] program:foo\'s\\bar frontend:wayland_v2 cap:8 focus:1\n',)"
        decoded = autofill.unescape_gvariant_string(raw)
        self.assertEqual(decoded, "IC [1] program:foo's\\bar frontend:wayland_v2 cap:8 focus:1\n")
        self.assertEqual(autofill.unescape_gvariant_string('("line1\\nline2",)'), "line1\nline2")

    def test_fcitx_window_matching_handles_generic_and_rejects_mismatched(self):
        ic = {"program": "antigravity"}
        self.assertTrue(autofill.fcitx_matches_window(ic, {"class": "antigravity", "initialClass": "antigravity"}))
        self.assertFalse(autofill.fcitx_matches_window(ic, {"class": "stremio", "initialClass": "stremio"}))
        self.assertTrue(autofill.fcitx_matches_window({"program": ""}, {"class": "stremio"}))
        # Toolkit / protocol program names are accepted
        self.assertTrue(autofill.fcitx_matches_window({"program": "xim"}, {"class": "stremio"}))
        self.assertTrue(autofill.fcitx_matches_window({"program": "qt6"}, {"class": "stremio"}))
        # Generic Electron/Chromium program names match Electron chat/editor/launcher windows, not native terminals
        self.assertTrue(autofill.fcitx_matches_window({"program": "electron"}, {"class": "discord"}))
        self.assertTrue(autofill.fcitx_matches_window({"program": "chromium"}, {"class": "Lunarclient", "floating": True}))
        self.assertFalse(autofill.fcitx_matches_window({"program": "electron"}, {"class": "ghostty"}))
        # Generic reverse-DNS prefixes ("org", "com") must NOT cross-match unrelated apps
        self.assertFalse(autofill.fcitx_matches_window({"program": "org.kde.kate"}, {"class": "org.gnome.Nautilus"}))

    def test_atspi_label_overrides_otp_password_email_and_rejects_non_editable_or_non_auth(self):
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "2FA verification code", "editable": True}, False),
            ("otp", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Code d'authentification à 6 chiffres", "editable": True}, False),
            ("otp", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Code à usage unique", "editable": True}, False),
            ("otp", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Enter 6-digit code", "editable": True}, False),
            ("otp", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "password text", "label": "", "editable": True}, False),
            ("password", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Mot de passe", "editable": True}, False),
            ("password", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Déverrouiller le trousseau", "editable": True}, False),
            ("password", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Email or phone number", "editable": True}, False),
            ("email", "explicit"),
        )
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "entry", "label": "Adresse électronique", "editable": True}, False),
            ("email", "explicit"),
        )
        # Non-editable button labelled "Forgot password?" must NOT classify as password!
        self.assertEqual(
            autofill.classify_field_kind(None, {"role": "push button", "label": "Forgot password?", "editable": False}, False),
            ("none", "none"),
        )
        # Non-auth composer/search/filter labels (EN & FR) must classify as non-auth even with Sensitive cap!
        sens_ic = {"isPassword": False, "isSensitive": True, "isEmail": False, "isDigit": False, "isMultiline": False, "isTerminal": False}
        for label in [
            "Write a message...",
            "Send a message",
            "Écrire un message",
            "Envoyer un message",
            "Search",
            "Rechercher",
            "Rechercher un mot de passe",
            "Filter",
            "Filtrer",
            "Reply",
            "Répondre",
            "Subject",
            "Objet",
            "Ask anything",
            "Prompt",
            "Comment",
        ]:
            self.assertEqual(
                autofill.classify_field_kind(sens_ic, {"role": "entry", "label": label, "editable": True}, False, auth_dialog=False),
                ("non-auth", "none"),
                label,
            )


class SsoAndRealWorldRegressionTests(unittest.TestCase):
    def test_lunar_client_microsoft_oauth_popup_detects_microsoft_and_never_password(self):
        # Real-world bug #1: Lunar Client opens embedded Microsoft OAuth webview with FCITX_CAP_SENSITIVE.
        win = {
            "address": "0x111",
            "pid": 4242,
            "class": "Lunarclient",
            "initialClass": "Lunarclient",
            "title": "Sign in — Use your Microsoft account",
            "floating": True,
            "tags": [],
            "at": [100, 100],
            "size": [480, 620],
        }
        sens_ic = autofill.parse_fcitx_debug_info(
            "  IC [1] program:chromium frontend:wayland_v2 cap:1000000072 focus:1\n"
        )
        atspi = {
            "role": "entry",
            "label": "Email or phone number",
            "context": "Sign in to your Microsoft account",
            "editable": True,
            "rect": None,
        }

        with (
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "query_fcitx_focused", return_value=sens_ic),
            mock.patch.object(autofill, "query_atspi_focused", return_value=atspi),
            mock.patch.object(autofill, "query_cursor_pos", return_value=None),
        ):
            inspected = autofill.inspect_target(include_atspi=True, include_cursor=False)
            self.assertEqual(inspected["ssoProvider"], "Microsoft")
            self.assertTrue(inspected["authDialog"])
            self.assertEqual(inspected["field"]["kind"], "email")
            self.assertEqual(inspected["field"]["confidence"], "explicit")

        # Even WITHOUT AT-SPI2 (fcitx Sensitive-only + generic title "Sign in" on floating Lunarclient popup):
        win_generic = dict(win, title="Sign in")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump({"items": [{"title": "Microsoft Personal", "itemType": "login", "urls": ["https://login.live.com"]}]}, tf)
            cache_path = tf.name
        try:
            vi = field_watch.VaultIndex(cache_path)
            with (
                mock.patch.object(autofill, "query_active_window", return_value=win_generic),
                mock.patch.object(autofill, "query_fcitx_focused", return_value=sens_ic),
                mock.patch.object(autofill, "query_atspi_focused", return_value=None),
            ):
                snap = field_watch.snapshot_payload("smart", "", vault_index=vi)
            self.assertTrue(snap["show"])
            self.assertEqual(snap["ssoProvider"], "Microsoft")
            self.assertTrue(snap["hasVaultMatch"])
            self.assertEqual(snap["field"]["kind"], "login-text")
            self.assertNotEqual(snap["field"]["kind"], "password")
        finally:
            os.unlink(cache_path)

    def test_sso_provider_detection_across_providers_and_generic_microsoft_titles(self):
        self.assertEqual(
            autofill.detect_sso_provider({"class": "some-app", "title": "Sign in to your account"}),
            "Microsoft",
        )
        self.assertEqual(
            autofill.detect_sso_provider({"class": "some-app", "title": "Se connecter à votre compte"}),
            "Microsoft",
        )
        self.assertEqual(
            autofill.detect_sso_provider({"class": "slack", "title": "Sign in with Google"}),
            "Google",
        )
        self.assertEqual(
            autofill.detect_sso_provider({"class": "some-app", "title": "Sign in to GitHub"}),
            "GitHub",
        )
        self.assertEqual(
            autofill.detect_sso_provider({"class": "prismlauncher", "title": "", "floating": True}),
            "Microsoft",
        )
        # Main non-floating Lunar Client window without auth cues must NOT claim Microsoft SSO.
        self.assertEqual(
            autofill.detect_sso_provider({"class": "Lunarclient", "title": "Lunar Client", "floating": False}),
            "",
        )
        # Non-auth editor/browser/chat windows never claim SSO.
        self.assertEqual(
            autofill.detect_sso_provider({"class": "code", "title": "Sign in to GitHub - notes.md"}),
            "",
        )
        self.assertEqual(
            autofill.detect_sso_provider({"class": "brave-origin", "title": "Sign in to your Microsoft account"}),
            "",
        )

    def test_threema_write_a_message_never_triggers_autofill_and_skips_atspi(self):
        # Real-world bug #2: Threema Beta "Write a message..." falsely showed Threema [Fill login] [Email].
        win = {
            "address": "0x222",
            "pid": 5151,
            "class": "threema",
            "initialClass": "threema",
            "title": "Threema Beta",
            "floating": False,
            "tags": ["omarchy-titlebar*"],
            "at": [0, 0],
            "size": [1516, 914],
        }
        # Even if Threema has a saved login in VaultIndex and sets FCITX_CAP_SENSITIVE:
        ic = autofill.parse_fcitx_debug_info(
            "  IC [1] program:threema frontend:wayland_v2 cap:1000000072 focus:1\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump({"items": [{"title": "Threema", "itemType": "login", "urls": ["https://web.threema.ch"]}]}, tf)
            cache_path = tf.name
        try:
            vi = field_watch.VaultIndex(cache_path)
            with (
                mock.patch.object(autofill, "query_active_window", return_value=win),
                mock.patch.object(autofill, "query_fcitx_focused", return_value=ic),
                mock.patch.object(autofill, "query_atspi_focused") as atspi_mock,
            ):
                snap = field_watch.snapshot_payload("smart", "", vault_index=vi)
            self.assertFalse(snap["show"])
            self.assertTrue(snap["isChat"])
            self.assertFalse(snap["authDialog"])
            self.assertEqual(snap["ssoProvider"], "")
            atspi_mock.assert_not_called()

            # Even if inspect_target runs AT-SPI2 directly with "Write a message...", it classifies as non-auth.
            with (
                mock.patch.object(autofill, "query_active_window", return_value=win),
                mock.patch.object(autofill, "query_fcitx_focused", return_value=ic),
                mock.patch.object(
                    autofill,
                    "query_atspi_focused",
                    return_value={"role": "entry", "label": "Write a message...", "editable": True, "rect": None},
                ),
            ):
                inspected = autofill.inspect_target(include_atspi=True, include_cursor=False)
            self.assertEqual(inspected["field"]["kind"], "non-auth")
            self.assertFalse(field_watch.should_prompt(inspected, "smart"))
            self.assertFalse(field_watch.should_prompt(inspected, "all"))
        finally:
            os.unlink(cache_path)


class FieldWatchPromptRulesTests(unittest.TestCase):
    def test_smart_mode_only_prompts_on_real_credential_fields(self):
        generic_text = {"eligible": True, "isEditor": False, "isTerminal": False, "field": {"active": True, "kind": "text", "confidence": "generic", "multiline": False}}
        editor_email = {"eligible": True, "isEditor": True, "isTerminal": False, "field": {"active": True, "kind": "email", "confidence": "explicit", "multiline": False}}
        editor_pw = {"eligible": True, "isEditor": True, "isTerminal": False, "field": {"active": True, "kind": "password", "confidence": "explicit", "multiline": False}}
        app_email = {"eligible": True, "isEditor": False, "isTerminal": False, "field": {"active": True, "kind": "email", "confidence": "explicit", "multiline": False}}
        auth_dialog = {"eligible": True, "isEditor": False, "isTerminal": False, "field": {"active": True, "kind": "password", "confidence": "dialog", "multiline": False}}
        multiline = {"eligible": True, "isEditor": False, "isTerminal": False, "field": {"active": True, "kind": "multiline", "confidence": "generic", "multiline": True}}
        term_state = {"eligible": True, "isEditor": False, "isTerminal": True, "field": {"active": True, "kind": "terminal", "confidence": "generic", "multiline": False}}
        browser_state = {"eligible": False, "isBrowser": True, "isEditor": False, "isTerminal": False, "field": {"active": True, "kind": "password", "confidence": "explicit", "multiline": False}}

        self.assertFalse(field_watch.should_prompt(generic_text, "smart"))
        self.assertFalse(field_watch.should_prompt(multiline, "smart"))
        self.assertFalse(field_watch.should_prompt(term_state, "smart"))
        self.assertFalse(field_watch.should_prompt(browser_state, "smart"))
        self.assertTrue(field_watch.should_prompt(editor_pw, "smart"))
        self.assertTrue(field_watch.should_prompt(editor_email, "smart"))
        self.assertTrue(field_watch.should_prompt(app_email, "smart"))
        self.assertTrue(field_watch.should_prompt(auth_dialog, "smart"))
        self.assertTrue(field_watch.should_prompt(editor_pw, "password"))
        self.assertFalse(field_watch.should_prompt(app_email, "password"))
        self.assertFalse(field_watch.should_prompt(auth_dialog, "password"))
        self.assertTrue(field_watch.should_prompt(generic_text, "all"))
        self.assertFalse(field_watch.should_prompt(multiline, "all"))
        self.assertFalse(field_watch.should_prompt(editor_pw, "off"))

    def test_logged_out_discord_and_vault_matched_desktop_apps(self):
        self.assertTrue(autofill.is_logged_out_chat_window({"class": "discord", "title": " - Discord"}))
        self.assertTrue(autofill.is_logged_out_chat_window({"class": "discord", "title": "Discord"}))
        self.assertTrue(autofill.is_logged_out_chat_window({"class": "vesktop", "title": " - Discord"}))
        self.assertTrue(autofill.is_logged_out_chat_window({"class": "teams-for-linux", "title": "Sign in | Microsoft Teams"}))
        # Logged-in Discord channel (even if named #login!) or DM or Teams view stays silent!
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "discord", "title": "#general - Omarchy - Discord"}))
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "discord", "title": "#login - Omarchy - Discord"}))
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "discord", "title": "@Alice - Discord"}))
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "teams-for-linux", "title": "Équipes et canaux | Microsoft Teams"}))
        # Non-Discord chat apps with bare static titles when logged in must NOT be treated as logged out!
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "threema", "title": "Threema"}))
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "threema", "title": "Threema Beta"}))
        self.assertFalse(autofill.is_logged_out_chat_window({"class": "signal", "title": "Signal"}))

        discord_email_ic = autofill.parse_fcitx_debug_info("  IC [1] program:discord frontend:wayland_v2 cap:72 focus:1\n")
        kind, conf = autofill.classify_field_kind(discord_email_ic, None, False, auth_dialog=True)
        self.assertEqual((kind, conf), ("login-text", "dialog"))
        self.assertTrue(field_watch.should_prompt({
            "eligible": True, "isEditor": False, "isChat": True, "isTerminal": False, "hasVaultMatch": True,
            "field": {"active": True, "kind": kind, "confidence": conf, "multiline": False},
        }, "smart"))

        # Logged-in Discord chat box (auth_dialog=False) stays silent even with vault match.
        self.assertFalse(field_watch.should_prompt({
            "eligible": True, "isEditor": False, "isChat": True, "isTerminal": False, "hasVaultMatch": True,
            "field": {"active": True, "kind": "text", "confidence": "generic", "multiline": False},
        }, "smart"))

        # Non-chat, non-editor desktop app with saved login AND auth signal (e.g. floating login dialog) prompts.
        self.assertTrue(field_watch.should_prompt({
            "eligible": True, "isEditor": False, "isChat": False, "isTerminal": False, "hasVaultMatch": True,
            "floating": True,
            "field": {"active": True, "kind": "login-text", "confidence": "vault-match", "multiline": False},
        }, "smart"))

        # Logged-in tiled desktop app (e.g. Spotify/Steam search bar) with vault match but NO auth signal stays silent!
        self.assertFalse(field_watch.should_prompt({
            "eligible": True, "isEditor": False, "isChat": False, "isTerminal": False, "hasVaultMatch": True,
            "floating": False, "authDialog": False, "ssoProvider": "",
            "field": {"active": True, "kind": "text", "confidence": "generic", "multiline": False, "isSensitive": False},
        }, "smart"))

        # Code editor (Antigravity) stays silent even if something matched.
        self.assertFalse(field_watch.should_prompt({
            "eligible": True, "isEditor": True, "isChat": False, "isTerminal": False, "hasVaultMatch": True,
            "field": {"active": True, "kind": "text", "confidence": "generic", "multiline": False},
        }, "smart"))


class WatcherHardeningTests(unittest.TestCase):
    def test_snapshot_preserves_fcitx_isdigit_across_atspi_enrichment_and_skips_cursor(self):
        win = {
            "address": "0x333",
            "pid": 777,
            "class": "discord",
            "title": " - Discord",
            "floating": False,
            "tags": [],
        }
        digit_ic = autofill.parse_fcitx_debug_info(
            "  IC [1] program:discord frontend:wayland_v2 cap:100 focus:1\n"
        )
        self.assertTrue(digit_ic["isDigit"])
        with (
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "query_fcitx_focused", return_value=digit_ic),
            mock.patch.object(autofill, "query_atspi_focused", return_value={"role": "entry", "label": "", "editable": True, "rect": None}),
            mock.patch.object(autofill, "query_cursor_pos") as cursor_mock,
        ):
            snap = field_watch.snapshot_payload("smart", "")
        cursor_mock.assert_not_called()
        self.assertTrue(snap["show"])
        self.assertEqual(snap["field"]["kind"], "otp")
        self.assertEqual(snap["field"]["confidence"], "dialog")

    def test_snapshot_skips_atspi_on_editors_and_uses_atspi_cache(self):
        editor_win = {"address": "0x444", "pid": 888, "class": "antigravity", "title": "autofill.py", "tags": []}
        ic = autofill.parse_fcitx_debug_info("  IC [1] program:antigravity frontend:wayland_v2 cap:72 focus:1\n")
        with (
            mock.patch.object(autofill, "query_active_window", return_value=editor_win),
            mock.patch.object(autofill, "query_fcitx_focused", return_value=ic),
            mock.patch.object(autofill, "query_atspi_focused") as atspi_mock,
        ):
            snap = field_watch.snapshot_payload("smart", "")
        self.assertFalse(snap["show"])
        atspi_mock.assert_not_called()

        # AtspiCache avoids repeated queries for identical (address, title, icId, icCap) within TTL
        cache = field_watch.AtspiCache(hit_ttl=2.0, miss_ttl=2.5)
        with mock.patch.object(autofill, "query_atspi_focused", return_value={"role": "entry", "label": "Email", "editable": True}) as q_mock:
            r1 = cache.get_or_query(("0x1", "Login", "ic1", 0x72), 100, "stremio", now=10.0)
            r2 = cache.get_or_query(("0x1", "Login", "ic1", 0x72), 100, "stremio", now=11.0)
            r3 = cache.get_or_query(("0x1", "Login", "ic1", 0x7a), 100, "stremio", now=11.1)  # cap changed!
        self.assertEqual(r1, r2)
        self.assertEqual(r3["label"], "Email")
        self.assertEqual(q_mock.call_count, 2)

    def test_vault_index_filters_generic_tokens_and_clears_on_delete(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump({
                "items": [
                    {"title": "Work Server", "itemType": "login", "urls": ["http://192.168.1.1:8080/login"]},
                    {"title": "Stremio Account", "itemType": "login", "urls": ["https://user:pass@app.stremio.co.uk/auth"]},
                    {"title": "Personal Outlook", "itemType": "login", "urls": ["https://login.live.com"]},
                ]
            }, tf)
            path = tf.name
        try:
            vi = field_watch.VaultIndex(path)
            self.assertFalse(vi.has_match("server"))
            self.assertFalse(vi.has_match("work"))
            self.assertTrue(vi.has_match("stremio"))
            self.assertTrue(vi.has_match("Lunarclient", sso_provider="Microsoft"))
            os.unlink(path)
            self.assertFalse(vi.has_match("stremio"))
        finally:
            if os.path.exists(path):
                os.unlink(path)

    def test_hypr_event_stream_reconnect_backoff_and_address_filtering(self):
        fake_sock = mock.Mock()
        chunks = iter([
            b"windowtitlev2>>999,Background Tab\n",
            BlockingIOError(),
            b"windowtitle",  # split line across packets!
            b"v2>>abc,Sign in\n",
            BlockingIOError(),
            b"",  # EOF -> drop and schedule reconnect
        ])

        def fake_recv(_n):
            nxt = next(chunks)
            if isinstance(nxt, BaseException):
                raise nxt
            return nxt

        fake_sock.recv.side_effect = fake_recv

        created = [None, fake_sock, mock.Mock()]
        stream = field_watch.HyprEventStream(connector=lambda: created.pop(0), initial_backoff=1.0, max_backoff=8.0)

        # Initial connect fails -> schedules reconnect at t+1.0
        self.assertFalse(stream.connect_initial(now=10.0))
        self.assertIsNone(stream.sock)
        self.assertEqual(stream.next_reconnect_deadline(), 11.0)
        self.assertFalse(stream.maybe_reconnect(now=10.5))

        # Reconnects at t=11.0 -> backoff resets
        self.assertTrue(stream.maybe_reconnect(now=11.0))
        self.assertIs(stream.sock, fake_sock)

        # Background windowtitlev2 (0x999 != 0xabc) is ignored
        self.assertFalse(stream.drain("0xabc", now=11.1))
        # Split line for active window 0xabc triggers check
        self.assertTrue(stream.drain("0xabc", now=11.2))
        # EOF closes socket, triggers check, schedules reconnect
        self.assertTrue(stream.drain("0xabc", now=12.0))
        self.assertIsNone(stream.sock)
        self.assertEqual(stream.next_reconnect_deadline(), 13.0)
        # Reconnects cleanly after backoff
        self.assertTrue(stream.maybe_reconnect(now=13.0))
        self.assertIsNotNone(stream.sock)

    def test_emit_controller_debounces_same_window_flap_and_hides_immediately_on_switch(self):
        ctrl = field_watch.EmitController(hide_grace_sec=0.35)
        shown_a = {"show": True, "address": "0xA", "appClass": "discord", "title": " - Discord", "ssoProvider": "", "field": {"kind": "login-text", "confidence": "dialog", "label": ""}}
        hidden_a = {"show": False, "address": "0xA", "appClass": "discord", "title": " - Discord", "ssoProvider": "", "field": {"kind": "none", "confidence": "none", "label": ""}}
        shown_a_pw = {"show": True, "address": "0xA", "appClass": "discord", "title": " - Discord", "ssoProvider": "", "field": {"kind": "password", "confidence": "explicit", "label": ""}}
        hidden_b = {"show": False, "address": "0xB", "appClass": "brave-origin", "title": "Tab 1", "ssoProvider": "", "field": {"kind": "none", "confidence": "none", "label": ""}}
        hidden_b_tab2 = dict(hidden_b, title="Tab 2")

        # False -> True emits immediately
        self.assertIsNotNone(ctrl.process(shown_a, now=1.0))
        # Same-window True -> False is held for grace period
        self.assertIsNone(ctrl.process(hidden_a, now=1.1))
        self.assertIsNotNone(ctrl.next_deadline())
        # Focus returns to password field before grace expires -> cancels hide, zero flicker!
        self.assertIsNotNone(ctrl.process(shown_a_pw, now=1.25))
        self.assertIsNone(ctrl.next_deadline())
        # Switching to a browser (different address) hides IMMEDIATELY!
        self.assertIsNotNone(ctrl.process(hidden_b, now=1.3))
        # Changing browser tabs while hidden emits ZERO redundant lines!
        self.assertIsNone(ctrl.process(hidden_b_tab2, now=1.4))

        # Same-window hide that persists past grace period eventually emits
        self.assertIsNotNone(ctrl.process(shown_a, now=2.0))
        self.assertIsNone(ctrl.process(hidden_a, now=2.1))
        self.assertIsNone(ctrl.process(hidden_a, now=2.3))
        self.assertIsNotNone(ctrl.process(hidden_a, now=2.5))

    def test_poll_interval_backs_off_when_hypr_connected_and_idle(self):
        self.assertGreaterEqual(field_watch.poll_interval_for({"eligible": False, "show": False}, 0.45, True), 2.5)
        self.assertGreaterEqual(field_watch.poll_interval_for({"eligible": True, "show": False, "isEditor": True}, 0.45, True), 1.0)
        self.assertGreaterEqual(field_watch.poll_interval_for({"eligible": True, "show": False, "isChat": True, "authDialog": False}, 0.45, True), 1.0)
        self.assertEqual(field_watch.poll_interval_for({"eligible": True, "show": True, "isChat": True, "authDialog": True}, 0.45, True), 0.45)
        self.assertEqual(field_watch.poll_interval_for({"eligible": False, "show": False}, 0.45, False), 0.45)


class PerformFillSafetyTests(unittest.TestCase):
    def test_refuses_fill_when_focus_moved_away(self):
        with (
            mock.patch.object(autofill, "wait_for_target_focus", return_value=None),
            mock.patch.object(autofill, "paste_chunk") as paste_mock,
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "mode": "text",
                "value": "secret-pw",
                "waitMs": 40,
            })
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "focus-changed")
        paste_mock.assert_not_called()

    def test_refuses_fill_when_target_is_browser_or_user_excluded(self):
        with (
            mock.patch.object(autofill, "wait_for_target_focus", return_value={"address": "0xabc", "class": "brave-origin", "tags": ["chromium-based-browser*"]}),
            mock.patch.object(autofill, "paste_chunk") as paste_mock,
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "mode": "text",
                "value": "secret-pw",
                "waitMs": 40,
            })
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "browser")
        paste_mock.assert_not_called()

        # User-configured excludedApps in payload must also block fill!
        with (
            mock.patch.object(autofill, "wait_for_target_focus", return_value={"address": "0xabc", "class": "KeePassXC", "tags": []}),
            mock.patch.object(autofill, "paste_chunk") as paste_mock,
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "mode": "text",
                "value": "secret-pw",
                "excludedApps": "signal, keepassxc",
                "waitMs": 40,
            })
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "browser")
        paste_mock.assert_not_called()

    def test_login_fill_aborts_if_tab_key_fails_so_password_never_enters_username_box(self):
        win = {"address": "0xabc", "class": "discord", "tags": []}
        pasted = []
        with (
            mock.patch.object(autofill, "fetch_field_secret", return_value=("s3cr3t!", "ready")),
            mock.patch.object(autofill, "wait_for_target_focus", return_value=win),
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "save_clipboard", return_value=("text/plain", b"old")),
            mock.patch.object(autofill, "restore_clipboard") as restore_mock,
            mock.patch.object(autofill, "paste_chunk", side_effect=lambda v, t, **_k: (pasted.append(v) or (True, "h-" + v))),
            mock.patch.object(autofill, "send_key_state", return_value=False),
            mock.patch.object(autofill.time, "sleep"),
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "mode": "login",
                "shareId": "s1",
                "itemId": "i1",
                "username": "elliot@example.com",
                "waitMs": 40,
            })
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "key-failed")
        self.assertEqual(pasted, ["elliot@example.com"])
        restore_mock.assert_called_once_with(("text/plain", b"old"), "h-elliot@example.com")

    def test_login_fill_pastes_user_tab_password_and_restores_clipboard(self):
        win = {"address": "0xabc", "class": "antigravity", "tags": []}
        events = []
        targets = []

        def fake_paste(val, is_term, target_address=""):
            events.append(("paste", val, is_term))
            targets.append(target_address)
            return True, "hash-" + val

        def fake_key(mods, key, hold_sec=0.045, window_address=""):
            events.append(("key", mods, key))
            targets.append(window_address)
            return True

        with (
            mock.patch.object(autofill, "fetch_field_secret", return_value=("s3cr3t!", "ready")),
            mock.patch.object(autofill, "wait_for_target_focus", return_value=win),
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "save_clipboard", return_value=("text/plain", b"old")),
            mock.patch.object(autofill, "restore_clipboard") as restore_mock,
            mock.patch.object(autofill, "paste_chunk", side_effect=fake_paste),
            mock.patch.object(autofill, "send_key_state", side_effect=fake_key),
            mock.patch.object(autofill.time, "sleep"),
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "isTerminal": False,
                "mode": "login",
                "shareId": "s1",
                "itemId": "i1",
                "username": "elliot@example.com",
                "waitMs": 40,
            })

        self.assertTrue(res["ok"])
        self.assertEqual(events, [
            ("paste", "elliot@example.com", False),
            ("key", "", "Tab"),
            ("paste", "s3cr3t!", False),
        ])
        restore_mock.assert_called_once_with(("text/plain", b"old"), "hash-s3cr3t!")
        self.assertEqual(set(targets), {"0xabc"}, "every paste and key names the confirmed window")

    def test_terminal_login_skips_username_tab_even_if_flag_omitted_in_request(self):
        win = {"address": "0xabc", "class": "ghostty", "tags": ["terminal*"]}
        events = []

        with (
            mock.patch.object(autofill, "fetch_field_secret", return_value=("term-pw", "ready")),
            mock.patch.object(autofill, "wait_for_target_focus", return_value=win),
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "save_clipboard", return_value=None),
            mock.patch.object(autofill, "restore_clipboard") as restore_mock,
            mock.patch.object(autofill, "paste_chunk", side_effect=lambda v, t, **_k: (events.append((v, t)) or (True, "h"))),
            mock.patch.object(autofill.time, "sleep"),
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "isTerminal": False,  # omitted / false in request, detected from win!
                "mode": "login",
                "shareId": "s1",
                "itemId": "i1",
                "username": "elliot",
                "waitMs": 40,
            })

        self.assertTrue(res["ok"])
        self.assertEqual(events, [("term-pw", True)])
        restore_mock.assert_called_once()

    def test_prefer_email_chooses_email_over_username_for_email_fields(self):
        win = {"address": "0xabc", "class": "discord", "tags": []}
        events = []

        with (
            mock.patch.object(autofill, "fetch_field_secret", return_value=("pw!", "ready")),
            mock.patch.object(autofill, "wait_for_target_focus", return_value=win),
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "save_clipboard", return_value=None),
            mock.patch.object(autofill, "restore_clipboard"),
            mock.patch.object(autofill, "paste_chunk", side_effect=lambda v, t, **_k: (events.append(("paste", v)) or (True, "h"))),
            mock.patch.object(autofill, "send_key_state", side_effect=lambda m, k, hold_sec=0.045, **_k: (events.append(("key", k)) or True)),
            mock.patch.object(autofill.time, "sleep"),
        ):
            res = autofill.perform_fill({
                "targetAddress": "0xabc",
                "isTerminal": False,
                "mode": "login",
                "shareId": "s1",
                "itemId": "i1",
                "username": "cempack",
                "email": "contact@elliotmoreau.fr",
                "preferEmail": True,
                "waitMs": 40,
            })

        self.assertTrue(res["ok"])
        self.assertEqual(events, [("paste", "contact@elliotmoreau.fr"), ("key", "Tab"), ("paste", "pw!")])

    def test_wl_copy_uses_devnull_and_clipboard_restore_handles_multiline_and_non_ascii(self):
        with mock.patch.object(autofill.subprocess, "run", return_value=mock.Mock(returncode=0)) as run_mock:
            self.assertTrue(autofill.set_sensitive_clipboard("pàsswörd€\nline2\n"))
            kwargs = run_mock.call_args.kwargs
            self.assertEqual(kwargs.get("stdout"), autofill.subprocess.DEVNULL)
            self.assertEqual(kwargs.get("stderr"), autofill.subprocess.DEVNULL)
            self.assertNotIn("capture_output", kwargs)

            run_mock.reset_mock()
            with mock.patch.object(autofill, "clipboard_sha256", return_value="h1"):
                autofill.restore_clipboard(("text/plain", b"old"), "h1")
            kwargs = run_mock.call_args.kwargs
            self.assertEqual(kwargs.get("stdout"), autofill.subprocess.DEVNULL)
            self.assertEqual(kwargs.get("stderr"), autofill.subprocess.DEVNULL)
            self.assertNotIn("capture_output", kwargs)

        # Trailing newline / CRLF differences must still match hash so secret is always cleared/restored!
        h_with_nl = autofill.hash_clipboard_bytes("pàsswörd€\nline2\n".encode())
        h_without_nl = autofill.hash_clipboard_bytes("pàsswörd€\r\nline2".encode())
        self.assertEqual(h_with_nl, h_without_nl)

        # If user copied an image mid-fill (clipboard_sha256=="" and no sensitive hint), do not overwrite!
        with (
            mock.patch.object(autofill, "clipboard_sha256", return_value=""),
            mock.patch.object(autofill, "_list_clipboard_types", return_value=["image/png"]),
            mock.patch.object(autofill.subprocess, "run") as run_mock,
        ):
            autofill.restore_clipboard(("text/plain", b"old"), "expected-hash")
        run_mock.assert_not_called()

    def test_send_key_state_releases_key_on_error_and_detects_hyprland_error_text(self):
        # Hyprland Lua error message in stdout fails even if returncode were 0
        err_proc = mock.Mock(returncode=0, stdout=b"error: invalid dispatcher", stderr=b"")
        with mock.patch.object(autofill.subprocess, "run", return_value=err_proc):
            self.assertFalse(autofill.send_key_state("CTRL", "V"))

        # If sleep or second call raises after key down, finally still sends key up!
        ok_proc = mock.Mock(returncode=0, stdout=b"ok", stderr=b"")
        calls = []

        def fake_run(cmd, **_kw):
            calls.append(cmd)
            if len(calls) == 2:
                raise RuntimeError("transient error")
            return ok_proc

        with (
            mock.patch.object(autofill.subprocess, "run", side_effect=fake_run),
            mock.patch.object(autofill.time, "sleep"),
        ):
            self.assertFalse(autofill.send_key_state("CTRL", "V"))
        self.assertEqual(len(calls), 3)
        self.assertIn('state = "down"', calls[0][2])
        self.assertIn('state = "up"', calls[2][2])

    def test_fetch_totp_and_field_uri_validation(self):
        with mock.patch.object(
            autofill.fetch,
            "run_cli",
            return_value=mock.Mock(returncode=0, stdout='{"totps":[{"totp":"123 456"}]}', stderr=""),
        ):
            code, status = autofill.fetch_totp_code("pass-cli", "share1", "item1")
        self.assertEqual((code, status), ("123456", "ready"))

        # Path traversal / newline in URI parts rejected without calling CLI
        with mock.patch.object(autofill.fetch, "run_cli") as cli_mock:
            val, status = autofill.fetch_field_secret("pass-cli", "bad/share", "item1", "password")
        self.assertEqual((val, status), ("", "error"))
        cli_mock.assert_not_called()


def _item_doc(**login) -> str:
    return json.dumps({"item": {"id": "item1", "share_id": "share1", "content": {
        "title": "GitHub", "note": "the note",
        "content": {"Login": dict({"username": "octo", "email": "octo@example.com", "password": "s3cr3t!"}, **login)},
        "extra_fields": [{"name": "API token", "content": {"Hidden": "tok"}}],
    }}})


class WindowBoundDeliveryTests(unittest.TestCase):
    """Keys carrying a secret are addressed to the confirmed window, never to "whatever has focus"."""

    def _dispatches(self, **kwargs):
        calls = []

        def fake_run(cmd, **_k):
            calls.append(cmd[2])
            return mock.Mock(returncode=0, stdout=b"ok", stderr=b"")

        with mock.patch.object(autofill.subprocess, "run", side_effect=fake_run), mock.patch.object(autofill.time, "sleep"):
            ok = autofill.send_key_state("CTRL", "V", **kwargs)
        return ok, calls

    def test_key_events_name_the_target_window(self):
        ok, calls = self._dispatches(window_address="0x55c18bda8bf0")
        self.assertTrue(ok)
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertIn('window = "address:0x55c18bda8bf0"', call)

        ok, calls = self._dispatches()
        self.assertTrue(ok)
        self.assertNotIn("window =", calls[0], "no address, no window clause")

    def test_a_malformed_address_never_reaches_hyprland(self):
        for bad in ('0x1" }) os.execute("x") --', "address:0x1", "class:firefox", "0xZZ", "1234"):
            ok, calls = self._dispatches(window_address=bad)
            self.assertFalse(ok, bad)
            self.assertEqual(calls, [], bad)

    def test_a_vanished_window_is_a_failed_key(self):
        gone = mock.Mock(returncode=0, stdout=b"warning: =[C]:-1: send_key_state: window not found", stderr=b"")
        with mock.patch.object(autofill.subprocess, "run", return_value=gone), mock.patch.object(autofill.time, "sleep"):
            self.assertFalse(autofill.send_key_state("CTRL", "V", window_address="0xabc"))

    def test_paste_is_addressed_to_the_target_and_skipped_when_focus_left_it(self):
        keys = []
        with (
            mock.patch.object(autofill, "set_sensitive_clipboard", return_value=True),
            mock.patch.object(autofill.time, "sleep"),
            mock.patch.object(autofill, "query_active_window", return_value={"address": "0xabc"}),
            mock.patch.object(autofill, "send_key_state", side_effect=lambda *a, **k: keys.append((a, k)) or True),
        ):
            ok, digest = autofill.paste_chunk("s3cr3t", False, target_address="0xabc")
        self.assertTrue(ok)
        self.assertEqual(keys, [(("CTRL", "V"), {"window_address": "0xabc"})])

        keys.clear()
        with (
            mock.patch.object(autofill, "set_sensitive_clipboard", return_value=True),
            mock.patch.object(autofill.time, "sleep"),
            mock.patch.object(autofill, "query_active_window", return_value={"address": "0xother"}),
            mock.patch.object(autofill, "send_key_state", side_effect=lambda *a, **k: keys.append((a, k)) or True),
        ):
            ok, digest = autofill.paste_chunk("s3cr3t", False, target_address="0xabc")
        self.assertFalse(ok)
        self.assertEqual(keys, [], "no paste key is sent once another window has focus")
        self.assertTrue(digest, "the digest is returned so the caller takes the secret off the clipboard")

    def test_focus_lost_after_the_clipboard_is_set_aborts_and_restores_the_clipboard(self):
        win = {"address": "0xabc", "class": "discord", "tags": []}
        other = {"address": "0xother", "class": "signal", "tags": []}
        # In focus for the pre-step checks, gone once the secret is on the clipboard.
        focus = iter([win, win, other, other, other])
        restored = []
        keys = []
        with (
            mock.patch.object(autofill, "fetch_field_secret", return_value=("s3cr3t!", "ready")),
            mock.patch.object(autofill.time, "sleep"),
            mock.patch.object(autofill, "query_active_window", side_effect=lambda: next(focus)),
            mock.patch.object(autofill, "save_clipboard", return_value=("text/plain", b"old")),
            mock.patch.object(autofill, "set_sensitive_clipboard", return_value=True),
            mock.patch.object(autofill, "send_key_state", side_effect=lambda *a, **k: keys.append(a) or True),
            mock.patch.object(autofill, "restore_clipboard", side_effect=lambda saved, h: restored.append((saved, bool(h)))),
        ):
            result = autofill.perform_fill({"targetAddress": "0xabc", "mode": "password", "shareId": "s", "itemId": "i", "waitMs": 40})
        self.assertEqual(result["status"], "focus-changed")
        self.assertEqual(keys, [], "nothing was pasted")
        self.assertEqual(restored, [(("text/plain", b"old"), True)], "the previous clipboard replaces the secret")
        self.assertNotIn("s3cr3t!", json.dumps(result))


class FastFetchTests(unittest.TestCase):
    def setUp(self):
        autofill._item_docs.clear()
        self.addCleanup(autofill._item_docs.clear)

    def _cli(self, responses):
        calls = []

        def run_cli(cli, args, timeout=None):
            calls.append(list(args))
            return responses(args)

        return calls, mock.patch.object(autofill.fetch, "run_cli", side_effect=run_cli)

    def test_fields_come_from_one_json_read_with_ids_joined_to_their_flags(self):
        calls, patch = self._cli(lambda args: mock.Mock(returncode=0, stdout=_item_doc(), stderr=""))
        with patch:
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "-share", "-item", "password"), ("s3cr3t!", "ready"))
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "-share", "-item", "username"), ("octo", "ready"))
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "-share", "-item", "note"), ("the note", "ready"))
        self.assertEqual(calls, [["item", "view", "--share-id=-share", "--item-id=-item", "--output", "json"]])

    def test_extra_fields_fall_back_to_the_uri_and_known_empty_fields_do_not(self):
        def responses(args):
            if "--output" in args:
                return mock.Mock(returncode=0, stdout=_item_doc(username=""), stderr="")
            return mock.Mock(returncode=0, stdout="from-uri\n", stderr="")

        calls, patch = self._cli(responses)
        with patch:
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "s", "i", "API token"), ("from-uri", "ready"))
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "s", "i", "token"), ("from-uri", "ready"))
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "s", "i", "username"), ("", "ready"))
        self.assertEqual(calls[0], ["item", "view", "pass://s/i/API token"], "a field with a space never takes the JSON path")
        self.assertIn(["item", "view", "pass://s/i/token"], calls, "a field the item type does not have is left to pass-cli")
        self.assertNotIn(["item", "view", "pass://s/i/username"], calls, "an empty field is known to be empty")

    def test_session_errors_stop_at_the_first_call(self):
        calls, patch = self._cli(lambda args: mock.Mock(returncode=1, stdout="", stderr="Error: not logged in"))
        with patch:
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "s", "i", "password"), ("", "unauthenticated"))
        self.assertEqual(len(calls), 1)

    def test_malformed_json_falls_back_instead_of_failing(self):
        def responses(args):
            if "--output" in args:
                return mock.Mock(returncode=0, stdout="not json", stderr="")
            return mock.Mock(returncode=0, stdout="pw\n", stderr="")

        calls, patch = self._cli(responses)
        with patch:
            self.assertEqual(autofill.fetch_field_secret("pass-cli", "s", "i", "password"), ("pw", "ready"))
        self.assertEqual(len(calls), 2)

    def test_copy_writes_the_field_sensitively_and_never_returns_it(self):
        written = []
        calls, patch = self._cli(lambda args: mock.Mock(returncode=0, stdout=_item_doc(), stderr=""))
        with patch, mock.patch.object(autofill, "set_sensitive_clipboard", side_effect=lambda v: written.append(v) or True):
            result = autofill.perform_copy({"cli": "pass-cli", "shareId": "s", "itemId": "i", "field": "password"})
        self.assertEqual(result, {"ok": True, "status": "copied"})
        self.assertEqual(written, ["s3cr3t!"])
        self.assertNotIn("s3cr3t!", json.dumps(result))

    def test_copy_reports_missing_items_empty_fields_and_session_state(self):
        self.assertFalse(autofill.perform_copy({"shareId": "", "itemId": "i"})["ok"])
        _, patch = self._cli(lambda args: mock.Mock(returncode=1, stdout="", stderr="session is locked"))
        with patch, mock.patch.object(autofill, "set_sensitive_clipboard") as clip:
            result = autofill.perform_copy({"shareId": "s", "itemId": "i", "field": "password"})
        self.assertEqual(result["status"], "locked")
        clip.assert_not_called()
        autofill._item_docs.clear()
        _, patch = self._cli(lambda args: mock.Mock(returncode=0, stdout=_item_doc(password=""), stderr=""))
        with patch, mock.patch.object(autofill, "set_sensitive_clipboard") as clip:
            self.assertEqual(autofill.perform_copy({"shareId": "s", "itemId": "i", "field": "password"})["status"], "empty")
        clip.assert_not_called()

    def test_time_spent_reading_the_secret_counts_toward_the_settle_wait(self):
        win = {"address": "0xabc", "class": "discord", "tags": []}
        clock = [100.0]
        sleeps = []

        def slow_fetch(*_a):
            clock[0] += 0.5
            return "pw", "ready"

        def fake_sleep(sec):
            sleeps.append(round(sec, 3))
            clock[0] += sec

        with (
            mock.patch.object(autofill.time, "monotonic", side_effect=lambda: clock[0]),
            mock.patch.object(autofill.time, "sleep", side_effect=fake_sleep),
            mock.patch.object(autofill, "fetch_field_secret", side_effect=slow_fetch),
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "save_clipboard", return_value=None),
            mock.patch.object(autofill, "restore_clipboard"),
            mock.patch.object(autofill, "paste_chunk", return_value=(True, "h")),
        ):
            result = autofill.perform_fill({"targetAddress": "0xabc", "mode": "password", "shareId": "s", "itemId": "i", "waitMs": 140})
        self.assertTrue(result["ok"])
        self.assertNotIn(0.14, sleeps, "the 140 ms settle wait is skipped after a 500 ms fetch")

        clock[0] = 200.0
        sleeps.clear()
        with (
            mock.patch.object(autofill.time, "monotonic", side_effect=lambda: clock[0]),
            mock.patch.object(autofill.time, "sleep", side_effect=fake_sleep),
            mock.patch.object(autofill, "query_active_window", return_value=win),
            mock.patch.object(autofill, "save_clipboard", return_value=None),
            mock.patch.object(autofill, "restore_clipboard"),
            mock.patch.object(autofill, "paste_chunk", return_value=(True, "h")),
        ):
            autofill.perform_fill({"targetAddress": "0xabc", "mode": "text", "value": "123456", "waitMs": 140})
        self.assertEqual(sleeps[0], 0.14, "an inline value still waits for the overlay to unmap")


class InProcessQueryTests(unittest.TestCase):
    def test_active_window_uses_the_compositor_socket_and_falls_back_to_hyprctl(self):
        with (
            mock.patch.object(autofill, "hyprland_request", return_value='{"address": "0x1", "class": "discord"}') as request,
            mock.patch.object(autofill.subprocess, "run") as run,
        ):
            self.assertEqual(autofill.query_active_window()["class"], "discord")
        request.assert_called_once_with("j/activewindow")
        run.assert_not_called()

        for broken in (None, "not json", "[1, 2]"):
            with (
                mock.patch.object(autofill, "hyprland_request", return_value=broken),
                mock.patch.object(autofill.subprocess, "run", return_value=mock.Mock(returncode=0, stdout='{"address": "0x2"}')) as run,
            ):
                self.assertEqual(autofill.query_active_window(), {"address": "0x2"}, broken)
            self.assertEqual(run.call_args.args[0], ["hyprctl", "activewindow", "-j"])

    def test_socket_request_needs_an_instance_and_survives_a_missing_socket(self):
        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": ""}):
            self.assertIsNone(autofill.hyprland_request("j/activewindow"))
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "sig", "XDG_RUNTIME_DIR": td}):
            self.assertEqual(autofill.hyprland_request_socket_path(), os.path.join(td, "hypr", "sig", ".socket.sock"))
            self.assertIsNone(autofill.hyprland_request("j/activewindow"))

    def test_fcitx_prefers_the_in_process_call_and_only_spawns_gdbus_without_gi(self):
        debug = "IC [abc] program:discord frontend:wayland cap:8 focus:1"
        with (
            mock.patch.object(autofill, "_fcitx_debug_info_inprocess", return_value=debug),
            mock.patch.object(autofill.subprocess, "run") as run,
        ):
            ic = autofill.query_fcitx_focused()
        self.assertTrue(ic["isPassword"])
        run.assert_not_called()

        # gi is importable but fcitx5 did not answer: no subprocess, try again next poll.
        with (
            mock.patch.object(autofill, "_fcitx_debug_info_inprocess", return_value=None),
            mock.patch.object(autofill, "_fcitx_bus_failed", False),
            mock.patch.object(autofill.subprocess, "run") as run,
        ):
            self.assertIsNone(autofill.query_fcitx_focused())
        run.assert_not_called()

        with (
            mock.patch.object(autofill, "_fcitx_debug_info_inprocess", return_value=None),
            mock.patch.object(autofill, "_fcitx_bus_failed", True),
            mock.patch.object(autofill.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="('" + debug + "',)")) as run,
        ):
            self.assertTrue(autofill.query_fcitx_focused()["isPassword"])
        self.assertEqual(run.call_args.args[0][0], "gdbus")


class LoginFormDetectionTests(unittest.TestCase):
    PLAIN_IC = {"isPassword": False, "isEmail": False, "isSensitive": False, "isDigit": False, "isMultiline": False, "isTerminal": False}

    def test_a_text_field_beside_a_password_field_is_the_login_half_of_a_form(self):
        atspi = {"role": "entry", "label": "", "editable": True, "formHasPassword": True}
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, atspi, False, False), ("login-text", "form"))
        self.assertEqual(autofill.classify_field_kind(None, atspi, False, False), ("login-text", "form"))
        self.assertEqual(
            autofill.classify_field_kind(dict(self.PLAIN_IC, isDigit=True), atspi, False, False), ("otp", "dialog"),
            "a digits-only field beside a password field is a code",
        )

    def test_labels_and_explicit_caps_still_win_over_the_form_signal(self):
        form = {"role": "entry", "editable": True, "formHasPassword": True}
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, dict(form, label="Search"), False, False), ("non-auth", "none"))
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, dict(form, label="Write a message"), False, False), ("non-auth", "none"))
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, dict(form, label="Email"), False, False), ("email", "explicit"))
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, dict(form, label="2FA code"), False, False), ("otp", "explicit"))
        self.assertEqual(autofill.classify_field_kind(dict(self.PLAIN_IC, isPassword=True), dict(form, label=""), False, False), ("password", "explicit"))
        self.assertEqual(autofill.classify_field_kind(dict(self.PLAIN_IC, isMultiline=True), dict(form, label=""), False, False), ("multiline", "generic"))
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, dict(form, label="", role="label", editable=False), False, False)[0], "text")
        self.assertEqual(autofill.classify_field_kind(self.PLAIN_IC, dict(form, label=""), True, False)[0], "terminal", "never in a terminal")

    def test_smart_mode_prompts_on_form_fields_outside_editors_and_terminals(self):
        state = {"eligible": True, "field": {"active": True, "kind": "login-text", "confidence": "form"}}
        self.assertTrue(field_watch.should_prompt(state, "smart"))
        self.assertTrue(field_watch.should_prompt(state, "all"))
        self.assertFalse(field_watch.should_prompt(state, "password"), "password mode stays strict")
        self.assertFalse(field_watch.should_prompt(dict(state, isEditor=True), "smart"))
        self.assertFalse(field_watch.should_prompt(dict(state, isTerminal=True), "smart"))
        self.assertFalse(field_watch.should_prompt(dict(state, eligible=False), "smart"), "browsers stay excluded")

    def test_form_search_is_bounded_and_finds_a_sibling_password_field(self):
        class Node:
            def __init__(self, role, children=(), parent=None):
                self.role, self.children, self.parent = role, list(children), parent
                for child in self.children:
                    child.parent = self

            def get_role_name(self):
                return self.role

            def get_child_count(self):
                return len(self.children)

            def get_child_at_index(self, idx):
                return self.children[idx]

            def get_parent(self):
                return self.parent

        focused = Node("entry")
        Node("frame", [Node("panel", [Node("form", [Node("label"), focused, Node("filler", [Node("password text")])])])])
        far = time.monotonic() + 5
        self.assertTrue(autofill._form_has_password_field(focused, far))

        lonely = Node("entry")
        Node("frame", [Node("panel", [Node("form", [lonely, Node("push button")])])])
        self.assertFalse(autofill._form_has_password_field(lonely, far))

        only_self = Node("password text")
        Node("frame", [Node("form", [only_self])])
        self.assertFalse(autofill._form_has_password_field(only_self, far), "the focused field does not count as its own sibling")

        elsewhere = Node("entry")
        Node("application", [Node("frame", [Node("panel", [elsewhere])]), Node("frame", [Node("password text")])])
        self.assertFalse(autofill._form_has_password_field(elsewhere, far), "another window's password field is not this form")

        wide = Node("entry")
        Node("frame", [Node("form", [wide] + [Node("label") for _ in range(400)] + [Node("password text")])])
        self.assertFalse(autofill._form_has_password_field(wide, far), "a huge container is not walked to the end")
        self.assertFalse(autofill._form_has_password_field(focused, time.monotonic() - 1), "an expired deadline stops the walk")

    def test_polling_is_fast_only_where_it_is_cheap(self):
        self.assertEqual(field_watch.poll_interval_for({"eligible": True, "show": False}, 0.12, True), 0.12)
        self.assertEqual(field_watch.poll_interval_for({"eligible": True, "show": True}, 0.12, True), 0.12)
        self.assertGreaterEqual(field_watch.poll_interval_for({"eligible": False}, 0.12, True), 2.5)
        self.assertGreaterEqual(field_watch.poll_interval_for({"eligible": True, "show": True}, 0.12, False), 0.45, "hyprctl fallback polls slowly")
        self.assertGreaterEqual(field_watch.poll_interval_for(None, 0.12, False), 0.45)


if __name__ == "__main__":
    unittest.main()
