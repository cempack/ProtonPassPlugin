import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui
import "Model.js" as Model

// Title row: back button on sub-pages, title, quiet status and the actions that
// belong to the current page. On the detail page it carries the item's icon,
// title and type · vault · site line, so the page below starts with actions.
ColumnLayout {
  id: root

  property var panel: null
  property var pass: null

  readonly property bool subPage: panel.page !== "list" && !panel.blocked
  readonly property bool detailPage: subPage && panel.page === "detail" && panel.selectedItem !== null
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
    if (detailPage) return Model.itemMeta(panel.selectedItem)
    if (panel.blocked) return ""
    if (!subPage && panel.canAutofill && panel.targetLabel !== "")
      return "Fills into " + panel.targetLabel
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
      iconSize: Style.font.display
      color: panel.foreground
      Layout.alignment: Qt.AlignVCenter
      Layout.rightMargin: Style.space(4)
    }

    Favicon {
      visible: root.detailPage
      item: root.detailPage ? panel.selectedItem : null
      active: panel.opened && root.detailPage
      size: Style.space(30)
      foreground: panel.foreground
      fontFamily: panel.fontFamily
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
      visible: root.detailPage && Model.primaryUrl(panel.selectedItem) !== ""
      iconText: "󰏌"
      tooltipText: "Open website (Ctrl+O)"
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      onClicked: panel.openWebsite(panel.selectedItem)
    }

    PanelActionButton {
      readonly property bool pinned: !!panel.selectedItem && panel.selectedItem.pinned === true
      visible: !panel.blocked && panel.page === "detail" && panel.selectedItem !== null
      iconText: pinned ? "󰐃" : "󰤱"
      tooltipText: pinned ? "Unpin (Ctrl+P)" : "Pin to the top of the list (Ctrl+P)"
      foreground: panel.foreground
      fontFamily: panel.fontFamily
      onClicked: panel.togglePin(panel.selectedItem)
    }

    PanelActionButton {
      visible: !panel.blocked && panel.page === "list"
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
