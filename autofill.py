#!/usr/bin/env python3
"""Inspect focused non-browser windows and securely autofill credentials.

All secrets stay inside this short-lived process:
  - Passwords and fields are fetched directly via `pass-cli item view` (never
    passed through QML memory or argv). The item is read once as JSON, which
    pass-cli answers about twice as fast as a `pass://` field URI, and only the
    requested field is kept.
  - Clipboard injection uses `wl-copy --sensitive` so Omarchy's clipboard
    history never records secrets, then triggers Hyprland's key-state paste
    (`CTRL+V` in GUI apps, `CTRL+SHIFT+V` in terminals) so it works reliably on
    French AZERTY and every other keyboard layout across GTK, Qt, Electron,
    XWayland and terminals.
  - Before every step this script verifies the target window address is still
    focused, checks again once the secret is on the clipboard, and addresses
    the paste key to that window, so a focus change cannot deliver it anywhere
    else. It then restores the previous clipboard (kept in memory only) if it
    has not changed meanwhile.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata

import fetch


# fcitx5 CapabilityFlag bits (from Fcitx5/Utils/fcitx-utils/capabilityflags.h)
FCITX_CAP_PASSWORD = 1 << 3
FCITX_CAP_EMAIL = 1 << 7
FCITX_CAP_DIGIT = 1 << 8
FCITX_CAP_NUMBER = 1 << 14
FCITX_CAP_TERMINAL = 1 << 32
FCITX_CAP_MULTILINE = 1 << 35
FCITX_CAP_SENSITIVE = 1 << 36
FCITX_CAP_DISABLE = 1 << 40

BROWSER_TAGS = frozenset({"chromium-based-browser", "firefox-based-browser"})
TERMINAL_TAGS = frozenset({"terminal"})

BROWSER_CLASS_RE = re.compile(
    r"^(?:"
    r"brave(?:-origin|-browser(?:-beta|-nightly)?)?|"
    r"com\.brave\.Browser|"
    r"chromium(?:-browser)?|"
    r"org\.chromium\.Chromium|"
    r"google-chrome(?:-beta|-unstable|-canary)?|"
    r"com\.google\.Chrome|"
    r"firefox(?:-esr|-beta|-developer-edition|-nightly)?|"
    r"org\.mozilla\.firefox|"
    r"librewolf|"
    r"io\.gitlab\.librewolf-community|"
    r"zen(?:-browser|-alpha|-beta|-twilight)?|"
    r"app\.zen_browser\.zen|"
    r"vivaldi(?:-stable|-snapshot)?|"
    r"com\.vivaldi\.Vivaldi|"
    r"microsoft-edge(?:-beta|-dev|-canary)?|"
    r"com\.microsoft\.Edge|"
    r"helium(?:-origin|-browser)?|"
    r"opera(?:-beta|-developer)?|"
    r"floorp|"
    r"waterfox|"
    r"epiphany|"
    r"org\.gnome\.epiphany|"
    r"qutebrowser|"
    r"tor[- ]?browser|"
    r"mullvad[- ]?browser|"
    r"ungoogled-chromium|"
    r"thorium(?:-browser)?|"
    r"falkon|midori|ladybird|nyxt|arc|comet|dia|"
    r"(?:chrome|brave|chromium|vivaldi|msedge|helium)-.*-default"
    r")$",
    re.IGNORECASE,
)

TERMINAL_CLASS_RE = re.compile(
    r"^(?:"
    r"alacritty|ghostty|com\.mitchellh\.ghostty|kitty|foot|footclient|org\.codeberg\.dnkl\.foot|"
    r"wezterm|org\.wezfurlong\.wezterm|org\.omarchy\.agent|org\.omarchy\.terminal|"
    r"konsole|gnome-terminal|org\.gnome\.Console|kgx|ptyxis|org\.gnome\.Ptyxis|"
    r"blackbox|com\.raggesilver\.BlackBox|rio|contour|warp|dev\.warp\.Warp|tabby|hyper|"
    r"xfce4-terminal|mate-terminal|lxterminal|tilix|terminator|sakura|terminology|urxvt|xterm|st"
    r")$",
    re.IGNORECASE,
)

SELF_CLASS_RE = re.compile(r"^(?:quickshell|org\.quickshell\..*|omarchy-shell)$", re.IGNORECASE)

FCITX_IC_RE = re.compile(
    r"IC\s+\[(?P<id>[^\]]+)\]\s+"
    r"program:(?P<program>\S*)\s+"
    r"frontend:(?P<frontend>\S+)\s+"
    r"cap:(?P<cap>[0-9a-fA-F]+)\s+"
    r"focus:(?P<focus>[01])"
)

OTP_LABEL_RE = re.compile(
    r"(?:"
    r"\b(?:otp|totp|2fa|a2f|mfa|two[- ]factor|2[- ]factor|two[- ]step|2[- ]step|multi[- ]factor|"
    r"double\s+authentification|double\s+facteur|deux\s+[ée]tapes|"
    r"authentification\s+[àa]\s+deux\s+facteurs|authenticator\s+app)\b|"
    r"\b(?:verification|security|auth(?:enticator|entication)?|one[- ]time|login|sign[- ]?in|"
    r"confirmation|2fa|mfa|totp|otp|backup|recovery)\s+code\b|"
    r"\bcode\s+(?:de\s+v[ée]rification|d['’]authentification|de\s+s[ée]curit[ée]|"
    r"de\s+connexion|de\s+confirmation|de\s+r[ée]cup[ée]ration|[àa]\s+usage\s+unique|"
    r"temporaire|2fa|a2f|otp|totp)\b|"
    r"\b(?:6|six|8|eight)[\s-]*(?:digits?|chiffres?)\b"
    r")",
    re.I,
)
PASSWORD_LABEL_RE = re.compile(
    r"\b(?:pass(?:word|phrase|code)?|mot\s+de\s+passe|phrase\s+de\s+passe|mdp|"
    r"pin\s*code|code\s+pin|pin|secret\s*key|api\s*key|access\s*token|personal\s+access\s+token|"
    r"cl[ée]\s+(?:secr[èe]te|api|d['’]acc[èe]s)|jeton\s+d['’]acc[èe]s|"
    r"unlock|d[ée]verrouill(?:er|age)?)\b",
    re.I,
)
EMAIL_LABEL_RE = re.compile(
    r"\b(?:e-?mail|courriel|adresse\s+(?:e-?mail|mail|[ée]lectronique)|"
    r"user(?:name)?|nom\s+d['’]utilisateur|nom\s+de\s+compte|"
    r"login|identifiant(?:\s+de\s+connexion)?|sign\s*in|account\s+(?:name|id)|steam\s+account)\b",
    re.I,
)
AUTH_TITLE_RE = re.compile(
    r"\b(?:sign\s*in|log\s*in|login|connexion|se\s+connecter|authenticat(?:e|ion)|authentification|authentifier|"
    r"unlock|d[ée]verrouill(?:er|age)|password|mot\s+de\s+passe|passphrase|keyring|trousseau|"
    r"gnome[- ]keyring|kwallet|pinentry|askpass|"
    r"polkit|credentials?|identifiants?|2fa|a2f|mfa|totp|otp|two[- ]factor|two[- ]step|"
    r"double\s+authentification|v[ée]rification\s+en\s+deux\s+[ée]tapes|"
    r"verification\s+code|code\s+de\s+v[ée]rification|code\s+d['’]authentification|enter\s+pin|wi-?fi\s+password)\b",
    re.I,
)
EDITOR_CLASS_RE = re.compile(
    r"^(?:antigravity|code|code-oss|vscodium|cursor|windsurf|zed|dev\.zed\.zed|obsidian|notion|"
    r"omawrite|libreoffice.*|soffice.*|gedit|kate|org\.kde\.kate|kwrite|org\.kde\.kwrite|"
    r"org\.gnome\.texteditor|neovide|emacs|sublime_text|subl|jetbrains-.*|"
    r"idea|pycharm|webstorm|goland|clion|rider|phpstorm|datagrip|"
    r"logseq|joplin|typora|helix|lapce|geany|mousepad|featherpad|pluma)$",
    re.IGNORECASE,
)
CHAT_CLASS_RE = re.compile(
    r"^(?:"
    r"discord|com\.discordapp\.Discord|vesktop|webcord|armcord|dorion|legcord|equibop|"
    r"slack|com\.slack\.Slack|teams-for-linux|telegram|org\.telegram\.desktop|"
    r"signal|org\.signal\.Signal|element|im\.riot\.Riot|io\.element\.Element|"
    r"threema(?:-(?:desktop|web))?|ch\.threema\..*|"
    r"whatsapp.*|com\.rtosta\.zapzap|zapzap|"
    r"beeper|cinny|fractal|org\.gnome\.Fractal|dino|im\.dino\.Dino|gajim|org\.gajim\.Gajim|"
    r"zulip|mattermost|rocket\.chat|rocketchat|chat\.rocket\.RocketChat|"
    r"ferdium|org\.ferdium\.Ferdium|rambox|"
    r"thunderbird|org\.mozilla\.Thunderbird|betterbird|eu\.betterbird\.Betterbird|"
    r"geary|org\.gnome\.Geary|mailspring|"
    r"tutanota(?:-desktop)?|com\.tutanota\.Tutanota|"
    r"proton-?mail|proton\.mail|me\.proton\.Mail|"
    r"session(?:-desktop)?|simplex|chat\.simplex\..*|wire(?:-desktop)?|viber|"
    r"guilded|revolt(?:-desktop)?|nheko|im\.nheko\.Nheko|fluffychat|"
    r"neochat|org\.kde\.neochat|schildichat|de\.spiritcroc\.riotx|"
    r"chatterino|com\.chatterino\.chatterino|hexchat|weechat|halloy|caprine|bluebubbles"
    r")$",
    re.IGNORECASE,
)
# Only Discord-family clients reliably use a bare app-name title (" - Discord" / "Discord")
# on login/2FA screens and "#channel - Server" / "Friends - Discord" once logged in.
DISCORD_CHAT_CLASS_RE = re.compile(
    r"^(?:discord|com\.discordapp\.Discord|vesktop|webcord|armcord|dorion|legcord|equibop)$",
    re.IGNORECASE,
)
DISCORD_BARE_NAMES = frozenset({
    "discord", "vesktop", "webcord", "armcord", "dorion", "legcord", "equibop",
})
MINECRAFT_LAUNCHER_CLASS_RE = re.compile(
    r"^(?:lunar[- ]?client|prismlauncher|org\.prismlauncher\.PrismLauncher|"
    r"badlion(?:client)?|modrinth|com\.modrinth\.ModrinthApp|"
    r"minecraft(?:-launcher)?|atlauncher|multimc|gdlauncher|feather(?:-launcher)?)$",
    re.IGNORECASE,
)
# Channel/DM markers that ALWAYS indicate a logged-in conversation (even if the channel is named #login).
LOGGED_IN_CHAT_CHANNEL_RE = re.compile(r"(?:^|\s)(?:#\S+|@\S+)", re.I)
# Logged-in chat views/sections that are never a login screen.
LOGGED_IN_CHAT_SECTION_RE = re.compile(
    r"\b(?:general|g[ée]n[ée]ral|direct messages|messages priv[ée]s|[ée]quipes et canaux|"
    r"friends|amis|chat|inbox|notifications)\b",
    re.I,
)
# Non-auth composer/search/filter labels (EN & FR) that must never trigger autofill.
STRONG_NON_AUTH_LABEL_RE = re.compile(
    r"(?:"
    r"\b(?:write|send|type|compose|enter)\s+(?:a\s+)?message\b|"
    r"\b(?:[ée]crire|envoyer|saisir|r[ée]diger)\s+un\s+message\b|"
    r"\b(?:search|rechercher|filter|filtrer|find|chercher|ask\s+anything)\b"
    r")",
    re.I,
)
NON_AUTH_LABEL_RE = re.compile(
    r"(?:"
    r"\b(?:write|send|type|compose|enter)\s+(?:a\s+)?message\b|"
    r"\b(?:[ée]crire|envoyer|saisir|r[ée]diger)\s+un\s+message\b|"
    r"\b(?:message|reply|r[ée]pondre|search|rechercher|filter|filtrer|find|chercher|"
    r"comment|commenter|subject|objet|ask\s+anything|prompt|chat)\b"
    r")",
    re.I,
)
SSO_CONTEXT_CUE_RE = re.compile(
    r"(?:"
    r"\b(?:oauth|sso|openid|saml|federat(?:ed|ion)|single\s+sign[- ]?on|"
    r"continue\s+with|continuer\s+avec|connect\s+with|se\s+connecter\s+avec|"
    r"use\s+your\s+\w+\s+account|utilisez\s+votre\s+compte|"
    r"authorize|autoriser|sign\s+in\s+to\s+your\s+account|se\s+connecter\s+[àa]\s+votre\s+compte)\b|"
    r"microsoftonline|live\.com|accounts\.google|appleid\.apple|github\.com/login"
    r")",
    re.I,
)
SSO_PROVIDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Microsoft",
        re.compile(
            r"(?:"
            r"\b(?:microsoft|microsoftonline|live\.com|outlook|office\s*365|azure\s+ad|entra\s+id|xbox\s+live)\b|"
            r"\bsign\s+in\s+to\s+your\s+(?:microsoft\s+)?account\b|"
            r"\bse\s+connecter\s+[àa]\s+votre\s+compte(?:\s+microsoft)?\b|"
            r"\buse\s+your\s+microsoft\s+account\b|"
            r"\butilisez\s+votre\s+compte\s+microsoft\b"
            r")",
            re.I,
        ),
    ),
    ("Google", re.compile(r"\b(?:google|accounts\.google|gmail)\b", re.I)),
    ("Apple", re.compile(r"\b(?:apple(?:\s+id|\s+account)?|icloud|appleid\.apple)\b", re.I)),
    ("GitHub", re.compile(r"\bgithub\b", re.I)),
    ("GitLab", re.compile(r"\bgitlab\b", re.I)),
    ("Discord", re.compile(r"\bdiscord\b", re.I)),
    ("Steam", re.compile(r"\bsteam\b", re.I)),
    ("Xbox", re.compile(r"\bxbox\b", re.I)),
    ("Epic Games", re.compile(r"\bepic\s+games?\b", re.I)),
    ("Proton", re.compile(r"\bproton(?:\s+(?:account|mail|pass|vpn|drive))?\b", re.I)),
    ("Okta", re.compile(r"\bokta\b", re.I)),
    ("Auth0", re.compile(r"\bauth0\b", re.I)),
    ("Twitch", re.compile(r"\btwitch\b", re.I)),
    ("Riot", re.compile(r"\briot(?:\s+games?)?\b", re.I)),
    ("Cloudflare", re.compile(r"\bcloudflare\b", re.I)),
)
SECOND_LEVEL_TLDS = frozenset({"co", "com", "org", "net", "gov", "edu", "ac", "ne", "or"})
GENERIC_APP_TOKENS = frozenset({
    "app", "client", "desktop", "default", "window", "login", "signin", "sign",
    "account", "auth", "com", "org", "net", "io", "dev", "www", "linux", "for",
    "electron", "python", "python3", "java", "zenity", "kdialog", "polkit", "xdg", "portal",
    "the", "and", "new", "old", "tab", "web", "pro", "home", "work", "main",
    "personal", "private", "local", "server", "system", "settings", "config",
    "manager", "viewer", "player", "editor", "files", "file", "music", "video",
    "photo", "image", "mail", "email", "chat", "notes", "note", "docs", "doc",
    "tool", "tools", "utils", "helper", "service", "daemon", "agent", "shell",
    "gnome", "kde", "gtk", "qt5", "qt6", "omarchy", "flatpak", "snap", "bin",
    "usr", "share", "gui", "cli", "free", "plus", "official", "beta", "nightly",
    "stable", "canary", "alpha", "release", "portable", "launcher", "updater",
    "installer", "setup", "test", "demo", "admin", "user", "root", "guest",
    "mon", "mes", "les", "des", "pour", "avec", "sans",
})

# Generic toolkit/protocol fcitx5 program names that don't identify a specific app.
FCITX_GENERIC_TOOLKIT_PROGRAMS = frozenset({
    "xim", "gtk", "gtk2", "gtk3", "gtk4", "qt", "qt5", "qt6",
    "wayland", "waylandv2", "ibus", "fcitx", "fcitx5", "unknown",
})
# Runtime host program names reported by Electron/Python/Java/Flatpak/AppImage apps.
FCITX_GENERIC_RUNTIME_PROGRAMS = frozenset({
    "electron", "chromium", "chrome", "python", "python3", "java", "javaw",
    "node", "apprun", "bwrap", "flatpak", "wine", "wine64", "mainthread",
    "xdgdesktopportal",
})

EDITABLE_ATSPI_ROLES = frozenset({
    "password text", "entry", "text", "spin button", "combo box", "document text",
})

SENSITIVE_CLIP_TYPES = frozenset({
    "x-kde-passwordManagerHint",
    "ExcludeClipboardContentFromMonitorProcessing",
})

PREFERRED_CLIP_TYPES = (
    "text/plain;charset=utf-8",
    "text/plain",
    "UTF8_STRING",
)

CLIP_TEXT_HASH_TYPES = (
    "text/plain;charset=utf-8",
    "text/plain",
    "text",
)


def normalize_tag(tag: str) -> str:
    return str(tag or "").strip().lower().rstrip("*")


def parse_excluded_apps(raw: str) -> set[str]:
    return {entry.strip().lower() for entry in re.split(r"[,\n]+", raw or "") if entry.strip()}


def is_browser_window(win: dict, extra_excluded: set[str] | None = None) -> bool:
    if not isinstance(win, dict):
        return False
    tags = {normalize_tag(tag) for tag in (win.get("tags") or [])}
    if tags & BROWSER_TAGS:
        return True
    extras = extra_excluded or set()
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if not cls:
            continue
        if cls.lower() in extras or BROWSER_CLASS_RE.match(cls):
            return True
    return False


def is_self_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if cls and SELF_CLASS_RE.match(cls):
            return True
    return False


def is_terminal_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    tags = {normalize_tag(tag) for tag in (win.get("tags") or [])}
    if tags & TERMINAL_TAGS:
        return True
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if cls and TERMINAL_CLASS_RE.match(cls):
            return True
    return False


def process_comm(pid: int) -> str:
    if not pid or pid <= 0:
        return ""
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="ignore") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def process_cmdline_tokens(pid: int) -> list[str]:
    """Return executable/runtime basename hints for pid (in-memory only, never logged)."""
    if not pid or pid <= 0:
        return []
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            raw = fh.read(4096)
    except OSError:
        return []
    if not raw:
        return []
    tokens: list[str] = []
    for part in raw.split(b"\x00")[:4]:
        if not part:
            continue
        text = part.decode("utf-8", errors="ignore").strip()
        if not text or text.startswith("-"):
            continue
        base = os.path.basename(text)
        if base:
            tokens.append(base)
        # Detect Electron app bundles (e.g. /opt/App/resources/app.asar or /usr/lib/electron).
        lower = text.lower()
        if "electron" in lower or "app.asar" in lower:
            tokens.append("electron")
    return tokens


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _norm_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", _strip_accents(value).lower())


def fcitx_matches_window(ic: dict | None, win: dict) -> bool:
    """Confirm the focused fcitx5 InputContext belongs to the active Hyprland window."""
    if not ic:
        return False
    program = str(ic.get("program") or "").strip()
    if not program:
        # Anonymous wayland_v2 IC (common for GTK/Qt dialogs); allow it.
        return True
    p_norm = _norm_token(program)
    if not p_norm or p_norm in FCITX_GENERIC_TOOLKIT_PROGRAMS:
        return True

    pid = int(win.get("pid") or 0)
    comm = process_comm(pid)
    cmd_tokens = process_cmdline_tokens(pid)
    candidates = [
        str(win.get("class") or ""),
        str(win.get("appClass") or ""),
        str(win.get("initialClass") or ""),
        comm,
        *cmd_tokens,
    ]
    for cand in candidates:
        c_norm = _norm_token(cand)
        if not c_norm:
            continue
        if p_norm == c_norm:
            return True
        if (
            len(p_norm) >= 3
            and len(c_norm) >= 3
            and p_norm not in GENERIC_APP_TOKENS
            and c_norm not in GENERIC_APP_TOKENS
            and (p_norm in c_norm or c_norm in p_norm)
        ):
            return True
        # Match meaningful reverse-DNS / hyphenated segments (e.g. com.spotify.Client -> spotify).
        for seg in re.split(r"[._/\-\s]+", _strip_accents(cand).lower()):
            s_norm = _norm_token(seg)
            if len(s_norm) < 3 or s_norm in GENERIC_APP_TOKENS:
                continue
            if s_norm == p_norm or (p_norm not in GENERIC_APP_TOKENS and s_norm in p_norm):
                return True

    # Generic Electron/Chromium runtime program names inside known Electron apps/popups.
    if p_norm in {"electron", "chromium", "chrome"} and not is_terminal_window(win):
        if (
            is_chat_window(win)
            or is_editor_window(win)
            or is_minecraft_launcher_window(win)
            or (bool(win.get("floating")) and is_auth_dialog_window(win))
        ):
            return True
        if any(_norm_token(tok) in {"electron", "chromium", "chrome"} for tok in (comm, *cmd_tokens)):
            return True
    return False


def is_editor_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if cls and EDITOR_CLASS_RE.match(cls):
            return True
    return False


def is_chat_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if cls and CHAT_CLASS_RE.match(cls):
            return True
    return False


def is_editor_or_chat_window(win: dict) -> bool:
    return is_editor_window(win) or is_chat_window(win)


def is_discord_chat_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if cls and DISCORD_CHAT_CLASS_RE.match(cls):
            return True
    return False


def is_minecraft_launcher_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    for key in ("class", "appClass", "initialClass"):
        cls = str(win.get(key) or "").strip()
        if cls and MINECRAFT_LAUNCHER_CLASS_RE.match(cls):
            return True
    return False


def is_logged_out_chat_window(win: dict) -> bool:
    """Detect login/2FA screens of chat/mail apps without false-triggering on logged-in views."""
    if not is_chat_window(win):
        return False
    title = str(win.get("title") or "").strip()
    is_discord = is_discord_chat_window(win)
    if not title:
        return is_discord
    if LOGGED_IN_CHAT_CHANNEL_RE.search(title):
        return False
    if LOGGED_IN_CHAT_SECTION_RE.search(title):
        return False
    if AUTH_TITLE_RE.search(title):
        return True
    if " | " in title:
        return False
    # Only Discord-family clients reliably show a bare app-name title (" - Discord" / "Discord")
    # when logged out; other chat/mail apps (Threema, Signal, Telegram, etc.) keep bare titles when logged in.
    if is_discord:
        cleaned = _norm_token(title)
        return not cleaned or cleaned in DISCORD_BARE_NAMES
    return False


def detect_sso_provider(
    win: dict,
    atspi_info: dict | None = None,
    fcitx_ic: dict | None = None,
) -> str:
    """Detect well-known OAuth/SSO providers from window title, AT-SPI2 context, or launcher popups."""
    if not isinstance(win, dict):
        return ""
    if is_browser_window(win) or is_self_window(win) or is_editor_window(win) or is_terminal_window(win):
        return ""
    title = str(win.get("title") or "").strip()
    atspi_context = str((atspi_info or {}).get("context") or "").strip()
    atspi_label = str((atspi_info or {}).get("label") or "").strip()
    combined = " · ".join(part for part in (title, atspi_context, atspi_label) if part)

    # Never infer an SSO provider on a logged-in chat/mail conversation.
    if is_chat_window(win):
        if LOGGED_IN_CHAT_CHANNEL_RE.search(title) or LOGGED_IN_CHAT_SECTION_RE.search(title):
            return ""
        if not AUTH_TITLE_RE.search(combined) and not SSO_CONTEXT_CUE_RE.search(combined):
            return ""

    is_floating = bool(win.get("floating"))
    is_sensitive = bool((fcitx_ic or {}).get("isSensitive"))
    has_auth_cue = bool(
        AUTH_TITLE_RE.search(combined)
        or SSO_CONTEXT_CUE_RE.search(combined)
        or (is_floating and is_sensitive)
    )

    host_tokens = normalized_app_tokens(str(win.get("class") or win.get("appClass") or ""))
    host_tokens |= normalized_app_tokens(str(win.get("initialClass") or ""))

    if combined and has_auth_cue:
        for provider, pattern in SSO_PROVIDER_PATTERNS:
            if pattern.search(combined):
                # Avoid labeling a native app's own login screen as an external SSO provider
                # when the host app already carries that brand token.
                provider_tokens = normalized_app_tokens(provider)
                if provider_tokens and provider_tokens.issubset(host_tokens):
                    return ""
                return provider

    # Minecraft launchers (Lunar Client, Prism, Badlion, Modrinth, etc.) authenticate
    # exclusively through Microsoft OAuth popups even when the popup title is empty or generic.
    if is_minecraft_launcher_window(win) and (is_floating or has_auth_cue or is_sensitive):
        cleaned_title = _norm_token(title)
        if (
            not cleaned_title
            or cleaned_title in host_tokens
            or has_auth_cue
            or is_sensitive
            or cleaned_title in {"signin", "login", "account", "microsoft", "minecraft", "lunarclient"}
        ):
            return "Microsoft"

    return ""


def hostname_token(url: str) -> str:
    s = str(url or "").strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = re.split(r"[/?#]", s, maxsplit=1)[0]
    if "@" in s:
        s = s.rsplit("@", 1)[1]
    if s.startswith("["):
        # IPv6 literal
        return ""
    s = s.split(":", 1)[0]
    s = re.sub(r"^www\.", "", s)
    if not s or s == "localhost" or re.fullmatch(r"[0-9.]+", s):
        return ""
    parts = [p for p in s.split(".") if p]
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in SECOND_LEVEL_TLDS:
        return parts[-3]
    if len(parts) >= 2:
        return parts[-2]
    return s


def normalized_app_tokens(app_class: str) -> set[str]:
    tokens: set[str] = set()
    for seg in re.split(r"[._/\-\s]+", _strip_accents(str(app_class or "").strip()).lower()):
        tok = re.sub(r"[^a-z0-9]+", "", seg)
        if len(tok) >= 3 and tok not in GENERIC_APP_TOKENS:
            tokens.add(tok)
    return tokens


def is_auth_dialog_window(win: dict) -> bool:
    if not isinstance(win, dict):
        return False
    if is_logged_out_chat_window(win):
        return True
    title = str(win.get("title") or "").strip()
    if not title:
        return False
    return bool(AUTH_TITLE_RE.search(title))


def parse_fcitx_debug_info(text: str) -> dict | None:
    """Return the focused, enabled fcitx5 InputContext, if any."""
    for match in FCITX_IC_RE.finditer(text or ""):
        if match.group("focus") != "1":
            continue
        cap = int(match.group("cap"), 16)
        if cap & FCITX_CAP_DISABLE:
            continue
        return {
            "id": match.group("id"),
            "program": match.group("program"),
            "frontend": match.group("frontend"),
            "cap": cap,
            "isPassword": bool(cap & FCITX_CAP_PASSWORD),
            "isSensitive": bool(cap & FCITX_CAP_SENSITIVE),
            "isEmail": bool(cap & FCITX_CAP_EMAIL),
            "isDigit": bool(cap & (FCITX_CAP_DIGIT | FCITX_CAP_NUMBER)),
            "isMultiline": bool(cap & FCITX_CAP_MULTILINE),
            "isTerminal": bool(cap & FCITX_CAP_TERMINAL),
        }
    return None


def classify_field_kind(
    fcitx_ic: dict | None,
    atspi_info: dict | None,
    is_terminal: bool,
    auth_dialog: bool = False,
) -> tuple[str, str]:
    """Return (kind, confidence).

    confidence is 'explicit' | 'dialog' | 'form' | 'sensitive' | 'generic' | 'none'.
    """
    # Multiline composers/editors are never login/email/password/OTP fields.
    if fcitx_ic and fcitx_ic.get("isMultiline"):
        return "multiline", "generic"

    explicit_fcitx_password = bool(fcitx_ic and fcitx_ic.get("isPassword"))
    if atspi_info:
        role = str(atspi_info.get("role") or "").lower()
        label = str(atspi_info.get("label") or "")
        is_editable_atspi = bool(atspi_info.get("editable")) or role in EDITABLE_ATSPI_ROLES
        if role == "password text":
            return "password", "explicit"
        if is_editable_atspi:
            if OTP_LABEL_RE.search(label):
                return "otp", "explicit"
            if not explicit_fcitx_password and STRONG_NON_AUTH_LABEL_RE.search(label):
                return "non-auth", "none"
            if PASSWORD_LABEL_RE.search(label):
                return "password", "explicit"
            if EMAIL_LABEL_RE.search(label):
                return "email", "explicit"
            if not explicit_fcitx_password and NON_AUTH_LABEL_RE.search(label):
                return "non-auth", "none"
            # An unlabelled text field beside a password field is the login half of a form.
            if (
                atspi_info.get("formHasPassword")
                and not explicit_fcitx_password
                and not is_terminal
                and not (fcitx_ic and fcitx_ic.get("isEmail"))
            ):
                if fcitx_ic and fcitx_ic.get("isDigit"):
                    return "otp", "dialog"
                return "login-text", "form"
    if fcitx_ic:
        if fcitx_ic.get("isPassword"):
            return "password", "explicit"
        if fcitx_ic.get("isEmail"):
            return "email", "explicit"
        if fcitx_ic.get("isDigit") and auth_dialog:
            return "otp", "dialog"
        if fcitx_ic.get("isTerminal") or is_terminal:
            return "terminal", "generic"
        if auth_dialog:
            return "login-text", "dialog"
        if fcitx_ic.get("isSensitive"):
            # Sensitive-only (without Password) is common in Chromium/Electron OAuth
            # webviews on email/username inputs; never classify it as "password".
            return "login-text", "sensitive"
        return "text", "generic"
    if atspi_info and atspi_info.get("editable"):
        if auth_dialog:
            return "login-text", "dialog"
        return "text", "generic"
    return ("terminal", "generic") if is_terminal else ("none", "none")


def hyprland_request_socket_path() -> str:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or ""
    if not sig:
        return ""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(runtime, "hypr", sig, ".socket.sock")


def hyprland_request(command: str, timeout: float = 0.5) -> str | None:
    """One request on Hyprland's command socket; None when it cannot be reached.

    This is what hyprctl does, without starting a process for every poll.
    """
    path = hyprland_request_socket_path()
    if not path:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            sock.sendall(command.encode("utf-8"))
            chunks = []
            while True:
                chunk = sock.recv(8192)
                if not chunk:
                    break
                chunks.append(chunk)
                if sum(len(part) for part in chunks) > 1_048_576:
                    return None
        return b"".join(chunks).decode("utf-8", errors="replace")
    except OSError:
        return None


def query_active_window() -> dict:
    raw = hyprland_request("j/activewindow")
    if raw is not None:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    try:
        proc = subprocess.run(
            ["hyprctl", "activewindow", "-j"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def query_cursor_pos() -> dict | None:
    try:
        proc = subprocess.run(
            ["hyprctl", "cursorpos", "-j"],
            capture_output=True,
            text=True,
            timeout=1.0,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        if isinstance(data, dict) and "x" in data and "y" in data:
            return {"x": int(data["x"]), "y": int(data["y"])}
    except Exception:
        pass
    return None


_GVARIANT_ESCAPE_RE = re.compile(r"\\([nrt\\'\"])")
_GVARIANT_ESCAPE_MAP = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", '"': '"'}


def unescape_gvariant_string(raw: str) -> str:
    """Decode a single-element gdbus GVariant string tuple like ('...\\n',)."""
    text = (raw or "").strip()
    if (text.startswith("('") and text.endswith("',)")) or (text.startswith('("') and text.endswith('",)')):
        text = text[2:-3]
        return _GVARIANT_ESCAPE_RE.sub(lambda m: _GVARIANT_ESCAPE_MAP[m.group(1)], text)
    return text


_fcitx_bus = None
_fcitx_bus_failed = False


def _fcitx_debug_info_inprocess() -> str | None:
    """fcitx5's DebugInfo over a kept session-bus connection; None if unavailable."""
    global _fcitx_bus, _fcitx_bus_failed
    if _fcitx_bus_failed:
        return None
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        if _fcitx_bus is None:
            _fcitx_bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = _fcitx_bus.call_sync(
            "org.fcitx.Fcitx5",
            "/controller",
            "org.fcitx.Fcitx.Controller1",
            "DebugInfo",
            None,
            GLib.VariantType("(s)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            500,
            None,
        )
        return str(reply.unpack()[0])
    except ImportError:
        _fcitx_bus_failed = True
        return None
    except Exception:
        # fcitx5 not running right now, or the call timed out: try again next time.
        return None


def query_fcitx_focused() -> dict | None:
    text = _fcitx_debug_info_inprocess()
    if text is not None:
        return parse_fcitx_debug_info(text)
    if not _fcitx_bus_failed:
        return None
    try:
        proc = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.fcitx.Fcitx5",
                "--object-path",
                "/controller",
                "--method",
                "org.fcitx.Fcitx.Controller1.DebugInfo",
            ],
            capture_output=True,
            text=True,
            timeout=0.8,
        )
        if proc.returncode != 0:
            return None
        return parse_fcitx_debug_info(unescape_gvariant_string(proc.stdout))
    except Exception:
        return None


