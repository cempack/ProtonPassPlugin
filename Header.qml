import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui

// Title row: back button on sub-pages, title, quiet status and core actions.
ColumnLayout {
  id: root

  property var panel: null
  property var pass: null

  readonly property bool subPage: panel.page !== "list" && !panel.blocked
  readonly property string title: {
    if (panel.blocked || panel.page === "list") return "Proton Pass"
    if (panel.page === "generator") return "Generator"
    if (panel.page === "create") return "New login"
    return panel.selectedItem ? String(panel.selectedItem.title || "Item") : "Item"
  }
  readonly property string subtitle: {
    if (pass.signingIn) return "Waiting for browser…"
    if (pass.creating) return "Saving…"
    if (pass.refreshing && pass.items.length > 0) return "Syncing…"
    if (!subPage && panel.canAutofill && panel.targetLabel !== "")
      return "Ready for " + panel.targetLabel
    if (!subPage && pass.email !== "") return pass.email
    return ""
  }

  spacing: Style.spacing.lg

  RowLayout {
    id: row
    Layout.fillWidth: true
    spacing: Style.spacing.md

    PanelActionButton {
      visible: root.subPage
      iconText: "󰅁"
      tooltipText: "Back (Esc)"
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      onClicked: panel.back()
    }

    PassIcon {
      visible: !root.subPage
      iconSize: Style.font.icon + 2
      color: panel.foreground
      Layout.alignment: Qt.AlignVCenter
    }

    ColumnLayout {
      Layout.fillWidth: true
      spacing: Style.space(1)

      Text {
        Layout.fillWidth: true
        text: root.title
        textFormat: Text.PlainText
        color: panel.foreground
        font.family: panel.fontFamily
        font.pixelSize: Style.font.title
        font.bold: true
        elide: Text.ElideRight
      }

      Text {
        Layout.fillWidth: true
        visible: text !== ""
        text: root.subtitle
        textFormat: Text.PlainText
        color: panel.dim
        font.family: panel.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }

    PanelActionButton {
      visible: !panel.blocked && panel.page !== "generator"
      iconText: "󰟵"
      tooltipText: "Password generator (Ctrl+G)"
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      onClicked: panel.openGenerator()
    }

    PanelActionButton {
      visible: !panel.blocked && panel.page === "list"
      iconText: "󰐕"
      tooltipText: "New login (Ctrl+N)"
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      onClicked: panel.openCreate("")
    }

    PanelActionButton {
      id: syncButton
      visible: !panel.blocked && panel.page === "list"
      enabled: !pass.refreshing
      iconText: "󰑐"
      tooltipText: "Sync now (Ctrl+R)"
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      onClicked: panel.refresh()

      RotationAnimator on rotation {
        running: pass.refreshing && Style.duration(900) > 0
        loops: Animation.Infinite
        from: 0
        to: 360
        duration: Style.duration(900)
        onStopped: syncButton.rotation = 0
      }
    }
  }

  PanelSeparator {
    Layout.fillWidth: true
    foreground: panel.foreground
    strength: 0.10
  }
}
