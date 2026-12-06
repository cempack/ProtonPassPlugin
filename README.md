<h1 align="center">Proton Pass for Omarchy</h1>

<p align="center">
  Your vault in the bar. Fill any app, sign in with passkeys, copy live 2FA codes.
</p>

<p align="center">
  <img alt="Omarchy plugin" src="https://img.shields.io/badge/Omarchy-plugin-8D8D8D">
  <img alt="Version 2.2.1" src="https://img.shields.io/badge/version-2.2.1-8D8D8D">
  <img alt="Passkeys" src="https://img.shields.io/badge/passkeys-FIDO2-8D8D8D">
  <img alt="2FA" src="https://img.shields.io/badge/2FA-live%20codes-8D8D8D">
  <img alt="Autofill" src="https://img.shields.io/badge/autofill-every%20app-8D8D8D">
  <img alt="License MIT" src="https://img.shields.io/badge/license-MIT-8D8D8D">
</p>

<p align="center">
  <img alt="The panel" src="screenshots/panel.png" width="270">
  <img alt="An item" src="screenshots/detail.png" width="270">
  <img alt="The generator" src="screenshots/generator.png" width="270">
</p>

## Install

```sh
omarchy pkg aur add proton-pass-cli
omarchy plugin add https://github.com/cempack/ProtonPassPlugin.git --enable
```

Click the shield in the bar, then **Sign in**.

## Quick Fill

<p align="center"><img alt="Quick Fill" src="screenshots/quick-fill.png" width="560"></p>

Search and fill from anywhere. Add a key in `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + P", "Proton Pass Quick Fill", { panel = "io.github.cempack.proton-pass" })
```

## The fill bar

<p align="center"><img alt="The fill bar" src="screenshots/bar.png" width="520"></p>

It appears on login fields outside browsers. Scroll over it to switch account. Browsers are left to the Proton Pass extension.

## Passkeys

```sh
bash ~/.config/omarchy/plugins/io.github.cempack.proton-pass/install-passkey-uhid.sh
```

Touch the fingerprint reader or click **Use passkey** when an app asks. After a plugin update: `systemctl --user restart omarchy-proton-pass-fido2.service`.

## Keys

| | |
| --- | --- |
| `↵` | fill, or copy the password |
| `Shift ↵` | fill username and password |
| `Ctrl ↵` | 2FA code |
| `→` | details |
| `Ctrl P` | pin |
| `Ctrl G` | generator |
| `Ctrl N` | new login |
| `Ctrl R` | sync |

## Settings

`passCliPath` · `cacheMinutes` · `clipboardClearSeconds` · `autofillPrompt` (`smart`, `password`, `all`, `off`) · `excludedApps`, on the plugin's bar entry in `~/.config/omarchy/shell.json`.

## Privacy

- Passwords, 2FA seeds and passkey private keys never touch disk, command lines or logs.
- Only titles, usernames and websites are cached, in `~/.cache/omarchy/proton-pass.json`.
- The plugin keeps its own `pass-cli` session and never touches your terminal's.

MIT. See [LICENSE](LICENSE).