FORM_CONTAINER_ROLES = frozenset({"form", "dialog", "alert", "panel", "filler", "section", "grouping", "document web", "frame"})


def _form_has_password_field(focused, deadline: float, max_nodes: int = 160) -> bool:
    """True when a password entry shares the focused field's form.

    A text field next to a password field is the username or email half of a
    login form, whatever its label says. Looks at up to four enclosing
    containers and a bounded number of their descendants.
    """
    budget = [max_nodes]

    def contains_password(node, depth: int, skip) -> bool:
        if node is None or depth > 6 or budget[0] <= 0 or time.monotonic() > deadline:
            return False
        budget[0] -= 1
        try:
            if node != skip and (node.get_role_name() or "").lower() == "password text":
                return True
            count = min(node.get_child_count(), 24)
        except Exception:
            return False
        for idx in range(count):
            try:
                child = node.get_child_at_index(idx)
            except Exception:
                continue
            if contains_password(child, depth + 1, skip):
                return True
        return False

    node = focused
    for _ in range(4):
        try:
            node = node.get_parent()
        except Exception:
            return False
        if node is None:
            return False
        try:
            role = (node.get_role_name() or "").lower()
        except Exception:
            return False
        if role in FORM_CONTAINER_ROLES and contains_password(node, 0, focused):
            return True
        if role in {"frame", "document web", "dialog"}:
            # The window itself was searched: nothing further up belongs to this form.
            return False
    return False


