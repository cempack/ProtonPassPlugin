import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui

// Quiet type tabs (All, 2FA, Logins, …) and an optional vault selector when
// there is more than one vault. Ctrl+←/→ in the search field cycles the tabs.
ColumnLayout {
  id: root

  property var panel: null
  property var pass: null

  spacing: Style.spacing.md
  visible: pass.items.length > 0 && (panel.chips.length > 1 || panel.vaults.length > 1)

  Dropdown {
    Layout.fillWidth: true
    visible: panel.vaults.length > 1
    showLabel: false
    label: "Vault"
    value: panel.vault
    options: [{ value: "", label: "All vaults" }].concat(panel.vaults.map(function(v) {
      return { value: v.shareId, label: v.name }
    }))
    foreground: panel.foreground
    fontFamily: panel.fontFamily
    onChanged: function(value) {
      panel.setVault(value)
      panel.focusPage()
    }
  }

  Flickable {
    id: strip
    Layout.fillWidth: true
    visible: panel.chips.length > 1
    implicitHeight: chipRow.implicitHeight
    contentWidth: chipRow.implicitWidth
    contentHeight: chipRow.implicitHeight
    flickableDirection: Flickable.HorizontalFlick
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    function revealSelected() {
      for (var i = 0; i < chipRepeater.count; i++) {
        var chip = chipRepeater.itemAt(i)
        if (!chip || chip.key !== panel.filter) continue
        if (chip.x < contentX) contentX = chip.x
        else if (chip.x + chip.width > contentX + width) contentX = chip.x + chip.width - width
      }
    }

    Connections {
      target: panel
      function onFilterChanged() { Qt.callLater(strip.revealSelected) }
    }

    Row {
      id: chipRow
      spacing: Style.spacing.xs

      Repeater {
        id: chipRepeater
        model: panel.chips

        Rectangle {
          id: chip
          required property var modelData
          readonly property string key: modelData.key
          readonly property bool selected: panel.filter === key

          implicitWidth: chipContent.implicitWidth + Style.space(14)
          implicitHeight: chipContent.implicitHeight + Style.space(6)
          radius: Style.cornerRadius
          color: selected
            ? Style.selectedFillFor(panel.foreground, panel.accent)
            : (chipMouse.containsMouse
                ? Style.hoverFillFor(panel.foreground, panel.accent)
                : "transparent")
          border.width: selected ? Style.selectedBorderWidth : 0
          border.color: Style.selectedBorderFor(panel.foreground, panel.accent)

          Behavior on color { ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }

          Row {
            id: chipContent
            anchors.centerIn: parent
            spacing: Style.space(4)

            Text {
              anchors.verticalCenter: parent.verticalCenter
              text: chip.modelData.label
              textFormat: Text.PlainText
              color: chip.selected ? panel.foreground : (chipMouse.containsMouse ? panel.foreground : panel.dim)
              font.family: panel.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: chip.selected
            }
            Text {
              anchors.verticalCenter: parent.verticalCenter
              visible: chip.selected && chip.modelData.count > 0
              text: String(chip.modelData.count)
              textFormat: Text.PlainText
              color: panel.dim
              font.family: panel.fontFamily
              font.pixelSize: Math.max(9, Style.font.caption - 1)
            }
          }

          MouseArea {
            id: chipMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
              panel.setFilter(chip.key)
              panel.focusPage()
            }
          }
        }
      }
    }
  }
}
