import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui

// Calm footer: 3 essential typographic shortcuts for the current page, replaced
// cleanly by a status toast after an action or error.
Item {
  id: root

  property var panel: null
  property var pass: null

  readonly property var hints: {
    if (panel.blocked) return [["↵", "continue"], ["Esc", "close"]]
    if (panel.page === "detail")
      return panel.canAutofill
        ? [["↵", "fill"], ["Space", "reveal"], ["c", "copy"]]
        : [["↵", "copy"], ["Space", "reveal"], ["t", "2FA"]]
    if (panel.page === "generator")
      return panel.canAutofill
        ? [["↵", "fill"], ["r", "new"], ["m", "mode"]]
        : [["↵", "copy"], ["r", "new"], ["m", "mode"]]
    if (panel.page === "create") return [["↵", "next"], ["Ctrl ↵", "save"], ["Ctrl G", "generate"]]
    return panel.canAutofill
      ? [["↵", "fill"], ["⇧↵", "login"], ["→", "details"]]
      : [["↵", "copy"], ["⇧↵", "user"], ["→", "details"]]
  }
  readonly property bool toast: pass.notice !== ""
  readonly property color toastColor: pass.noticeTone === "error" ? panel.urgent : panel.foreground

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

  // Toast.
  RowLayout {
    anchors.fill: parent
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
