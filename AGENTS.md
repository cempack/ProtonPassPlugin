# Proton Pass plugin: working notes

Omarchy shell plugin (QML + Python). The checkout is developed here and copied to the live install at
`~/.config/omarchy/plugins/io.github.cempack.proton-pass`.

## Verify

```sh
for t in test/*.js; do node "$t" || break; done    # Model.js units + source contracts
python3 -m pytest -q test                          # fetch, autofill, keyring, 2FA feed, passkeys
omarchy plugin validate "$PWD"
omarchy agent look plugin "$PWD"                   # the bar widget only, with its QML errors
```

None of those open the panel, the Quick Fill overlay or the floating bar. `test/harness/run.sh` does, on a
headless sway with a fake vault, so nothing appears on the desktop and no real item is read:

```sh
test/harness/run.sh start
test/harness/run.sh js 'root.widget = root.load("BarWidget.qml", host, {moduleName: "io.github.cempack.proton-pass"}); return 1'
test/harness/run.sh js 'root.widget.settings = {passCliPath: "'$PWD'/test/harness/fake-pass-cli"}; root.widget.togglePanel(); return 1'
test/harness/run.sh shot panel      # then read the PNG it prints
test/harness/run.sh log             # QML warnings; must print "no warnings"
test/harness/run.sh stop
```

`root.load("AutofillService.qml")` and `root.load("QuickFillOverlay.qml")` work the same way;
`root.findWith(object, "functionName")` reaches inner objects (the Panel has `openCreateWith`, each
PassService `refreshPasskeyIndex`, the detail page `toggleReveal`). Run `restart` after every QML edit.
Never trigger a fill from the harness: `autofill.py` would paste into the real focused window.

## Deploy

```sh
rsync -a --exclude .git --exclude test --exclude '.*/' --exclude __pycache__ --exclude AGENTS.md "$PWD/" \
  ~/.config/omarchy/plugins/io.github.cempack.proton-pass/
systemctl --user restart omarchy-proton-pass-fido2.service    # after touching passkey_*.py
omarchy restart shell                                         # after touching any .qml or Model.js
journalctl --user -b --since "-1min" | grep -E "WARN|ERROR" | grep proton-pass   # favicon warnings are normal
```

The running shell keeps compiled QML for the life of its process: after a sync it re-creates the plugin
from the old code, so only `omarchy restart shell` loads an edit. That restart takes the bar and every
shell service down for a few seconds; ask before doing it on someone's live session.

## Layout

- `Model.js` is pure and Qt-free: it has no `.pragma library`, and the node tests evaluate it directly. Put logic there, test it in `test/model-*.js`.
- `PassService.qml` has one instance per surface (bar panel per monitor, Quick Fill overlay, floating bar). They share state only through the metadata cache `~/.cache/omarchy/proton-pass.json`: item list, `lastUsedAt`, pins (`pinned` + `pinChangedAt`, newest toggle wins) and the clipboard-clear deadline (`clipboardClearAt` + `clipboardSetAt`).
- `AutofillService.qml` is the plugin's service. The bar widget reaches it in-process with `bar.shell.serviceFor(moduleName)`; that is how a generated password gets to the new-login form without IPC.
- `passkey_uhid.py` is a systemd user daemon. `--reply` and `--refresh` are client commands handled before the crypto imports.

## Rules that tests enforce

- `import qs.Commons as Commons` and `Commons.Color.*`; `textFormat: Text.PlainText` on every `Text`; every duration through `Style.duration(...)`.
- A binding inside a nested object sees that object and the file's root, not its parent: write `listPage.activePage`, not `activePage`.
- Secrets never reach disk, argv, IPC payloads or logs. Clipboard writes of secrets use `wl-copy --sensitive` with stdout/stderr discarded.
- The floating bar never shows a raw username or a password, and never steals keyboard focus.
- No toast after a successful fill.
- Icon glyphs are Nerd Font `md-` codepoints above U+FFFF; insert them by codepoint rather than retyping them.
