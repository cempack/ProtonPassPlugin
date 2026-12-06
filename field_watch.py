#!/usr/bin/env python3
"""Watch non-browser credential & text-field focus across Omarchy.

Combines Hyprland's IPC event socket (.socket2.sock, with automatic backoff
reconnect) with fcitx5's live InputContext capabilities (`Password`, `Sensitive`,
`Email`, `Digit`, `Multiline`, `Disable`, `Terminal`), PID/class-scoped AT-SPI2
enrichment (cached & skipped on browsers, editors, terminals, and logged-in
chat/mail apps), and the local metadata-only vault cache
(~/.cache/omarchy/proton-pass.json) so login/2FA/SSO fields in desktop apps
(Discord, Lunar Client Microsoft OAuth, Stremio, Steam, Spotify, Slack, Polkit…)
are detected accurately without false positives on composers or search boxes.

Modes:
  - smart (default): show the floating bar ONLY when necessary:
      1. Explicit password / 2FA fields anywhere outside browsers (never multiline).
      2. Explicit email/login inputs outside terminals & multiline composers.
      3. Single-line inputs inside auth/login/unlock dialogs, SSO popups, or
         logged-out Discord screens, and text fields that share a form with a
         password field (the username half of a login form).
      4. Sensitive-only single-line inputs (e.g. OAuth webviews) outside
         editors, chat/mail apps, and terminals.
      5. Single-line inputs in non-editor, non-chat desktop apps that have a
         matching saved login in Proton Pass AND an auth context signal
         (auth dialog, floating/modal popup, sensitive cap, or SSO provider).
     Stays silent while coding, chatting in channels/Threema, writing notes,
     searching in logged-in apps, browsing, or sitting idle in a terminal.
  - password: show strictly on explicit password/2FA fields.
  - all: show on any single-line non-browser text field (still excludes
    multiline editors, non-auth composers, browsers and idle terminals).
  - off: watcher disabled (global Quick Fill shortcut always works).

Exits cleanly when stdin closes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import socket
import sys
import time
from collections.abc import Callable

import autofill
import fetch


ALWAYS_CHECK_HYPR_EVENTS = frozenset({
    "activewindow",
    "activewindowv2",
    "focusedmon",
    "workspace",
    "workspacev2",
})
ADDR_FILTERED_HYPR_EVENTS = frozenset({
    "windowtitle",
    "windowtitlev2",
    "closewindow",
})


def _norm_hypr_addr(addr: str) -> str:
    raw = str(addr or "").strip().lower()
    if raw.startswith("0x"):
        raw = raw[2:]
    return raw.lstrip("0") or ("0" if raw else "")


SSO_PROVIDER_VAULT_TOKENS: dict[str, frozenset[str]] = {
    "microsoft": frozenset({"microsoft", "live", "outlook", "office", "microsoftonline", "hotmail", "msn", "xbox"}),
    "google": frozenset({"google", "gmail"}),
    "apple": frozenset({"apple", "icloud"}),
    "proton": frozenset({"proton", "protonmail"}),
    "epic games": frozenset({"epic", "epicgames"}),
    "riot": frozenset({"riot", "riotgames"}),
}


class VaultIndex:
    """Lightweight stat-cached set of app/SSO tokens that have saved logins/2FA."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(fetch.cache_dir(), "proton-pass.json")
        self._cache_key: tuple[int, int, int] | None = None
        self._tokens: set[str] = set()

    def tokens(self) -> set[str]:
        try:
            st = os.stat(self.path)
        except OSError:
            self._cache_key = None
            self._tokens = set()
            return self._tokens
        key = (st.st_mtime_ns, st.st_size, st.st_ino)
        if key == self._cache_key:
            return self._tokens
        self._cache_key = key
        self._tokens = extract_vault_app_tokens(self.path)
        return self._tokens

    def has_match(self, app_class: str, initial_class: str = "", sso_provider: str = "") -> bool:
        candidates: set[str] = set()
        if sso_provider:
            candidates |= autofill.normalized_app_tokens(sso_provider)
            candidates |= SSO_PROVIDER_VAULT_TOKENS.get(sso_provider.strip().lower(), frozenset())
        if app_class:
            candidates |= autofill.normalized_app_tokens(app_class)
        if initial_class:
            candidates |= autofill.normalized_app_tokens(initial_class)
        if not candidates:
            return False
        return bool(candidates & self.tokens())


