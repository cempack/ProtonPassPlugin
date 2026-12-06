import QtQuick
import qs.Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "io.github.cempack.proton-pass"

  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false
  // Seconds until a copied secret is wiped from the clipboard; 0 when none is pending.
  readonly property int clipboardSecondsLeft: panelLoader.item ? Number(panelLoader.item.clipboardSecondsLeft || 0) : 0

  function injectPanel() {
    var target = panelLoader.item
    if (!target) return
    if ("bar" in target) target.bar = root.bar
    if ("settings" in target) target.settings = root.settings
    if ("anchorItem" in target) target.anchorItem = button
    if ("hostWidget" in target) target.hostWidget = root
  }

  function open() {
    if (panelLoader.item && panelLoader.item.openFromHotkey) panelLoader.item.openFromHotkey()
    else if (panelLoader.item) panelLoader.item.open()
  }

  function close() {
    if (panelLoader.item) panelLoader.item.close()
  }

  function togglePanel() {
    if (panelLoader.item) panelLoader.item.toggle()
  }

  function closeForPopoutSwitch() {
    if (panelLoader.item) panelLoader.item.closeForPopoutSwitch()
  }

  function refresh() {
    if (panelLoader.item && panelLoader.item.refresh) panelLoader.item.refresh()
  }

  // The floating bar offered to save a password it just generated. The value
  // is handed over in-process from the plugin's service: it never travels over
  // IPC, argv or disk. Only one bar's widget finds it; the rest see nothing.
  function saveGenerated() {
    var shell = root.bar ? root.bar.shell : null
    var service = shell && typeof shell.serviceFor === "function" ? shell.serviceFor(root.moduleName) : null
    var pending = service && typeof service.takePendingSave === "function" ? service.takePendingSave() : null
    var panel = panelLoader.item
    if (!pending || !panel || typeof panel.openCreateWith !== "function") return
    panel.openCreateWith(pending.title, pending.password)
  }

  function quickFill() {
    if (root.bar && root.bar.shell && typeof root.bar.shell.toggle === "function") {
      root.bar.shell.toggle(root.moduleName, "{}")
    } else if (root.bar) {
      root.bar.run("omarchy-shell shell toggle " + root.moduleName)
    }
  }

  // A top or bottom bar gives the widget one icon slot of width and the bar's
  // thickness of height; a left or right bar (root.vertical) swaps the two.
  // BarIconButton sizes itself that way already; pinning the cross axis to
  // root.barSize keeps the slot flush with the bar in both orientations.
  implicitWidth: root.vertical ? Math.max(button.implicitWidth, root.barSize) : button.implicitWidth
  implicitHeight: root.vertical ? button.implicitHeight : Math.max(button.implicitHeight, root.barSize)

  onBarChanged: injectPanel()
  onSettingsChanged: injectPanel()

  Loader {
    id: panelLoader
    active: true
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: {
      root.injectPanel()
      Qt.callLater(root.injectPanel)
    }
  }

  ShellIpc {
    target: "io.github.cempack.proton-pass"

    function refresh(): void { root.broadcast("refresh") }
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.togglePanel() }
    function quickfill(): void { root.quickFill() }
    function saveGenerated(): void { root.saveGenerated() }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    iconComponent: Component {
      PassIcon {
        iconSize: button.fontSize
        color: button.foreground
      }
    }
    tooltipText: root.clipboardSecondsLeft > 0
      ? "Proton Pass · clipboard clears in " + root.clipboardSecondsLeft + "s"
      : "Proton Pass"
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) root.refresh()
      else if (buttonCode === Qt.MiddleButton) {
        if (root.bar) root.bar.run("proton-pass")
      } else {
        root.togglePanel()
      }
    }
  }
}
