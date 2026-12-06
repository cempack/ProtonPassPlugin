#!/bin/bash
# Drive the plugin's real QML on a headless sway, without touching the desktop.
#
#   test/harness/run.sh start                 headless sway + a private Quickshell, fake HOME and vault
#   test/harness/run.sh js '<javascript>'     run code in the harness (`root`, `host` in scope), print its result
#   test/harness/run.sh ipc <method> [json]   call the floating bar's IPC (passkeyPrompt, passkeyStatus, ...)
#   test/harness/run.sh shot <name>           screenshot the headless output to $PP_HARNESS_DIR/<name>.png
#   test/harness/run.sh log                   QML warnings so far
#   test/harness/run.sh restart               fresh Quickshell (QML is cached per process, so after every edit)
#   test/harness/run.sh stop
#
# Example:
#   run.sh js 'root.widget = root.load("BarWidget.qml", host, {moduleName: "io.github.cempack.proton-pass"}); return 1'
#   run.sh js 'root.widget.settings = {passCliPath: "'$PWD'/test/harness/fake-pass-cli"}; root.widget.togglePanel(); return 1'
#   run.sh shot panel
#
# Needs sway, grim and quickshell. Nothing here reads the real vault: HOME is a
# scratch directory with a fake cache, and wl-copy lands on sway's clipboard.
# Do not call fill actions: autofill.py would still paste into the real focused window.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
plugin=$(cd "$here/../.." && pwd)
work=${PP_HARNESS_DIR:-/tmp/proton-pass-harness}
config=$work/config
: "${OMARCHY_PATH:=/usr/share/omarchy}"

harness_pid() {
  local pid
  for pid in $(pgrep -x quickshell); do
    tr '\0' ' ' <"/proc/$pid/cmdline" | grep -qF -- "-p $config" && echo "$pid"
  done
}

start_shell() {
  rm -f "$work/harness.log"
  (env HOME="$work/home" WAYLAND_DISPLAY="$(cat "$work/display")" PP_PLUGIN_DIR="$plugin" OMARCHY_PATH="$OMARCHY_PATH" \
    QT_QPA_PLATFORM=wayland QT_QPA_PLATFORMTHEME= QT_STYLE_OVERRIDE= \
    setsid quickshell -p "$config" --no-color >"$work/harness.log" 2>&1 &)
  for _ in {1..40}; do
    grep -q HARNESS_READY "$work/harness.log" 2>/dev/null && return 0
    sleep 0.25
  done
  echo "harness did not start; see $work/harness.log" >&2
  return 1
}

stop_shell() {
  local pid
  for pid in $(harness_pid); do kill "$pid" 2>/dev/null; done
  sleep 0.5
}

case ${1:-} in
  start)
    mkdir -p "$config" "$work/home/.cache/omarchy" "$work/home/.local/share" "$work/home/.local/state"
    # The real theme, fonts and shell settings; a fake cache and no pass-cli session.
    ln -sfn "$HOME/.config" "$work/home/.config"
    ln -sfn "$HOME/.local/state/omarchy" "$work/home/.local/state/omarchy"
    [[ -d $HOME/.local/share/fonts ]] && ln -sfn "$HOME/.local/share/fonts" "$work/home/.local/share/fonts"
    python3 "$here/fake-cache.py" "$work/home/.cache/omarchy/proton-pass.json"
    for entry in "$OMARCHY_PATH"/shell/*; do
      [[ $(basename "$entry") == shell.qml ]] || ln -sfn "$entry" "$config/$(basename "$entry")"
    done
    cp "$here/shell.qml" "$config/shell.qml"
    printf '%s\n' 'output HEADLESS-1 resolution 1100x760 position 0,0' 'default_border none' \
      "exec sh -c 'echo \$WAYLAND_DISPLAY > $work/display'" >"$work/sway.conf"
    rm -f "$work/display"
    (env -u WAYLAND_DISPLAY -u DISPLAY WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman \
      setsid sway -c "$work/sway.conf" >"$work/sway.log" 2>&1 &
      echo $! >"$work/sway.pid")
    for _ in {1..40}; do [[ -s $work/display ]] && break; sleep 0.25; done
    [[ -s $work/display ]] || { echo "sway did not start; see $work/sway.log" >&2; exit 1; }
    start_shell && echo "harness ready in $work"
    ;;
  restart) stop_shell; start_shell && echo "harness restarted" ;;
  js) HOME="$work/home" quickshell ipc --any-display -p "$config" call harness run "${2:?code}" ;;
  ipc) HOME="$work/home" quickshell ipc --any-display -p "$config" call io.github.cempack.proton-pass.autofill "${@:2}" ;;
  shot) WAYLAND_DISPLAY="$(cat "$work/display")" grim "$work/${2:?name}.png" && echo "$work/$2.png" ;;
  log) grep -E "WARN|ERROR" "$work/harness.log" | grep -vE "toplevel-mapping|Favicon" || echo "no warnings" ;;
  stop)
    stop_shell
    [[ -s $work/sway.pid ]] && pkill -P "$(cat "$work/sway.pid")" 2>/dev/null
    [[ -s $work/sway.pid ]] && kill "$(cat "$work/sway.pid")" 2>/dev/null
    echo "stopped"
    ;;
  *) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
