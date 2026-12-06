import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui
import "Model.js" as Model

// Calm footer: 3 essential typographic shortcuts for the current page, replaced
// cleanly by a status toast after an action or error. While a copied secret is
// waiting to be wiped, a quiet countdown sits on the right; clicking it wipes now.
Item {
  id: root

  property var panel: null
  property var pass: null

  readonly property var hints: {
    if (panel.blocked) {
      if (pass.needsSignIn) return [["↵", pass.signingIn ? "cancel" : "sign in"], ["Esc", "close"]]
      if (pass.status === "missing") return [["↵", "copy command"], ["Esc", "close"]]
      if (pass.status === "error") return [["↵", "try again"], ["Esc", "close"]]
      return [["Esc", "close"]]
    }
    if (panel.page === "detail") {
      var item = panel.selectedItem
      var detail = [["↵", panel.canAutofill ? "fill" : "copy"]]
      if (Model.inspectorHasSecret(pass.inspector)) detail.push(["Space", "reveal"])
      if (item && item.hasTotp === true) detail.push(["t", "2FA"])
      detail.push(["p", item && item.pinned === true ? "unpin" : "pin"])
      return detail
    }
    if (panel.page === "generator")
      return panel.canAutofill
        ? [["↵", "fill"], ["r", "new"], ["m", "mode"]]
        : [["↵", "copy"], ["r", "new"], ["m", "mode"]]
    if (panel.page === "create") return [["↵", "next"], ["Ctrl ↵", "save"], ["Ctrl G", "generate"]]
    if (panel.itemCount === 0) return [["Ctrl N", "new login"], ["Esc", panel.query !== "" ? "clear" : "close"]]
    return panel.canAutofill
      ? [["↵", "fill"], ["⇧↵", "login"], ["→", "details"], ["Ctrl P", "pin"]]
      : [["↵", "copy"], ["⇧↵", "user"], ["→", "details"], ["Ctrl P", "pin"]]
  }
  readonly property bool toast: pass.notice !== ""
  readonly property color toastColor: pass.noticeTone === "error" ? panel.urgent : panel.foreground
  readonly property int clipboardSeconds: pass.clipboardSecondsLeft
  // The last value on screen, so the label does not flash "0s" while fading out.
  property int shownClipboardSeconds: 0
  onClipboardSecondsChanged: if (clipboardSeconds > 0) shownClipboardSeconds = clipboardSeconds

  implicitHeight: Style.space(26)

  PanelSeparator {
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    foreground: panel.foreground
    strength: 0.10
  }

  // Quiet typographic hints.
  Row {
    anchors.left: parent.left
    anchors.verticalCenter: parent.verticalCenter
    anchors.verticalCenterOffset: Style.space(3)
    spacing: Style.space(12)
    opacity: root.toast ? 0 : 1
    Behavior on opacity { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }

    Repeater {
      model: root.hints
      Row {
        required property var modelData
        spacing: Style.space(4)

        Text {
          anchors.verticalCenter: parent.verticalCenter
          text: modelData[0]
          textFormat: Text.PlainText
          color: panel.foreground
          opacity: 0.78
          font.family: panel.fontFamily
          font.pixelSize: Style.font.caption
          font.bold: true
        }
        Text {
          anchors.verticalCenter: parent.verticalCenter
          text: modelData[1]
          textFormat: Text.PlainText
          color: panel.dim
          font.family: panel.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }
  }

  // Clipboard auto-clear countdown.
  Item {
    id: clipboardCountdown
    readonly property bool shown: root.clipboardSeconds > 0
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    anchors.verticalCenterOffset: Style.space(3)
    width: shown || opacity > 0 ? countdownRow.implicitWidth : 0
    height: countdownRow.implicitHeight
    opacity: shown ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: Style.duration(clipboardCountdown.shown ? 140 : 100); easing.type: Easing.OutCubic } }

    Row {
      id: countdownRow
      spacing: Style.space(4)

      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: "󱛣"
        textFormat: Text.PlainText
        color: countdownMouse.containsMouse ? panel.foreground : panel.dim
        font.family: panel.fontFamily
        font.pixelSize: Style.font.caption
      }
      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: root.shownClipboardSeconds + "s"
        textFormat: Text.PlainText
        color: countdownMouse.containsMouse ? panel.foreground : panel.dim
        font.family: panel.fontFamily
        font.pixelSize: Style.font.caption
      }
    }

    MouseArea {
      id: countdownMouse
      anchors.fill: parent
      anchors.margins: -Style.space(4)
      hoverEnabled: true
      enabled: clipboardCountdown.shown
      cursorShape: Qt.PointingHandCursor
      onClicked: pass.clearClipboardNow()
    }

    PanelToolTip {
      visible: countdownMouse.containsMouse && clipboardCountdown.shown
      text: "Clipboard clears in " + root.shownClipboardSeconds + "s. Click to clear now"
      fontFamily: panel.fontFamily
    }
  }

  // Toast.
  RowLayout {
    anchors.left: parent.left
    anchors.right: clipboardCountdown.left
    anchors.rightMargin: clipboardCountdown.width > 0 ? Style.spacing.md : 0
    anchors.top: parent.top
    anchors.bottom: parent.bottom
    anchors.topMargin: Style.space(4)
    spacing: Style.spacing.md
    opacity: root.toast ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: Style.duration(140); easing.type: Easing.OutCubic } }

    Text {
      text: pass.noticeTone === "error" ? "󰅚" : pass.noticeTone === "success" ? "󰄬" : "󰋽"
      textFormat: Text.PlainText
      color: root.toastColor
      font.family: panel.fontFamily
      font.pixelSize: Style.font.body
    }
    Text {
      Layout.fillWidth: true
      text: pass.notice
      textFormat: Text.PlainText
      color: root.toastColor
      font.family: panel.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      elide: Text.ElideRight
    }
  }
}