def query_atspi_focused(target_pid: int = 0, app_class: str = "") -> dict | None:
    """Best-effort fast AT-SPI2 lookup for focused text field label and geometry."""
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        # A hung application must not stall the watcher: AT-SPI calls block on
        # D-Bus, and the deadline below can only be checked between them.
        Atspi.set_timeout(250, 250)
    except Exception:
        return None

    deadline = time.monotonic() + 0.18
    class_norm = _norm_token(app_class.split(".")[-1] if app_class else "")

    def walk(node, depth: int):
        if depth > 12 or node is None or time.monotonic() > deadline:
            return None
        try:
            states = node.get_state_set()
            if states and states.contains(Atspi.StateType.FOCUSED):
                return node
        except Exception:
            return None
        try:
            count = min(node.get_child_count(), 48)
        except Exception:
            return None
        for idx in range(count):
            found = walk(node.get_child_at_index(idx), depth + 1)
            if found is not None:
                return found
        return None

    try:
        desktop = Atspi.get_desktop(0)
        count = min(desktop.get_child_count(), 24)
        for idx in range(count):
            if time.monotonic() > deadline:
                break
            app = desktop.get_child_at_index(idx)
            if not app:
                continue
            if target_pid or class_norm:
                matched = False
                try:
                    pid = app.get_process_id()
                    if target_pid and pid and pid == target_pid:
                        matched = True
                except Exception:
                    pass
                if not matched and class_norm:
                    try:
                        name_norm = _norm_token(app.get_name() or "")
                    except Exception:
                        name_norm = ""
                    if name_norm and (name_norm == class_norm or name_norm in class_norm or class_norm in name_norm):
                        matched = True
                if not matched:
                    continue
            focused = walk(app, 0)
            if focused is None:
                continue
            role = (focused.get_role_name() or "").lower()
            states = focused.get_state_set()
            editable = bool(
                states
                and (
                    states.contains(Atspi.StateType.EDITABLE)
                    or role in {"password text", "entry", "text", "terminal", "document text"}
                )
            )
            label_parts = []
            for candidate in (focused.get_name(), focused.get_description()):
                text = (candidate or "").strip()
                if text:
                    label_parts.append(text)
            try:
                attrs = focused.get_attributes() or {}
                for attr_key in ("placeholder-text", "placeholder", "aria-label"):
                    val = str(attrs.get(attr_key) or "").strip()
                    if val:
                        label_parts.append(val)
            except Exception:
                pass
            try:
                for rel in focused.get_relation_set() or []:
                    if rel.get_relation_type() == Atspi.RelationType.LABELLED_BY:
                        for t_idx in range(min(rel.get_n_targets(), 3)):
                            target_obj = rel.get_target(t_idx)
                            if target_obj:
                                t_name = (target_obj.get_name() or "").strip()
                                if t_name:
                                    label_parts.append(t_name)
            except Exception:
                pass
            seen_labels: set[str] = set()
            unique_labels = []
            for part in label_parts:
                key = part.lower()
                if key not in seen_labels:
                    seen_labels.add(key)
                    unique_labels.append(part)
            label = " · ".join(unique_labels)[:120]
            context_parts = []
            seen_ctx: set[str] = set()
            try:
                parent = focused.get_parent()
                hops = 0
                while parent is not None and hops < 8:
                    hops += 1
                    p_role = (parent.get_role_name() or "").lower()
                    if p_role in {"document web", "document frame", "frame", "dialog", "alert", "panel", "root pane", "grouping", "form"}:
                        p_name = (parent.get_name() or "").strip()
                        if p_name:
                            p_key = p_name.lower()
                            if p_key not in seen_ctx and p_key not in seen_labels:
                                seen_ctx.add(p_key)
                                context_parts.append(p_name)
                    parent = parent.get_parent()
            except Exception:
                pass
            context = " · ".join(context_parts)[:200]
            form_has_password = False
            if role != "password text":
                try:
                    form_has_password = _form_has_password_field(focused, deadline)
                except Exception:
                    form_has_password = False
            rect = None
            try:
                ext = focused.get_extents(Atspi.CoordType.SCREEN)
                if ext.width > 0 and ext.height > 0 and ext.x >= 0 and ext.y >= 0:
                    rect = {"x": int(ext.x), "y": int(ext.y), "width": int(ext.width), "height": int(ext.height)}
            except Exception:
                pass
            return {
                "role": role,
                "label": label,
                "context": context,
                "editable": editable,
                "rect": rect,
                "formHasPassword": form_has_password,
            }
    except Exception:
        return None
    return None