def extract_vault_app_tokens(cache_path: str) -> set[str]:
    out: set[str] = set()
    try:
        with open(cache_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return out
    items = data.get("items") if isinstance(data, dict) else []
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("itemType") or item.get("item_type") or "").lower()
        if item_type != "login" and item.get("hasTotp") is not True:
            continue
        title = autofill._strip_accents(str(item.get("title") or "").strip()).lower()
        for seg in re.split(r"[^a-z0-9]+", title):
            if len(seg) >= 3 and seg not in autofill.GENERIC_APP_TOKENS:
                out.add(seg)
        urls = item.get("urls") or []
        if isinstance(urls, list):
            for url in urls:
                tok = autofill.hostname_token(str(url or ""))
                if len(tok) >= 3 and tok not in autofill.GENERIC_APP_TOKENS:
                    out.add(tok)
    return out


class AtspiCache:
    """Short-TTL cache keyed by (address, title, icId, icCap) to avoid D-Bus spam.

    Two plain text fields in one window share a key, so the hit TTL is what
    bounds how long a label from the previous field can linger.
    """

    def __init__(self, hit_ttl: float = 0.6, miss_ttl: float = 1.5) -> None:
        self.hit_ttl = hit_ttl
        self.miss_ttl = miss_ttl
        self._key: tuple | None = None
        self._value: dict | None = None
        self._expires_at: float = 0.0

    def get_or_query(
        self,
        key: tuple,
        pid: int,
        app_class: str,
        now: float | None = None,
    ) -> dict | None:
        ts = time.monotonic() if now is None else now
        if self._key == key and ts < self._expires_at:
            return self._value
        result = autofill.query_atspi_focused(pid, app_class)
        self._key = key
        self._value = result
        self._expires_at = ts + (self.hit_ttl if result is not None else self.miss_ttl)
        return result

    def clear(self) -> None:
        self._key = None
        self._value = None
        self._expires_at = 0.0


def hyprland_event_socket_path() -> str:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or ""
    if not sig:
        return ""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(runtime, "hypr", sig, ".socket2.sock")


def connect_hyprland_events() -> socket.socket | None:
    path = hyprland_event_socket_path()
    if not path or not os.path.exists(path):
        return None
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        sock.connect(path)
        sock.setblocking(False)
        return sock
    except OSError:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        return None


