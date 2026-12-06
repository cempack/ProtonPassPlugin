import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// One item in the list: icon, title (with quiet passkey and pin marks), one
// subtitle line and, for 2FA items, the live code without heavy chrome.
CursorSurface {
  id: root

  property var item: null
  property var code: null  // { code, remaining, fraction } from Model.liveCode
  property bool active: true
  property bool multiVault: false
  property color dim: Util.alpha(foreground, 0.58)
  property color urgent: Commons.Color.urgent
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family
  property string hint: ""
  // Mark pinned items outside the Pinned section (search results, Suggested).
  property bool pinMark: false

  readonly property bool totp: item ? item.hasTotp === true : false
  readonly property bool passkey: item ? item.hasPasskey === true : false
  readonly property bool pinned: pinMark && item ? item.pinned === true : false

  signal activated()
  signal hovered()
  signal codeClicked()

  implicitHeight: Math.max(Style.space(44), content.implicitHeight + Style.space(10))

  MouseArea {
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onEntered: root.hovered()
    onClicked: root.activated()
  }

  RowLayout {
    id: content
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    anchors.leftMargin: Style.spacing.lg
    anchors.rightMargin: Style.spacing.lg
    spacing: Style.spacing.xl

    Favicon {
      item: root.item
      active: root.active
      size: Style.space(28)
      foreground: root.foreground
      fontFamily: root.fontFamily
      Layout.alignment: Qt.AlignVCenter
    }

    ColumnLayout {
      Layout.fillWidth: true
      Layout.alignment: Qt.AlignVCenter
      spacing: Style.space(1)

      RowLayout {
        Layout.fillWidth: true
        spacing: Style.space(5)

        Text {
          Layout.fillWidth: true
          Layout.maximumWidth: Math.ceil(implicitWidth)
          text: root.item ? String(root.item.title || "Untitled") : ""
          textFormat: Text.PlainText
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }

        Text {
          visible: root.passkey
          Layout.alignment: Qt.AlignVCenter
          text: "󰈷"
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
        }

        Text {
          visible: root.pinned
          Layout.alignment: Qt.AlignVCenter
          text: "󰐃"
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
        }

        Item { Layout.fillWidth: true }
      }

      Text {
        Layout.fillWidth: true
        visible: text !== ""
        text: root.item ? Model.itemBriefSubtitle(root.item, root.multiVault) : ""
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }

    // Live 2FA code: quiet inline digits + ring, hover highlights click target.
    Item {
      visible: root.totp
      Layout.alignment: Qt.AlignVCenter
      implicitWidth: codeRow.implicitWidth + Style.space(8)
      implicitHeight: codeRow.implicitHeight + Style.space(4)

      Rectangle {
        anchors.fill: parent
        radius: Style.cornerRadius
        color: codeMouse.containsMouse
          ? Style.hoverFillFor(root.foreground, root.accent)
          : "transparent"
        Behavior on color { ColorAnimation { duration: Style.duration(80); easing.type: Easing.OutCubic } }
      }

      Row {
        id: codeRow
        anchors.centerIn: parent
        spacing: Style.space(5)

        Text {
          anchors.verticalCenter: parent.verticalCenter
          text: root.code ? Model.formatCode(root.code.code) : "··· ···"
          textFormat: Text.PlainText
          color: root.code && root.code.remaining <= 5 ? root.urgent : root.foreground
          opacity: root.code ? 0.92 : 0.4
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption + 1
          font.bold: true
          font.letterSpacing: 0.4
        }

        TotpRing {
          anchors.verticalCenter: parent.verticalCenter
          visible: root.code !== null
          size: Style.space(13)
          fraction: root.code ? root.code.fraction : 0
          remaining: root.code ? root.code.remaining : 0
          foreground: root.foreground
          urgent: root.urgent
        }
      }

      MouseArea {
        id: codeMouse
        anchors.fill: parent
        hoverEnabled: true
        enabled: root.code !== null
        cursorShape: Qt.PointingHandCursor
        onEntered: root.hovered()
        onClicked: root.codeClicked()
      }
    }

    Text {
      visible: root.hasCursor && root.hint !== ""
      Layout.alignment: Qt.AlignVCenter
      text: root.hint
      textFormat: Text.PlainText
      color: root.hint.indexOf("fill") >= 0 ? root.foreground : root.dim
      opacity: root.hint.indexOf("fill") >= 0 ? 0.88 : 0.78
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.weight: root.hint.indexOf("fill") >= 0 ? Font.DemiBold : Font.Normal
    }
  }
}