def inspect_target(
    excluded_raw: str = "",
    include_atspi: bool = True,
    include_cursor: bool = True,
    win: dict | None = None,
) -> dict:
    win = query_active_window() if win is None else win
    excluded = parse_excluded_apps(excluded_raw)
    address = str(win.get("address") or "").strip()
    pid = int(win.get("pid") or 0)
    is_self = is_self_window(win)
    is_browser = is_browser_window(win, excluded)
    is_terminal = is_terminal_window(win)
    is_editor = is_editor_window(win)
    is_chat = is_chat_window(win)
    is_floating = bool(win.get("floating"))
    eligible = bool(address) and not is_browser and not is_self

    raw_fcitx = query_fcitx_focused() if eligible else None
    fcitx_ic = raw_fcitx if fcitx_matches_window(raw_fcitx, win) else None
    atspi_info = query_atspi_focused(pid, str(win.get("class") or "")) if (eligible and include_atspi) else None
    sso_provider = detect_sso_provider(win, atspi_info, fcitx_ic) if eligible else ""
    auth_dialog = (is_auth_dialog_window(win) or bool(sso_provider)) and not is_editor
    field_kind, confidence = classify_field_kind(fcitx_ic, atspi_info, is_terminal, auth_dialog)
    field_active = bool(fcitx_ic is not None or (atspi_info and atspi_info.get("editable")))

    at = win.get("at") if isinstance(win.get("at"), list) and len(win.get("at")) >= 2 else [0, 0]
    size = win.get("size") if isinstance(win.get("size"), list) and len(win.get("size")) >= 2 else [0, 0]

    return {
        "ok": True,
        "eligible": eligible,
        "isBrowser": is_browser,
        "isSelf": is_self,
        "isTerminal": is_terminal,
        "isEditor": is_editor,
        "isChat": is_chat,
        "floating": is_floating,
        "authDialog": auth_dialog,
        "ssoProvider": sso_provider,
        "pid": pid,
        "address": address,
        "appClass": str(win.get("class") or ""),
        "initialClass": str(win.get("initialClass") or ""),
        "title": str(win.get("title") or ""),
        "tags": list(win.get("tags") or []),
        "monitor": int(win.get("monitor") or 0),
        "xwayland": bool(win.get("xwayland")),
        "rect": {"x": int(at[0]), "y": int(at[1]), "width": int(size[0]), "height": int(size[1])},
        "cursor": query_cursor_pos() if include_cursor else None,
        "field": {
            "active": field_active,
            "kind": field_kind,
            "confidence": confidence,
            "multiline": bool(fcitx_ic and fcitx_ic.get("isMultiline")),
            "isSensitive": bool(fcitx_ic and fcitx_ic.get("isSensitive")),
            "isDigit": bool(fcitx_ic and fcitx_ic.get("isDigit")),
            "icId": str((fcitx_ic or {}).get("id") or ""),
            "icCap": int((fcitx_ic or {}).get("cap") or 0),
            "label": (atspi_info or {}).get("label", ""),
            "rect": (atspi_info or {}).get("rect"),
        },
    }