class HyprEventStream:
    """Manage Hyprland .socket2.sock with framing, filtering, and backoff reconnect."""

    MAX_BUFFER = 65536

    def __init__(
        self,
        connector: Callable[[], socket.socket | None] = connect_hyprland_events,
        initial_backoff: float = 1.0,
        max_backoff: float = 15.0,
    ) -> None:
        self._connector = connector
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._backoff = initial_backoff
        self._next_reconnect_at = 0.0
        self.sock: socket.socket | None = None
        self._buf = b""

    def connect_initial(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        return self.maybe_reconnect(ts)

    def maybe_reconnect(self, now: float) -> bool:
        if self.sock is not None:
            return False
        if now < self._next_reconnect_at:
            return False
        sock = self._connector()
        if sock is not None:
            self.sock = sock
            self._buf = b""
            self._backoff = self._initial_backoff
            self._next_reconnect_at = 0.0
            return True
        self._next_reconnect_at = now + self._backoff
        self._backoff = min(self._max_backoff, self._backoff * 2.0)
        return False

    def next_reconnect_deadline(self) -> float | None:
        if self.sock is not None or self._next_reconnect_at <= 0.0:
            return None
        return self._next_reconnect_at

    def _drop(self, now: float) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self._buf = b""
        self._next_reconnect_at = now + self._backoff
        self._backoff = min(self._max_backoff, self._backoff * 2.0)

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self._buf = b""

    def drain(self, current_address: str, now: float | None = None) -> bool:
        """Read available events without blocking; return True if a state check is needed."""
        if self.sock is None:
            return False
        ts = time.monotonic() if now is None else now
        need_check = False
        while True:
            try:
                chunk = self.sock.recv(8192)
            except BlockingIOError:
                break
            except OSError:
                self._drop(ts)
                return True
            if not chunk:
                self._drop(ts)
                return True
            self._buf += chunk
            if len(self._buf) > self.MAX_BUFFER:
                # Guard against unbounded growth on malformed streams while keeping tail.
                self._buf = self._buf[-self.MAX_BUFFER:]
                need_check = True
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                if self._event_is_relevant(line, current_address):
                    need_check = True
        return need_check

    @staticmethod
    def _event_is_relevant(raw_line: bytes, current_address: str) -> bool:
        if b">>" not in raw_line:
            return False
        event_b, data_b = raw_line.split(b">>", 1)
        event = event_b.decode("utf-8", errors="ignore").strip().lower()
        if event in ALWAYS_CHECK_HYPR_EVENTS:
            return True
        if event in ADDR_FILTERED_HYPR_EVENTS:
            if not current_address:
                return True
            data = data_b.decode("utf-8", errors="ignore")
            event_addr = data.split(",", 1)[0].strip()
            if not event_addr:
                return True
            return _norm_hypr_addr(event_addr) == _norm_hypr_addr(current_address)
        return False


def should_prompt(state: dict, mode: str) -> bool:
    """Decide whether the floating autofill bar should show for this snapshot."""
    if mode == "off" or not state.get("eligible"):
        return False
    field = state.get("field") or {}
    if not field.get("active"):
        return False

    kind = str(field.get("kind") or "none")
    confidence = str(field.get("confidence") or "none")
    is_multiline = bool(field.get("multiline")) or kind == "multiline"
    is_editor = bool(state.get("isEditor"))
    is_chat = bool(state.get("isChat"))
    is_terminal = bool(state.get("isTerminal"))
    has_vault_match = bool(state.get("hasVaultMatch"))

    if is_multiline or kind == "non-auth":
        return False

    if mode == "password":
        return kind in {"password", "otp"} and confidence == "explicit"

    if mode == "smart":
        # 1. Explicit password / 2FA fields ALWAYS qualify.
        if kind in {"password", "otp"} and confidence == "explicit":
            return True
        # 2. Explicit email/login inputs outside terminals & multiline composers.
        if kind == "email" and confidence == "explicit" and not is_terminal:
            return True
        # 3. Single-line inputs inside auth/login/unlock dialogs, SSO popups, or logged-out Discord
        #    screens, and text fields that share a form with a password field.
        if confidence in {"dialog", "form"} and not is_editor and not is_terminal:
            return True
        # 4. Sensitive-only single-line inputs (e.g. OAuth/private webviews) outside editors/chats/terminals.
        if confidence == "sensitive" and not is_editor and not is_chat and not is_terminal:
            return True
        # 5. Single-line inputs in non-editor, non-chat desktop apps with a saved login
        #    ONLY when backed by a real auth signal (dialog, floating popup, sensitive cap, or SSO provider).
        if has_vault_match and not is_editor and not is_chat and not is_terminal:
            has_auth_signal = bool(
                confidence == "vault-match"
                or state.get("authDialog")
                or state.get("floating")
                or field.get("isSensitive")
                or state.get("ssoProvider")
            )
            if has_auth_signal:
                return kind in {"login-text", "text", "password", "email", "otp"}
        return False

    # mode == "all": any single-line non-browser text field (excluding multiline editors and idle terminals).
    if is_terminal and not (kind == "password" and confidence == "explicit"):
        return False
    return kind in {"password", "email", "otp", "login-text", "text"}


def snapshot_payload(
    mode: str,
    excluded_raw: str,
    vault_index: VaultIndex | None = None,
    atspi_cache: AtspiCache | None = None,
) -> dict:
    info = autofill.inspect_target(excluded_raw, include_atspi=False, include_cursor=False)
    field = dict(info.get("field") or {})
    app_class = str(info.get("appClass") or "")
    initial_class = str(info.get("initialClass") or "")
    sso_provider = str(info.get("ssoProvider") or "")
    is_editor = bool(info.get("isEditor"))
    is_chat = bool(info.get("isChat"))
    is_terminal = bool(info.get("isTerminal"))
    is_floating = bool(info.get("floating"))
    auth_dialog = bool(info.get("authDialog"))
    is_multiline = bool(field.get("multiline"))

    # Skip AT-SPI2 on browsers, editors, terminals, multiline fields, and logged-in chat/mail windows.
    need_atspi = (
        bool(info.get("eligible"))
        and bool(field.get("active"))
        and not is_multiline
        and not is_terminal
        and not is_editor
        and not (is_chat and not auth_dialog)
        and (mode in {"smart", "password"} or should_prompt(info, mode))
    )
    if need_atspi:
        pid = int(info.get("pid") or 0)
        atspi_key = (
            str(info.get("address") or ""),
            str(info.get("title") or ""),
            str(field.get("icId") or ""),
            int(field.get("icCap") or 0),
        )
        if atspi_cache is not None:
            atspi = atspi_cache.get_or_query(atspi_key, pid, app_class)
        else:
            atspi = autofill.query_atspi_focused(pid, app_class)
        if atspi:
            if atspi.get("label"):
                field["label"] = atspi["label"]
            if atspi.get("rect"):
                field["rect"] = atspi["rect"]
            fcitx_proxy = {
                "isPassword": field.get("kind") == "password" and field.get("confidence") == "explicit",
                "isEmail": field.get("kind") == "email" and field.get("confidence") == "explicit",
                "isSensitive": bool(field.get("isSensitive")),
                "isDigit": bool(field.get("isDigit")),
                "isTerminal": is_terminal,
                "isMultiline": is_multiline,
            }
            if not sso_provider:
                win_proxy = {
                    "class": app_class,
                    "initialClass": initial_class,
                    "title": str(info.get("title") or ""),
                    "floating": is_floating,
                    "tags": list(info.get("tags") or []),
                }
                sso_provider = autofill.detect_sso_provider(win_proxy, atspi, fcitx_proxy)
                if sso_provider:
                    info["ssoProvider"] = sso_provider
                    auth_dialog = not is_editor
                    info["authDialog"] = auth_dialog
            kind, confidence = autofill.classify_field_kind(
                fcitx_proxy,
                atspi,
                is_terminal,
                auth_dialog,
            )
            field["kind"] = kind
            field["confidence"] = confidence
            info["field"] = field

    has_vault_match = bool(
        vault_index and vault_index.has_match(app_class, initial_class, sso_provider)
    )
    info["hasVaultMatch"] = has_vault_match

    # Upgrade generic single-line text inputs in vault-matched desktop apps to "login-text"
    # ONLY when an auth context signal is present (auth dialog, floating/modal popup,
    # sensitive cap, or detected SSO provider).
    has_auth_signal = bool(auth_dialog or field.get("isSensitive") or is_floating or sso_provider)
    if (
        has_vault_match
        and has_auth_signal
        and field.get("active")
        and field.get("kind") == "text"
        and field.get("confidence") == "generic"
        and not is_editor
        and not is_chat
        and not is_terminal
        and not is_multiline
    ):
        field["kind"] = "login-text"
        field["confidence"] = "vault-match"
        info["field"] = field

    prompt = should_prompt(info, mode)
    clean_field = {
        "active": bool(field.get("active")),
        "kind": str(field.get("kind") or "none"),
        "confidence": str(field.get("confidence") or "none"),
        "multiline": is_multiline,
        "label": str(field.get("label") or ""),
        "rect": field.get("rect"),
    }
    return {
        "show": prompt,
        "eligible": bool(info.get("eligible")),
        "isBrowser": bool(info.get("isBrowser")),
        "isTerminal": is_terminal,
        "isEditor": is_editor,
        "isChat": is_chat,
        "floating": is_floating,
        "authDialog": auth_dialog,
        "ssoProvider": sso_provider,
        "hasVaultMatch": has_vault_match,
        "address": str(info.get("address") or ""),
        "appClass": app_class,
        "title": str(info.get("title") or ""),
        "monitor": int(info.get("monitor") or 0),
        "rect": info.get("rect"),
        "field": clean_field,
    }


def signature_for(payload: dict) -> tuple:
    # When hidden, ignore title/label churn so browser tab switches or chat unread counts
    # don't wake Quickshell; still emit on address/appClass change to clear dismiss/handoff.
    if not payload.get("show"):
        return (
            False,
            payload.get("address"),
            payload.get("appClass"),
        )
    field = payload.get("field") or {}
    return (
        True,
        payload.get("address"),
        payload.get("appClass"),
        payload.get("title"),
        payload.get("ssoProvider"),
        field.get("kind"),
        field.get("confidence"),
        field.get("label"),
    )


class EmitController:
    """Suppress brief same-window show->hide->show flaps while hiding immediately on window switch."""

    def __init__(self, hide_grace_sec: float = 0.35) -> None:
        self.hide_grace_sec = max(0.0, hide_grace_sec)
        self._last_sig: tuple | None = None
        self._last_shown: bool = False
        self._last_shown_addr: str = ""
        self._pending_hide_payload: dict | None = None
        self._pending_hide_until: float = 0.0

    def process(self, payload: dict, now: float) -> dict | None:
        show = bool(payload.get("show"))
        addr = str(payload.get("address") or "")

        if show:
            # Show (or stay shown): cancel any pending hide and emit immediately if changed.
            self._pending_hide_payload = None
            self._pending_hide_until = 0.0
            sig = signature_for(payload)
            if sig != self._last_sig:
                self._last_sig = sig
                self._last_shown = True
                self._last_shown_addr = addr
                return payload
            return None

        # Transitioning to hidden:
        # Hold briefly ONLY when staying on the exact same non-empty window (e.g. Tab
        # moving between Email and Password inputs in Electron/Qt).
        if self._last_shown and addr and addr == self._last_shown_addr and self.hide_grace_sec > 0.0:
            if self._pending_hide_payload is None:
                self._pending_hide_payload = payload
                self._pending_hide_until = now + self.hide_grace_sec
                return None
            self._pending_hide_payload = payload
            if now < self._pending_hide_until:
                return None
            return self._commit_hide(payload)

        # Window switched away, closed, or already hidden: commit immediately.
        return self._commit_hide(payload)

    def flush_due(self, now: float) -> dict | None:
        if self._pending_hide_payload is not None and now >= self._pending_hide_until:
            return self._commit_hide(self._pending_hide_payload)
        return None

    def next_deadline(self) -> float | None:
        if self._pending_hide_payload is not None and self._pending_hide_until > 0.0:
            return self._pending_hide_until
        return None

    def _commit_hide(self, payload: dict) -> dict | None:
        self._pending_hide_payload = None
        self._pending_hide_until = 0.0
        self._last_shown = False
        self._last_shown_addr = ""
        sig = signature_for(payload)
        if sig != self._last_sig:
            self._last_sig = sig
            return payload
        return None


def poll_interval_for(payload: dict | None, base_interval: float, hypr_connected: bool) -> float:
    """Back off polling when Hyprland IPC is live and the active window is ineligible or idle."""
    if not hypr_connected:
        # Without the compositor socket every poll starts hyprctl: keep it slow.
        return max(base_interval, 0.45)
    if not isinstance(payload, dict):
        return base_interval
    if not payload.get("eligible"):
        return max(base_interval, 2.5)
    if payload.get("show"):
        return base_interval
    if (
        payload.get("isEditor")
        or payload.get("isTerminal")
        or (payload.get("isChat") and not payload.get("authDialog"))
    ):
        return max(base_interval, 1.0)
    return base_interval


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Watch non-browser credential & text field focus")
    parser.add_argument("--mode", choices=("smart", "password", "all", "off"), default="smart")
    parser.add_argument("--exclude", default="")
    # Each poll is one request on Hyprland's socket and one D-Bus call, both
    # in-process, so a short interval costs next to nothing and decides how
    # soon the bar appears after a click into a field.
    parser.add_argument("--interval", type=float, default=0.12)
    args = parser.parse_args(argv[1:])

    if args.mode == "off":
        fetch.emit({
            "show": False,
            "eligible": False,
            "ssoProvider": "",
            "address": "",
            "appClass": "",
            "title": "",
            "field": {"active": False, "kind": "none", "confidence": "none", "label": "", "rect": None},
        })
        return 0

    vault_index = VaultIndex()
    atspi_cache = AtspiCache()
    hypr = HyprEventStream()
    hypr.connect_initial()
    emitter = EmitController()

    base_interval = max(0.08, min(2.0, args.interval))
    last_payload: dict | None = None
    last_check = 0.0

    try:
        while True:
            now = time.monotonic()
            if hypr.maybe_reconnect(now):
                last_check = 0.0

            cur_interval = poll_interval_for(last_payload, base_interval, hypr.sock is not None)
            hide_deadline = emitter.next_deadline()
            need_check = (now - last_check) >= cur_interval or (hide_deadline is not None and now >= hide_deadline)

            read_list = [sys.stdin]
            if hypr.sock is not None:
                read_list.append(hypr.sock)

            wait_until = now + (0.05 if need_check else max(0.05, cur_interval - (now - last_check)))
            for deadline in (hide_deadline, hypr.next_reconnect_deadline()):
                if deadline is not None and deadline < wait_until:
                    wait_until = deadline
            timeout = max(0.02, wait_until - now)

            try:
                readable, _, _ = select.select(read_list, [], [], timeout)
            except (OSError, ValueError):
                break

            if sys.stdin in readable:
                try:
                    if os.read(sys.stdin.fileno(), 4096) == b"":
                        break
                except OSError:
                    break

            now = time.monotonic()
            if hypr.sock is not None and hypr.sock in readable:
                cur_addr = str((last_payload or {}).get("address") or "")
                if hypr.drain(cur_addr, now):
                    need_check = True

            if hide_deadline is not None and now >= hide_deadline:
                need_check = True

            if need_check:
                last_check = now
                try:
                    payload = snapshot_payload(args.mode, args.exclude, vault_index, atspi_cache)
                except Exception:
                    # One odd window or a11y hiccup must not end the watcher.
                    atspi_cache.clear()
                    continue
                last_payload = payload
                to_emit = emitter.process(payload, now)
                if to_emit is not None:
                    fetch.emit(to_emit)
    finally:
        hypr.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
