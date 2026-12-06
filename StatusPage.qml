import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui

// Everything shown instead of the list: loading skeleton, sign-in, missing
// pass-cli and load errors. ↵ runs the primary action.
FocusScope {
  id: root

  property var panel: null
  property var pass: null

  readonly property string kind: pass.needsSignIn ? "signin"
    : pass.status === "missing" ? "missing"
    : pass.status === "error" ? "error"
    : "loading"
  readonly property string installCommand: "omarchy pkg aur add proton-pass-cli"

  function primary() {
    if (kind === "signin") pass.signingIn ? pass.cancelSignIn() : pass.signIn()
    else if (kind === "missing") pass.copyText(installCommand, "Install command")
    else if (kind === "error") pass.refresh(true)
  }

  Keys.onPressed: function(event) {
    var handled = true
    if (panel.handleGlobalKey(event)) {
    } else if (event.key === Qt.Key_Escape) {
      panel.close()
    } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
      primary()
    } else {
      handled = false
    }
    event.accepted = handled
  }

  // Loading skeleton.
  Column {
    anchors.fill: parent
    anchors.topMargin: Style.space(8)
    visible: root.kind === "loading"
    spacing: Style.space(16)

    Repeater {
      model: 7
      Row {
        required property int index
        x: Style.spacing.lg
        spacing: Style.spacing.xl
        opacity: shimmer.value * (1 - index * 0.1)

        Rectangle {
          width: Style.space(28)
          height: Style.space(28)
          radius: Style.cornerRadius
          color: panel.faint
        }
        Column {
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(6)
          Rectangle { width: Style.space(120 + (index * 37) % 80); height: Style.space(9); radius: Math.min(3, Style.cornerRadius); color: panel.faint }
          Rectangle { width: Style.space(80 + (index * 53) % 90); height: Style.space(7); radius: Math.min(3, Style.cornerRadius); color: panel.faint }
        }
      }
    }

    QtObject {
      id: shimmer
      property real value: 1
      SequentialAnimation on value {
        running: root.kind === "loading" && root.visible && Style.duration(700) > 0
        loops: Animation.Infinite
        NumberAnimation { from: 1; to: 0.45; duration: Style.duration(700); easing.type: Easing.InOutSine }
        NumberAnimation { from: 0.45; to: 1; duration: Style.duration(700); easing.type: Easing.InOutSine }
      }
    }
  }

  // Sign-in, missing and error.
  ColumnLayout {
    anchors.centerIn: parent
    width: parent.width - Style.space(24)
    visible: root.kind !== "loading"
    spacing: Style.space(10)

    PassIcon {
      Layout.alignment: Qt.AlignHCenter
      visible: root.kind === "signin"
      iconSize: Style.font.displayLarge + 8
      color: panel.foreground
    }

    Text {
      Layout.alignment: Qt.AlignHCenter
      visible: root.kind !== "signin"
      text: root.kind === "missing" ? "󰏗" : "󰀦"
      textFormat: Text.PlainText
      color: root.kind === "error" ? panel.urgent : panel.foreground
      opacity: root.kind === "error" ? 1 : 0.88
      font.family: panel.fontFamily
      font.pixelSize: Style.font.displayLarge + 8
    }

    Text {
      Layout.fillWidth: true
      horizontalAlignment: Text.AlignHCenter
      text: root.kind === "signin" ? (pass.signingIn ? "Finish in your browser" : "Sign in to Proton Pass")
        : root.kind === "missing" ? "pass-cli is not installed"
        : "Could not load your vaults"
      textFormat: Text.PlainText
      color: panel.foreground
      font.family: panel.fontFamily
      font.pixelSize: Style.font.title + 2
      font.bold: true
      wrapMode: Text.WordWrap
    }

    Text {
      Layout.fillWidth: true
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
      textFormat: Text.PlainText
      text: {
        if (root.kind === "signin") {
          if (pass.signingIn) return "A Proton sign-in page opened in your browser. Approve it there and your items load here."
          if (pass.status === "locked") return "The session is locked. Sign in again to continue."
          if (pass.status === "migration-required") return "The saved session could not be read. Signing in again replaces it."
          return "The panel keeps its own session, separate from any pass-cli login in a terminal."
        }
        if (root.kind === "missing") return "Install the Proton Pass CLI, then reopen this panel."
        return pass.lastError || "Something went wrong talking to pass-cli."
      }
      color: panel.dim
      font.family: panel.fontFamily
      font.pixelSize: Style.font.body
    }

    // Copyable install command.
    Rectangle {
      visible: root.kind === "missing"
      Layout.fillWidth: true
      implicitHeight: command.implicitHeight + Style.space(14)
      radius: Style.cornerRadius
      color: Qt.rgba(panel.foreground.r, panel.foreground.g, panel.foreground.b, commandMouse.containsMouse ? 0.10 : 0.06)
      border.width: Style.spacing.hairline
      border.color: Qt.rgba(panel.foreground.r, panel.foreground.g, panel.foreground.b, commandMouse.containsMouse ? 0.18 : 0.10)
      Behavior on color { ColorAnimation { duration: Style.duration(100); easing.type: Easing.OutCubic } }
      Text {
        id: command
        anchors.centerIn: parent
        width: Math.min(implicitWidth, parent.width - Style.space(16))
        text: root.installCommand + "  󰆏"
        textFormat: Text.PlainText
        color: panel.foreground
        font.family: "monospace"
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
      MouseArea {
        id: commandMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.primary()
      }
    }

    Text {
      Layout.fillWidth: true
      horizontalAlignment: Text.AlignHCenter
      visible: root.kind === "signin" && !pass.signingIn && pass.lastError !== "" && pass.lastError !== pass.statusMessageFor(pass.status, "")
      text: pass.lastError
      textFormat: Text.PlainText
      color: panel.urgent
      wrapMode: Text.WordWrap
      font.family: panel.fontFamily
      font.pixelSize: Style.font.caption
    }

    Button {
      Layout.fillWidth: true
      Layout.topMargin: Style.space(4)
      visible: root.kind !== "missing"
      text: root.kind === "signin" ? (pass.signingIn ? "Cancel" : "Sign in") : "Try again"
      iconText: root.kind === "signin" ? (pass.signingIn ? "󰜺" : "󰍂") : "󰑐"
      selected: !pass.signingIn
      bordered: true
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      verticalPadding: Style.space(10)
      onClicked: root.primary()
    }
  }
}