# ── Clipboard snapshot & restore (in-memory only) ────────────────────────────


def hash_clipboard_bytes(data: bytes) -> str:
    """Hash clipboard text bytes consistently across trailing-newline/CRLF differences."""
    normalized = data.replace(b"\r\n", b"\n").rstrip(b"\n")
    return hashlib.sha256(normalized if normalized else data).hexdigest()


def _list_clipboard_types() -> list[str] | None:
    try:
        listed = subprocess.run(
            ["wl-paste", "--list-types"],
            capture_output=True,
            text=True,
            timeout=1.0,
        )
        if listed.returncode != 0:
            return None
        return [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    except Exception:
        return None


def save_clipboard() -> tuple[str, bytes] | None:
    """Capture current non-sensitive clipboard bytes in memory."""
    try:
        types = _list_clipboard_types()
        if not types or any(t in SENSITIVE_CLIP_TYPES for t in types):
            # Never back up an existing secret (x-kde-passwordManagerHint).
            return None
        chosen = ""
        for pref in PREFERRED_CLIP_TYPES:
            if pref in types:
                chosen = pref
                break
        if not chosen:
            chosen = next((t for t in types if t.startswith("image/")), "")
        if not chosen:
            return None
        content = subprocess.run(
            ["wl-paste", "--no-newline", "--type", chosen],
            capture_output=True,
            timeout=1.5,
        )
        if content.returncode != 0 or not content.stdout or len(content.stdout) > 8 * 1024 * 1024:
            return None
        return (chosen, content.stdout)
    except Exception:
        return None


def clipboard_sha256() -> str:
    for mime in CLIP_TEXT_HASH_TYPES:
        try:
            proc = subprocess.run(
                ["wl-paste", "--no-newline", "--type", mime],
                capture_output=True,
                timeout=1.0,
            )
            if proc.returncode == 0:
                return hash_clipboard_bytes(proc.stdout)
        except Exception:
            return ""
    return ""


def set_sensitive_clipboard(value: str) -> bool:
    # wl-copy forks a background Wayland selection server that inherits open
    # stdout/stderr pipes; DEVNULL prevents subprocess.run from hanging on EOF.
    try:
        proc = subprocess.run(
            ["wl-copy", "--sensitive"],
            input=value.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3.0,
        )
        return proc.returncode == 0
    except Exception:
        return False


def restore_clipboard(saved: tuple[str, bytes] | None, expected_hash: str) -> None:
    """Restore previous clipboard only if it still holds the secret we wrote."""
    current = clipboard_sha256()
    if expected_hash:
        if current and current != expected_hash:
            return
        if not current:
            types = _list_clipboard_types()
            # If the clipboard now holds non-text content (e.g. an image copied
            # mid-fill) without our sensitive hint, leave the user's new copy alone.
            if types and not any(t in SENSITIVE_CLIP_TYPES for t in types):
                return
    try:
        if saved is not None:
            mime, payload = saved
            subprocess.run(
                ["wl-copy", "--type", mime],
                input=payload,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
        else:
            subprocess.run(
                ["wl-copy", "--clear"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
    except Exception:
        pass


# ── Key injection via Hyprland send_key_state ────────────────────────────────


def _hyprctl_dispatch_ok(proc: subprocess.CompletedProcess) -> bool:
    if proc.returncode != 0:
        return False
    out = proc.stdout if isinstance(proc.stdout, bytes) else str(proc.stdout or "").encode("utf-8", "ignore")
    err = proc.stderr if isinstance(proc.stderr, bytes) else str(proc.stderr or "").encode("utf-8", "ignore")
    combined = (out + b"\n" + err).decode("utf-8", "ignore").strip().lower()
    if combined.startswith("error:") or "invalid dispatcher" in combined:
        return False
    # A key addressed to a window that no longer exists is reported as a warning.
    if "window not found" in combined:
        return False
    return True


HYPR_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{1,16}$")


def send_key_state(mods: str, key: str, hold_sec: float = 0.045, window_address: str = "") -> bool:
    """Press and release a key. With `window_address`, Hyprland delivers it to
    that window only, whatever has focus by then, and fails if it is gone."""
    safe_mods = re.sub(r"[^A-Za-z0-9_ ]", "", mods or "").strip()
    safe_key = re.sub(r"[^A-Za-z0-9_]", "", key or "").strip()
    if not safe_key:
        return False
    target = ""
    if window_address:
        if not HYPR_ADDRESS_RE.match(window_address):
            return False
        target = f', window = "address:{window_address}"'
    down = f'hl.dsp.send_key_state({{ mods = "{safe_mods}", key = "{safe_key}", state = "down"{target} }})'
    up = f'hl.dsp.send_key_state({{ mods = "{safe_mods}", key = "{safe_key}", state = "up"{target} }})'
    down_sent = False
    up_ok = False
    try:
        r1 = subprocess.run(["hyprctl", "dispatch", down], capture_output=True, timeout=1.5)
        if not _hyprctl_dispatch_ok(r1):
            return False
        down_sent = True
        time.sleep(hold_sec)
        r2 = subprocess.run(["hyprctl", "dispatch", up], capture_output=True, timeout=1.5)
        up_ok = _hyprctl_dispatch_ok(r2)
        return up_ok
    except Exception:
        return False
    finally:
        if down_sent and not up_ok:
            try:
                subprocess.run(["hyprctl", "dispatch", up], capture_output=True, timeout=1.5)
            except Exception:
                pass


def wait_for_target_focus(target_address: str, timeout_sec: float = 0.9) -> dict | None:
    """Wait for the overlay/panel to close and focus to return to target_address."""
    if not target_address:
        return None
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        win = query_active_window()
        if str(win.get("address") or "").strip() == target_address:
            return win
        time.sleep(0.04)
    return None


def _valid_uri_part(value: str, allow_slash: bool = False) -> bool:
    if not value or any(ch in value for ch in ("\n", "\r", "\x00")):
        return False
    if not allow_slash and "/" in value:
        return False
    return True


SIMPLE_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# The item being filled, as pass-cli returned it. Lives only for this short
# process, so a login fill reads its username and password with one call.
_item_docs: dict[tuple[str, str, str], dict | None] = {}


def _load_item_doc(cli: str, share_id: str, item_id: str) -> tuple[dict | None, str]:
    key = (cli, share_id, item_id)
    if key in _item_docs:
        return _item_docs[key], "ready" if _item_docs[key] is not None else "error"
    result = fetch.run_cli(
        cli,
        ["item", "view", f"--share-id={share_id}", f"--item-id={item_id}", "--output", "json"],
        timeout=15,
    )
    if result.returncode != 0:
        detail = result.stderr or result.stdout or ""
        return None, fetch.classify(detail, result.returncode)
    try:
        doc = json.loads(result.stdout or "")
    except json.JSONDecodeError:
        doc = None
    _item_docs[key] = doc if isinstance(doc, dict) else None
    return _item_docs[key], "ready" if _item_docs[key] is not None else "error"


def _field_from_item_doc(doc: dict, field: str) -> str | None:
    """A top-level field of the item's own content ("" when empty), or None if it has no such field."""
    item = doc.get("item") if isinstance(doc.get("item"), dict) else doc
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    if field == "note":
        value = content.get("note")
    else:
        _, payload = fetch._tagged(item)
        value = payload.get(field)
    return value if isinstance(value, str) else None


def fetch_field_secret(cli: str, share_id: str, item_id: str, field: str) -> tuple[str, str]:
    if not (_valid_uri_part(share_id) and _valid_uri_part(item_id) and _valid_uri_part(field, allow_slash=True)):
        return "", "error"
    if SIMPLE_FIELD_RE.match(field):
        doc, status = _load_item_doc(cli, share_id, item_id)
        if doc is None and status != "error":
            # A session problem: the slower lookup below would only hit it again.
            return "", status
        value = _field_from_item_doc(doc, field) if doc is not None else None
        if value is not None:
            return value, "ready"
    # Extra fields and custom sections: let pass-cli resolve the path.
    uri = f"pass://{share_id}/{item_id}/{field}"
    result = fetch.run_cli(cli, ["item", "view", uri], timeout=15)
    if result.returncode != 0:
        detail = result.stderr or result.stdout or ""
        return "", fetch.classify(detail, result.returncode)
    value = result.stdout or ""
    # Strip the single trailing newline emitted by pass-cli without eating
    # intentional blank lines inside multiline notes/fields.
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith("\n"):
        value = value[:-1]
    return value, "ready"


def _extract_totp_from_json(parsed) -> str:
    if isinstance(parsed, str):
        return parsed.strip()
    if isinstance(parsed, dict):
        for key in ("totp", "code"):
            val = parsed.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for key in ("totps", "codes", "items"):
            nested = parsed.get(key)
            if isinstance(nested, list):
                for entry in nested:
                    found = _extract_totp_from_json(entry)
                    if found:
                        return found
        for val in parsed.values():
            found = _extract_totp_from_json(val)
            if found:
                return found
    elif isinstance(parsed, list):
        for entry in parsed:
            found = _extract_totp_from_json(entry)
            if found:
                return found
    return ""


def fetch_totp_code(cli: str, share_id: str, item_id: str) -> tuple[str, str]:
    if not (_valid_uri_part(share_id) and _valid_uri_part(item_id)):
        return "", "error"
    result = fetch.run_cli(
        cli,
        ["item", "totp", f"--share-id={share_id}", f"--item-id={item_id}", "--output", "json"],
        timeout=15,
    )
    if result.returncode != 0:
        detail = result.stderr or result.stdout or ""
        return "", fetch.classify(detail, result.returncode)
    try:
        parsed = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return "", "error"
    code = _extract_totp_from_json(parsed)
    if code:
        if re.fullmatch(r"[0-9\s]+", code):
            code = re.sub(r"\s+", "", code)
        return code, "ready"
    return "", "error"


def paste_chunk(value: str, is_terminal: bool, target_address: str = "") -> tuple[bool, str]:
    """Put `value` on the clipboard and paste it into `target_address`.

    The paste key is addressed to that window, so a focus change after the
    clipboard is set cannot send the secret anywhere else. If the target lost
    focus in the meantime nothing is pasted at all; the caller then restores
    the clipboard, which takes the secret off it.
    """
    if not value:
        return False, ""
    digest = hash_clipboard_bytes(value.encode("utf-8"))
    if not set_sensitive_clipboard(value):
        return False, ""
    time.sleep(0.06)
    if target_address:
        current = query_active_window()
        if str(current.get("address") or "").strip() != target_address:
            return False, digest
    mods = "CTRL SHIFT" if is_terminal else "CTRL"
    ok = send_key_state(mods, "V", window_address=target_address)
    return ok, digest


def _safe_wait_ms(raw) -> int:
    try:
        val = int(raw if raw is not None else 140)
    except (TypeError, ValueError):
        val = 140
    return max(40, min(600, val))


def perform_fill(request: dict) -> dict:
    cli = str(request.get("cli") or "pass-cli").strip() or "pass-cli"
    target_address = str(request.get("targetAddress") or "").strip()
    is_terminal = bool(request.get("isTerminal"))
    mode = str(request.get("mode") or "password").strip().lower()
    share_id = str(request.get("shareId") or "").strip()
    item_id = str(request.get("itemId") or "").strip()
    field = str(request.get("field") or "").strip()
    username = str(request.get("username") or "")
    email = str(request.get("email") or "")
    prefer_email = bool(request.get("preferEmail"))
    inline_value = str(request.get("value") or "")
    auto_submit = bool(request.get("autoSubmit"))
    excluded = parse_excluded_apps(str(request.get("excludedApps") or ""))
    wait_ms = _safe_wait_ms(request.get("waitMs"))
    started = time.monotonic()

    if not target_address:
        return {"ok": False, "status": "no-target", "message": "No target text field."}

    # Resolve values BEFORE touching the clipboard or sending keys.
    steps: list[tuple[str, str]] = []  # ("paste", value) | ("key", keyname)
    login_pw = ""
    if mode == "text":
        if not inline_value:
            return {"ok": False, "status": "empty", "message": "Nothing to fill."}
        steps.append(("paste", inline_value))
    elif mode in {"username", "email"}:
        val = (email or username) if (mode == "email" or prefer_email) else (username or email)
        if not val and share_id and item_id:
            primary_field = "email" if (mode == "email" or prefer_email) else "username"
            fallback_field = "username" if primary_field == "email" else "email"
            val, status = fetch_field_secret(cli, share_id, item_id, primary_field)
            if status != "ready" or not val:
                val, status = fetch_field_secret(cli, share_id, item_id, fallback_field)
                if status != "ready":
                    return {"ok": False, "status": status, "message": "Could not read username."}
        if not val:
            return {"ok": False, "status": "empty", "message": "No email or username on this item."}
        steps.append(("paste", val))
    elif mode == "totp":
        val = inline_value.strip()
        if re.fullmatch(r"[0-9\s]+", val):
            val = re.sub(r"\s+", "", val)
        if not val:
            if not share_id or not item_id:
                return {"ok": False, "status": "error", "message": "Missing item id for 2FA."}
            val, status = fetch_totp_code(cli, share_id, item_id)
            if status != "ready" or not val:
                return {"ok": False, "status": status, "message": "Could not fetch 2FA code."}
        steps.append(("paste", val))
    elif mode == "field":
        if not share_id or not item_id or not field:
            return {"ok": False, "status": "error", "message": "Missing field to fill."}
        val, status = fetch_field_secret(cli, share_id, item_id, field)
        if status != "ready":
            return {"ok": False, "status": status, "message": "Could not read field."}
        if not val:
            return {"ok": False, "status": "empty", "message": "Field is empty."}
        steps.append(("paste", val))
    elif mode == "login":
        if not share_id or not item_id:
            return {"ok": False, "status": "error", "message": "Missing item id."}
        pw, status = fetch_field_secret(cli, share_id, item_id, "password")
        if status != "ready":
            return {"ok": False, "status": status, "message": "Could not read password."}
        login_pw = pw
        login_id = (email or username) if prefer_email else (username or email)
        if not login_id and not is_terminal:
            primary_field = "email" if prefer_email else "username"
            fallback_field = "username" if primary_field == "email" else "email"
            fetched_id, id_status = fetch_field_secret(cli, share_id, item_id, primary_field)
            if id_status == "ready" and fetched_id:
                login_id = fetched_id
            else:
                fetched_id, id_status = fetch_field_secret(cli, share_id, item_id, fallback_field)
                if id_status == "ready" and fetched_id:
                    login_id = fetched_id
        if login_id and not is_terminal:
            steps.append(("paste", login_id))
            if pw:
                steps.append(("key", "Tab"))
        if pw:
            steps.append(("paste", pw))
        if not steps:
            return {"ok": False, "status": "empty", "message": "Nothing to fill."}
    else:  # password
        if not share_id or not item_id:
            return {"ok": False, "status": "error", "message": "Missing item id."}
        pw, status = fetch_field_secret(cli, share_id, item_id, "password")
        if status != "ready":
            return {"ok": False, "status": status, "message": "Could not read password."}
        if not pw:
            return {"ok": False, "status": "empty", "message": "No password on this item."}
        steps.append(("paste", pw))

    if auto_submit:
        steps.append(("key", "Return"))

    # Let the overlay/panel finish unmapping and confirm focus returned to the exact
    # target. Reading the secret already took a while; only wait out the rest.
    remaining = wait_ms / 1000.0 - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)
    win = wait_for_target_focus(target_address, timeout_sec=0.9)
    if win is None:
        return {"ok": False, "status": "focus-changed", "message": "Target window lost focus; cancelled autofill."}
    if is_self_window(win):
        return {"ok": False, "status": "focus-changed", "message": "Refused to autofill into Proton Pass overlay."}
    if is_browser_window(win, excluded):
        return {"ok": False, "status": "browser", "message": "Browser or excluded app active; autofill blocked."}
    # When returning from a focus-taking overlay/panel, give Electron/Qt/GTK a
    # moment to re-arm its internal caret after Hyprland hands focus back.
    if wait_ms >= 100:
        time.sleep(0.08)

    detected_terminal = is_terminal_window(win)
    if mode == "login" and detected_terminal and not is_terminal:
        # Target turned out to be a terminal: never paste username+Tab into it.
        if not login_pw:
            return {"ok": False, "status": "empty", "message": "No password on this item."}
        steps = [("paste", login_pw)]
        if auto_submit:
            steps.append(("key", "Return"))
    is_terminal = is_terminal or detected_terminal
    is_xwayland = bool(win.get("xwayland"))

    saved_clip = save_clipboard()
    last_hash = ""
    try:
        for index, (kind, payload) in enumerate(steps):
            # Re-verify the target right before every step, the first included:
            # saving the clipboard above can take long enough for focus to move.
            current = query_active_window()
            if str(current.get("address") or "").strip() != target_address:
                return {"ok": False, "status": "focus-changed", "message": "Focus changed during autofill."}
            if is_browser_window(current, excluded) or is_self_window(current):
                return {"ok": False, "status": "browser", "message": "Browser or excluded app active; autofill blocked."}
            if kind == "paste":
                ok, chunk_hash = paste_chunk(payload, is_terminal, target_address=target_address)
                if chunk_hash:
                    last_hash = chunk_hash
                if not ok:
                    after = query_active_window()
                    if str(after.get("address") or "").strip() != target_address:
                        return {"ok": False, "status": "focus-changed", "message": "Focus changed during autofill."}
                    return {"ok": False, "status": "paste-failed", "message": "Could not paste into target window."}
                # Give async Wayland/XWayland apps (Electron/Chromium/Qt) time to read the clipboard.
                if index < len(steps) - 1:
                    time.sleep(0.38 if is_xwayland else 0.32)
                else:
                    time.sleep(0.60 if is_xwayland else 0.50)
            elif kind == "key":
                if not send_key_state("", payload, window_address=target_address):
                    return {"ok": False, "status": "key-failed", "message": "Could not send key to target window."}
                time.sleep(0.20 if is_xwayland else 0.16)
        return {"ok": True, "status": "filled", "mode": mode}
    finally:
        if last_hash:
            restore_clipboard(saved_clip, last_hash)


def perform_copy(request: dict) -> dict:
    """Copy one field of an item to the clipboard, marked sensitive."""
    cli = str(request.get("cli") or "pass-cli").strip() or "pass-cli"
    share_id = str(request.get("shareId") or "").strip()
    item_id = str(request.get("itemId") or "").strip()
    field = str(request.get("field") or "password").strip()
    if not share_id or not item_id or not field:
        return {"ok": False, "status": "error", "message": "Missing item to copy."}
    value, status = fetch_field_secret(cli, share_id, item_id, field)
    if status != "ready":
        return {"ok": False, "status": status, "message": "Could not read this field."}
    if not value:
        return {"ok": False, "status": "empty", "message": "This field is empty."}
    if not set_sensitive_clipboard(value):
        return {"ok": False, "status": "clipboard", "message": "Could not write to the clipboard."}
    return {"ok": True, "status": "copied"}


def _read_request() -> dict | None:
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return None
    return req if isinstance(req, dict) else {}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Omarchy Proton Pass autofill helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_inspect = sub.add_parser("inspect")
    p_inspect.add_argument("--exclude", default="")
    p_inspect.add_argument("--no-atspi", action="store_true")

    sub.add_parser("fill")
    sub.add_parser("copy")

    args = parser.parse_args(argv[1:])
    if args.cmd == "inspect":
        fetch.emit(inspect_target(args.exclude, include_atspi=not args.no_atspi))
        return 0
    if args.cmd in ("fill", "copy"):
        req = _read_request()
        if req is None:
            fetch.emit({"ok": False, "status": "error", "message": "Invalid request."})
            return 0
        try:
            fetch.emit(perform_fill(req) if args.cmd == "fill" else perform_copy(req))
        except Exception:
            # Never leak secrets via tracebacks or exception strings.
            message = "Autofill failed unexpectedly." if args.cmd == "fill" else "Copy failed unexpectedly."
            fetch.emit({"ok": False, "status": "error", "message": message})
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
