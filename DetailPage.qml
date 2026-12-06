import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import qs.Commons
import qs.Ui
import "Model.js" as Model

// Item inspector: quick actions, live 2FA and every field, keyboard first. The
// item's icon, title and type line are in the panel header.
//   ↑↓ field · ↵ copy field · Space reveal · c password · u username · t 2FA
//   p or Ctrl+P pin · Ctrl+O website · Esc/← back
FocusScope {
  id: root

  property var panel: null
  property var pass: null

  property int fieldCursor: -1
  property var revealed: ({})

  readonly property var item: panel.selectedItem
  readonly property var inspector: pass.inspector
  // Sections without the primary 2FA field (the 2FA card shows it), plus a flat
  // field list for the keyboard cursor. Each section knows its first flat index.
  readonly property var sections: {
    var out = []
    var offset = 0
    var source = inspector && inspector.sections ? inspector.sections : []
    for (var i = 0; i < source.length; i++) {
      var kept = (source[i].fields || []).filter(function(f) { return f.id !== "totp" })
      if (kept.length === 0) continue
      out.push({ title: String(source[i].title || ""), fields: kept, offset: offset })
      offset += kept.length
    }
    return out
  }
  readonly property var fields: {
    var out = []
    for (var i = 0; i < sections.length; i++) out = out.concat(sections[i].fields)
    return out
  }
  readonly property bool hasPassword: Model.primaryCopyField(item) !== ""
  readonly property bool hasUser: !!item && String(item.username || item.email || "") !== ""
  readonly property bool hasTotp: (!!item && item.hasTotp === true) || (!!inspector && inspector.hasTotp === true)
  readonly property var liveTotp: Model.liveCode(pass.liveCodes, item, pass.now)
  readonly property string totpCode: {
    var codes = pass.totpCodes || {}
    return String(codes.totp || (liveTotp ? liveTotp.code : ""))
  }
  // Weak in the urgent colour, then calmer as it gets stronger; never the accent,
  // which a monochrome theme cannot tell apart from body text.
  function strengthColor(level) {
    if (level <= 0) return panel.urgent
    if (level === 1) return Util.mix(panel.urgent, panel.foreground, 0.5)
    return panel.dim
  }

  readonly property int totpPeriod: liveTotp && liveTotp.period > 0 ? liveTotp.period : 30
  readonly property int totpRemaining: liveTotp ? liveTotp.remaining : Model.totpSecondsRemaining(pass.now, totpPeriod)

  // Reset only for a different item: pinning or using this one replaces the
  // object but must not hide what was revealed or jump the scroll position.
  readonly property string itemIdentity: Model.itemKey(item)
  onItemIdentityChanged: {
    fieldCursor = -1
    revealed = ({})
    scroller.contentY = 0
  }

  function isRevealed(field) {
    return !!field && revealed[field.id] === true
  }

  function toggleReveal(field) {
    if (!field || field.kind !== "secret") return
    var next = {}
    for (var key in revealed) next[key] = revealed[key]
    next[field.id] = !next[field.id]
    revealed = next
  }

  function displayValue(field) {
    if (!field) return ""
    if (field.kind === "totp") {
      var codes = pass.totpCodes || {}
      var code = String(codes[String(field.field || "totp")] || codes.totp || "")
      return code !== "" ? Model.formatCode(code) : "··· ···"
    }
    if (field.kind === "secret" && !isRevealed(field)) return "••••••••••••"
    return String(field.value || "")
  }

  function copyField(field) {
    if (!field || !item) return
    if (field.kind === "totp") {
      var codes = pass.totpCodes || {}
      var code = String(codes[String(field.field || "totp")] || codes.totp || "")
      if (code !== "") pass.copyText(code, "2FA code", true)
      return
    }
    if (field.kind === "passkey") {
      pass.copyText(field.value, "Passkey domain", false)
      return
    }
    var name = String(field.field || "")
    if (name !== "") pass.copyField(item, name, String(field.label || Model.fieldLabel(name)))
    else if (String(field.value || "") !== "") pass.copyText(field.value, String(field.label || "Value"), field.kind === "secret")
  }

  function copyTotp() {
    if (totpCode !== "") pass.copyText(totpCode, "2FA code", true)
    else if (hasTotp) pass.notify("2FA code is still loading", "info")
  }

  function fillField(field) {
    if (!field || !item) return
    if (field.kind === "totp") {
      var codes = pass.totpCodes || {}
      var code = String(codes[String(field.field || "totp")] || codes.totp || "")
      if (code !== "") panel.fillText(code, "2FA code")
      return
    }
    // A passkey signs in through the authenticator; its domain is only worth copying.
    if (field.kind === "passkey") return copyField(field)
    var name = String(field.field || "")
    if (name !== "") panel.fillField(item, name, String(field.label || Model.fieldLabel(name)))
    else if (String(field.value || "") !== "") panel.fillText(field.value, String(field.label || "Value"))
  }

  function fieldRowAt(index) {
    for (var s = sectionRepeater.count - 1; s >= 0; s--) {
      var section = sectionRepeater.itemAt(s)
      if (section && index >= section.offset) return section.rowAt(index - section.offset)
    }
    return null
  }

  function moveField(step) {
    if (fields.length === 0) return
    fieldCursor = Math.max(0, Math.min(fields.length - 1, fieldCursor < 0 ? 0 : fieldCursor + step))
    var row = fieldRowAt(fieldCursor)
    if (!row) return
    var y = row.mapToItem(content, 0, 0).y
    if (y < scroller.contentY) scroller.contentY = Math.max(0, y - Style.space(8))
    else if (y + row.height > scroller.contentY + scroller.height)
      scroller.contentY = Math.min(scroller.contentHeight - scroller.height, y + row.height - scroller.height + Style.space(8))
  }

  Keys.onPressed: function(event) {
    var ctrl = (event.modifiers & Qt.ControlModifier) !== 0
    var handled = true
    if (panel.handleGlobalKey(event)) {
    } else if (event.key === Qt.Key_Escape || event.key === Qt.Key_Left || event.key === Qt.Key_Backspace) {
      panel.back()
    } else if (event.key === Qt.Key_Down || event.text === "j") {
      moveField(1)
    } else if (event.key === Qt.Key_Up || event.text === "k") {
      moveField(-1)
    } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
      if (fieldCursor >= 0) {
        if (panel.canAutofill) fillField(fields[fieldCursor])
        else copyField(fields[fieldCursor])
      } else if (hasPassword) {
        if (panel.canAutofill) panel.fill(item, "password")
        else panel.copy(item, "password")
      }
    } else if (event.key === Qt.Key_Space) {
      if (fieldCursor >= 0) toggleReveal(fields[fieldCursor])
    } else if (ctrl && event.key === Qt.Key_O) {
      panel.openWebsite(item)
    } else if ((ctrl && event.key === Qt.Key_P) || (!ctrl && event.text === "p")) {
      panel.togglePin(item)
    } else if (!ctrl && event.text === "c" && hasPassword) {
      panel.copy(item, "password")
    } else if (!ctrl && event.text === "f" && hasPassword && panel.canAutofill) {
      panel.fill(item, "password")
    } else if (!ctrl && event.text === "u" && hasUser) {
      panel.copy(item, "username")
    } else if (!ctrl && event.text === "t") {
      copyTotp()
    } else {
      handled = false
    }
    event.accepted = handled
  }

  Flickable {
    id: scroller
    anchors.fill: parent
    contentWidth: width
    contentHeight: content.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    WheelHandler {
      acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
      target: null
      onWheel: function(event) { Util.wheelScroll(scroller, event, Style.space(40) * 3) }
    }

    Column {
      id: content
      width: scroller.width
      spacing: Style.space(12)

      // One clear primary action; the rows below copy everything else.
      RowLayout {
        width: parent.width
        visible: root.hasPassword
        spacing: Style.spacing.md

        Button {
          readonly property bool login: root.hasUser && !panel.targetIsTerminal
          Layout.fillWidth: true
          text: panel.canAutofill ? (login ? "Fill login" : "Fill password") : "Copy password"
          iconText: panel.canAutofill ? "󰌋" : "󰆏"
          tooltipText: panel.canAutofill
            ? (login ? "Fill username and password into " + panel.targetLabel : "Fill the password into " + panel.targetLabel)
            : "Copy password (c)"
          selected: true
          bordered: true
          foreground: panel.foreground
          fontFamily: panel.fontFamily
          verticalPadding: Style.space(7)
          onClicked: panel.canAutofill
            ? panel.fill(root.item, login ? "login" : "password")
            : panel.copy(root.item, "password")
        }
        Button {
          visible: panel.canAutofill
          iconText: "󰆏"
          tooltipText: "Copy password (c)"
          bordered: true
          foreground: panel.foreground
          fontFamily: panel.fontFamily
          verticalPadding: Style.space(7)
          onClicked: panel.copy(root.item, "password")
        }
        Button {
          visible: root.hasUser
          iconText: "󰀄"
          tooltipText: "Copy username (u)"
          bordered: true
          foreground: panel.foreground
          fontFamily: panel.fontFamily
          verticalPadding: Style.space(7)
          onClicked: panel.copy(root.item, "username")
        }
      }

      // Live 2FA.
      Rectangle {
        visible: root.hasTotp
        width: parent.width
        implicitHeight: totpRow.implicitHeight + Style.space(18)
        radius: Style.cornerRadius
        color: Qt.rgba(panel.foreground.r, panel.foreground.g, panel.foreground.b, totpMouse.containsMouse ? 0.10 : 0.05)
        border.width: Style.spacing.hairline
        border.color: Qt.rgba(panel.foreground.r, panel.foreground.g, panel.foreground.b, totpMouse.containsMouse ? 0.18 : 0.09)
        Behavior on color { ColorAnimation { duration: Style.duration(100); easing.type: Easing.OutCubic } }

        RowLayout {
          id: totpRow
          anchors.fill: parent
          anchors.leftMargin: Style.space(12)
          anchors.rightMargin: Style.space(12)
          spacing: Style.space(10)

          ColumnLayout {
            Layout.fillWidth: true
            spacing: 0
            Text {
              text: "2FA code"
              textFormat: Text.PlainText
              color: panel.dim
              font.family: panel.fontFamily
              font.pixelSize: Style.font.caption
            }
            Text {
              text: root.totpCode !== "" ? Model.formatCode(root.totpCode) : "··· ···"
              textFormat: Text.PlainText
              color: root.totpRemaining <= 5 && root.totpCode !== "" ? panel.urgent : panel.foreground
              opacity: root.totpCode !== "" ? 1 : 0.45
              font.family: panel.fontFamily
              font.pixelSize: Style.font.display
              font.bold: true
              font.letterSpacing: 2
            }
          }

          TotpRing {
            visible: root.totpCode !== ""
            size: Style.space(26)
            fraction: root.totpPeriod > 0 ? root.totpRemaining / root.totpPeriod : 0
            remaining: root.totpRemaining
            foreground: panel.foreground
            urgent: panel.urgent
          }
          Text {
            visible: root.totpCode !== ""
            text: root.totpRemaining + "s"
            textFormat: Text.PlainText
            color: panel.dim
            font.family: panel.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        MouseArea {
          id: totpMouse
          anchors.fill: parent
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: panel.canAutofill ? panel.fillCode(root.item) : root.copyTotp()
        }
      }

      // Loading.
      Text {
        visible: pass.inspecting && !root.inspector
        text: "Loading item…"
        textFormat: Text.PlainText
        color: panel.dim
        font.family: panel.fontFamily
        font.pixelSize: Style.font.body
        SequentialAnimation on opacity {
          running: pass.inspecting && root.visible && Style.duration(650) > 0
          loops: Animation.Infinite
          NumberAnimation { from: 0.35; to: 1; duration: Style.duration(650); easing.type: Easing.InOutSine }
          NumberAnimation { from: 1; to: 0.35; duration: Style.duration(650); easing.type: Easing.InOutSine }
        }
      }

      // Fields, grouped by section.
      Repeater {
        id: sectionRepeater
        model: root.sections

        Column {
          id: sectionColumn
          required property var modelData
          required property int index
          readonly property int offset: modelData.offset
          readonly property string heading: Model.sectionHeaderFor(root.inspector, index, modelData.title)
          function rowAt(i) { return rowRepeater.itemAt(i) }

          width: content.width
          spacing: Style.space(2)

          PanelSectionHeader {
            width: parent.width
            visible: sectionColumn.heading !== ""
            text: sectionColumn.heading
            leftPadding: Style.space(4)
            bottomPadding: Style.space(2)
            foreground: panel.foreground
            fontFamily: panel.fontFamily
          }

          Repeater {
            id: rowRepeater
            model: sectionColumn.modelData.fields

            CursorSurface {
              id: fieldRow
              required property var modelData
              required property int index
              readonly property int flatIndex: sectionColumn.offset + index
              readonly property bool secret: modelData.kind === "secret"
              readonly property bool passkey: modelData.kind === "passkey"
              readonly property bool multiline: modelData.kind === "note" || (secret && root.isRevealed(modelData))
              // Scored in memory, and only while the password itself is on screen.
              readonly property var strength: secret && root.isRevealed(modelData) && Model.isPasswordField(modelData)
                ? Model.passwordStrength(modelData.value) : null

              width: content.width
              foreground: panel.foreground
              hasCursor: root.fieldCursor === flatIndex
              implicitHeight: fieldContent.implicitHeight + Style.space(12)

              MouseArea {
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onEntered: root.fieldCursor = fieldRow.flatIndex
                onClicked: root.copyField(fieldRow.modelData)
              }

              RowLayout {
                id: fieldContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(6)
                spacing: Style.space(6)

                ColumnLayout {
                  Layout.fillWidth: true
                  spacing: Style.space(1)

                  RowLayout {
                    Layout.fillWidth: true
                    // A label that repeats its section ("Note" under Note) is noise.
                    visible: String(fieldRow.modelData.label || "") !== sectionColumn.modelData.title
                      && String(fieldRow.modelData.label || "") + "s" !== sectionColumn.modelData.title
                    spacing: Style.space(6)

                    Text {
                      Layout.fillWidth: true
                      Layout.maximumWidth: Math.ceil(implicitWidth)
                      text: String(fieldRow.modelData.label || "")
                      textFormat: Text.PlainText
                      color: panel.dim
                      font.family: panel.fontFamily
                      font.pixelSize: Style.font.caption
                      elide: Text.ElideRight
                    }
                    Text {
                      visible: fieldRow.strength !== null && fieldRow.strength.label !== ""
                      text: fieldRow.strength ? "· " + fieldRow.strength.label : ""
                      textFormat: Text.PlainText
                      color: fieldRow.strength ? root.strengthColor(fieldRow.strength.level) : panel.dim
                      font.family: panel.fontFamily
                      font.pixelSize: Style.font.caption
                    }
                    Item { Layout.fillWidth: true }
                  }
                  Text {
                    Layout.fillWidth: true
                    text: root.displayValue(fieldRow.modelData) || "—"
                    textFormat: Text.PlainText
                    color: panel.foreground
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.body
                    wrapMode: fieldRow.multiline ? Text.WrapAnywhere : Text.NoWrap
                    elide: fieldRow.multiline ? Text.ElideNone : Text.ElideRight
                    maximumLineCount: fieldRow.multiline ? 12 : 1
                  }
                }

                Text {
                  visible: fieldRow.passkey
                  Layout.alignment: Qt.AlignVCenter
                  Layout.rightMargin: Style.space(2)
                  text: "󰈷"
                  textFormat: Text.PlainText
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.icon
                }
                PanelActionButton {
                  visible: fieldRow.secret
                  iconText: root.isRevealed(fieldRow.modelData) ? "󰈉" : "󰈈"
                  tooltipText: root.isRevealed(fieldRow.modelData) ? "Hide (Space)" : "Show (Space)"
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                  onClicked: root.toggleReveal(fieldRow.modelData)
                }
                // Shown on the row under the cursor; clicking any row copies it anyway.
                PanelActionButton {
                  opacity: fieldRow.hasCursor ? 1 : 0
                  iconText: "󰆏"
                  tooltipText: "Copy (↵)"
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                  onClicked: root.copyField(fieldRow.modelData)
                }
              }
            }
          }
        }
      }
    }
  }
}
