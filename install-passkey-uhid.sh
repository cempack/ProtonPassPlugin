#!/usr/bin/env bash
# One-time setup for the Omarchy Proton Pass virtual FIDO2/CTAP2 passkey authenticator.
# Run as your normal user (it will invoke sudo only for the 2 system files + udev reload):
#   bash install-passkey-uhid.sh
set -euo pipefail

TARGET_USER="${SUDO_USER:-$USER}"
if [[ "$TARGET_USER" == "root" || -z "$TARGET_USER" ]]; then
  echo "Run this script as your normal desktop user (not directly as root)." >&2
  exit 1
fi

PLUGIN_DIR="$HOME/.config/omarchy/plugins/io.github.cempack.proton-pass"
DAEMON_SCRIPT="$PLUGIN_DIR/passkey_uhid.py"
if [[ ! -f "$DAEMON_SCRIPT" ]]; then
  echo "Missing $DAEMON_SCRIPT — deploy the plugin first." >&2
  exit 1
fi

echo "==> Configuring kernel uhid module and private udev rules for user '$TARGET_USER'..."
sudo tee /etc/modules-load.d/omarchy-proton-pass-uhid.conf >/dev/null <<'EOF'
uhid
EOF

sudo tee /etc/udev/rules.d/69-omarchy-proton-pass-fido2.rules >/dev/null <<EOF
# Private /dev/uhid and virtual FIDO2 hidraw access for Omarchy Proton Pass passkeys.
KERNEL=="uhid", OWNER="${TARGET_USER}", MODE="0600"
SUBSYSTEM=="hidraw", KERNELS=="0003:1209:0054.*", OWNER="${TARGET_USER}", MODE="0600", ENV{ID_SECURITY_TOKEN}="1", TAG-="uaccess"
EOF

sudo modprobe uhid
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=uhid
sudo udevadm settle

echo "==> Installing systemd user service omarchy-proton-pass-fido2.service..."
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/omarchy-proton-pass-fido2.service" <<EOF
[Unit]
Description=Omarchy Proton Pass Virtual FIDO2/CTAP2 Passkey Authenticator
After=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${DAEMON_SCRIPT}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable omarchy-proton-pass-fido2.service
# Restart rather than start: after a plugin update the running daemon is the old code.
systemctl --user restart omarchy-proton-pass-fido2.service
sleep 1
systemctl --user --no-pager status omarchy-proton-pass-fido2.service || true

if command -v fido2-token >/dev/null 2>&1; then
  echo "==> Detected FIDO2 security keys:"
  fido2-token -L || true
fi
