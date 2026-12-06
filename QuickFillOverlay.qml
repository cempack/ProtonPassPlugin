import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Spotlight overlay for autofilling any non-browser text field in Omarchy.
// Matches omarchy.clipboard / omarchy.menu directly: [menu] surface tokens,
// borderless heading search line, native selection highlight and dynamic height.
Item {
  id: root

  property var shell: null
  property var manifest: null
  property bool opened: false

  property string query: ""
  property string debouncedQuery: ""
  property int cursor: 0
  property var target: null
  property bool inspectingTarget: false
  property var _pendingEnter: null
  property var _pendingHandoffTarget: null
  property var _pendingHandoffItem: null
  property bool pendingGenerateFill: false
  property bool pendingAliasFill: false
  property bool heightLive: false
  property bool cardRevealed: false
  property var pluginSettings: ({})

  readonly property color background: Commons.Color.menu.background
  readonly property color foreground: Commons.Color.menu.text
  readonly property color border: Commons.Color.menu.border
  readonly property var borderSpec: Border.surfaceSpec("menu", "border", border, Math.max(1, Style.space(2)))
  readonly property color scrim: Commons.Color.menu.scrim
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent
  readonly property color dim: Util.alpha(foreground, 0.56)
  readonly property string fontFamily: Style.font.menuFamily
  readonly property int cornerRadius: Style.cornerRadius

  readonly property bool canAutofill: !!(target && target.eligible === true)
  readonly property bool isBrowser: !!(target && target.isBrowser === true)
  readonly property bool isTerminal: !!(target && target.isTerminal === true)
  readonly property string targetLabel: {
    if (!canAutofill) return ""
    return Model.targetAppLabel(target)
  }
  readonly property string fieldBadge: target && target.field ? Model.fieldKindLabel(target.field.kind) : ""
  readonly property string contextText: {
    if (isBrowser) return "Copy only"
    if (!canAutofill) return ""
    if (fieldBadge !== "" && targetLabel !== "" && fieldBadge !== targetLabel)
      return targetLabel + " · " + fieldBadge.replace(/ field$/i, "")
    return targetLabel || fieldBadge
  }

  readonly property string fieldKind: target && target.field ? String(target.field.kind || "") : ""
  readonly property bool blocked: pass.needsSignIn || pass.status === "missing"
    || (pass.items.length === 0 && (pass.status === "error" || pass.status === "loading" || pass.status === "idle"))
  readonly property bool searching: debouncedQuery.trim() !== ""
  readonly property var ranked: Model.recentlyUsed(pass.items)
  readonly property var suggested: {
    if (searching || !target) return []
    return Model.applyAppChoice(Model.suggestedItems(ranked, target, 4), ranked, pass.appChoices, target)
  }
  readonly property var quickActions: Model.quickActionsFor(pass.email, canAutofill, debouncedQuery, fieldKind)
  readonly property var pinned: searching ? [] : Model.pinnedItems(ranked)
  // Suggested stays first so Enter still fills the match for the focused app.
  readonly property var listModel: {
    var base = searching
      ? Model.buildListRows([{ title: "", items: Model.searchItems(ranked, debouncedQuery) }])
      : Model.buildListRows([
          { title: "Suggested", items: suggested },
          { title: "Pinned", items: pinned },
          { title: "Recent", items: ranked }
        ])
    if (quickActions.length === 0) return base
    var rows = []
    var itemRows = []
    var cursorIdx = 0
    // On email/login-text fields with no suggested match or when searching directly for an action,
    // surface Quick actions first; otherwise keep Suggested matches at the top.
    var actionsFirst = ((fieldKind === "email" || fieldKind === "login-text") && suggested.length === 0)
      || (searching && base.items.length === 0)
    function pushActions() {
      rows.push({ kind: "header", title: "Quick actions", count: quickActions.length, key: "h:actions" })
      for (var a = 0; a < quickActions.length; a++) {
        itemRows.push(rows.length)
        rows.push({ kind: "action", action: quickActions[a], key: quickActions[a].id, cursor: cursorIdx++ })
      }
    }
    if (actionsFirst) pushActions()
    var insertedAfterSuggested = false
    for (var i = 0; i < base.rows.length; i++) {
      var r = base.rows[i]
      if (!actionsFirst && !searching && !insertedAfterSuggested && r.kind === "header" && r.title === "Recent") {
        pushActions()
        insertedAfterSuggested = true
      }
      if (r.kind === "item") {
        itemRows.push(rows.length)
        rows.push({ kind: "item", item: r.item, key: r.key, cursor: cursorIdx++, section: r.section })
      } else {
        rows.push(r)
      }
    }
    if (!actionsFirst && !insertedAfterSuggested) pushActions()
    return { rows: rows, items: itemRows }
  }
  readonly property int itemCount: listModel.items.length
  readonly property var cursorRow: {
    if (itemCount === 0) return null
    return listModel.rows[listModel.items[Math.max(0, Math.min(cursor, itemCount - 1))]] || null
  }
  readonly property var cursorItem: cursorRow && cursorRow.kind === "item" ? cursorRow.item : null
  readonly property var cursorAction: cursorRow && cursorRow.kind === "action" ? cursorRow.action : null
  readonly property bool multiVault: Model.vaultsFromItems(pass.items).length > 1

  function open(payloadJson) {
    var payload = Model.parseJson(payloadJson)
    query = ""
    debouncedQuery = ""
    if (filterInput.text !== "") filterInput.text = ""
    searchDebounce.stop()
    cursor = 0
    _pendingEnter = null
    pendingEnterExpiry.stop()
    pendingGenerateFill = false
    pendingAliasFill = false
    pass.clearNotice()

    if (payload && payload.target && typeof payload.target === "object") {
      target = payload.target
      inspectingTarget = false
    } else {
      target = null
      inspectingTarget = true
      pass.inspectTarget()
    }

    opened = true
    heightLive = false
    cardRevealed = false
    pass.ensureFresh()
    Qt.callLater(function() {
      if (!root.opened) return
      filterInput.forceActiveFocus()
      if (overlay.contentRevealed) root.revealCard()
    })
  }

  function revealCard() {
    if (!root.opened) return
    overlay.freezeCardTop()
    cardRevealed = true
    filterInput.forceActiveFocus()
    heightSettle.restart()
  }

  function close() {
    opened = false
    // A password still being generated for this overlay must not outlive it.
    pass.generated = ""
    cardRevealed = false
    heightLive = false
    heightSettle.stop()
    inspectingTarget = false
    _pendingEnter = null
    pendingEnterExpiry.stop()
    pendingGenerateFill = false
    pendingAliasFill = false
    pass.stopLiveTotp()
    searchDebounce.stop()
    query = ""
    debouncedQuery = ""
    if (filterInput.text !== "") filterInput.text = ""
  }

  function dismiss() {
    close()
    if (root.shell && typeof root.shell.hide === "function")
      root.shell.hide((root.manifest && root.manifest.id) || "io.github.cempack.proton-pass")
  }

  // Signed out or pass-cli missing: Quick Fill cannot help, the bar panel can.
  readonly property bool needsPanel: pass.needsSignIn || pass.status === "missing"
  readonly property string blockedMessage: pass.status === "missing" ? "pass-cli is not installed"
    : pass.needsSignIn ? "Sign in to use Quick Fill"
    : (pass.lastError || "Loading your vaults…")

  function openPanel() {
    dismiss()
    Quickshell.execDetached(["omarchy-shell", "-q", "io.github.cempack.proton-pass", "open"])
  }

  function toggle(payloadJson) {
    if (opened) dismiss()
    else open(payloadJson || "{}")
  }

  function setQuery(value) {
    var next = String(value || "")
    if (next !== query) overlay.freezeCardTop()
    _pendingEnter = null
    pendingEnterExpiry.stop()
    query = next
    if (filterInput.text !== next) filterInput.text = next
    cursor = 0
    if (next.trim() === "") {
      searchDebounce.stop()
      debouncedQuery = ""
    } else {
      searchDebounce.restart()
    }
  }

  function commitQuery() {
    var liveText = String(filterInput.text || "")
    if (liveText !== query) query = liveText
    searchDebounce.stop()
    if (debouncedQuery !== query) {
      debouncedQuery = query
      cursor = 0
    }
  }

  function moveCursor(step) {
    if (itemCount === 0) return
    _pendingEnter = null
    pendingEnterExpiry.stop()
    cursor = Math.max(0, Math.min(itemCount - 1, cursor + step))
    var rowIndex = listModel.items[cursor]
    if (rowIndex === undefined) return
    if (cursor === 0) listView.positionViewAtBeginning()
    else listView.positionViewAtIndex(rowIndex, ListView.Contain)
  }

  function rowHint(item) {
    if (!item) return ""
    if (canAutofill) {
      var action = Model.primaryAutofillAction(item, target)
      return "↵ " + action.label
    }
    return Model.primaryCopyField(item) ? "↵ copy" : ""
  }

  // Ctrl+P pins or unpins the selected item; the cursor follows it between
  // sections, so pressing again undoes it.
  function togglePin() {
    if (blocked || !cursorItem) return
    var updated = pass.togglePin(cursorItem)
    if (!updated) return
    var index = Model.cursorIndexOf(listModel, updated)
    if (index < 0) return
    _pendingEnter = null
    pendingEnterExpiry.stop()
    cursor = index
    if (index === 0) listView.positionViewAtBeginning()
    else listView.positionViewAtIndex(listModel.items[index], ListView.Contain)
  }

  function sendPillStatus(tone, text, durationMs) {
    var payload = JSON.stringify({ tone: String(tone || "success"), text: String(text || ""), durationMs: Number(durationMs || 0) })
    Quickshell.execDetached(["omarchy-shell", "-q", "io.github.cempack.proton-pass.autofill", "flash", payload])
  }

  function triggerTotpHandoff(capturedTarget, item) {
    if (!capturedTarget || !capturedTarget.eligible || !item || item.hasTotp !== true || item.hasPasskey === true) return
    var payload = Model.handoffPayload(capturedTarget, item)
    Quickshell.execDetached(["omarchy-shell", "-q", "io.github.cempack.proton-pass.autofill", "handoffTotp", payload])
  }

  function runFill(item, mode, fieldOverride) {
    var chosen = item || cursorItem
    if (!chosen) return
    if (!canAutofill) {
      if (mode === "totp") {
        if (!pass.copyLiveCode(chosen)) pass.notify("2FA code is still loading", "info")
      } else if (mode === "email" || mode === "username") {
        var u = mode === "email"
          ? String(chosen.email || chosen.username || "")
          : String(chosen.username || chosen.email || "")
        if (u !== "") pass.copyText(u, mode === "email" ? "Email" : "Username", false)
      } else if (mode === "field" && fieldOverride) {
        pass.copyField(chosen, fieldOverride, Model.fieldLabel(fieldOverride))
      } else if (Model.primaryCopyField(chosen)) {
        pass.copyField(chosen, "password", "Password")
      }
      return
    }
    var fillMode = String(mode || "password")
    var opts = {}
    if (fieldOverride) opts.field = String(fieldOverride)
    if (fillMode === "totp") {
      if (chosen.hasTotp !== true) return pass.notify("No 2FA on this item", "error")
      var live = pass.liveCodes[Model.itemKey(chosen)]
      if (live && live.code) opts.value = live.code
    }
    var capturedTarget = target
    if (pass.filling) return
    if (Model.wantsTotpHandoff(chosen, fillMode)) {
      _pendingHandoffTarget = capturedTarget
      _pendingHandoffItem = chosen
    } else {
      _pendingHandoffTarget = null
      _pendingHandoffItem = null
    }
    dismiss()
    if (!pass.autofillItem(capturedTarget, chosen, fillMode, opts)) {
      _pendingHandoffTarget = null
      _pendingHandoffItem = null
    }
  }

  function activatePrimary(item) {
    var chosen = item || cursorItem
    if (!chosen) return
    if (canAutofill) {
      var action = Model.primaryAutofillAction(chosen, target)
      if (action.mode !== "open") {
        runFill(chosen, action.mode, action.field || "")
        return
      }
      pass.copyField(chosen, "note", "Note")
      return
    }
    if (Model.canonicalItemType(chosen.itemType) === "alias" && String(chosen.email || "") !== "") {
      pass.copyText(chosen.email, "Alias", false)
    } else if (Model.primaryCopyField(chosen)) {
      pass.copyField(chosen, "password", "Password")
    } else if (chosen.hasTotp === true) {
      if (!pass.copyLiveCode(chosen)) pass.notify("2FA code is still loading", "info")
    }
  }

  function fillMyEmail() {
    var addr = String(pass.email || "").trim()
    if (addr === "") return pass.notify("Account email not loaded yet", "info")
    if (canAutofill) {
      var captured = target
      dismiss()
      pass.autofillText(captured, addr, "Email", false)
    } else {
      pass.copyText(addr, "Email", false)
    }
  }

  function createAndFillAlias() {
    if (pass.creatingAlias || blocked) return
    pendingAliasFill = true
    var prefix = Model.aliasPrefixFor(
      (target && (target.ssoProvider || target.appClass || target.title)) || query.trim() || "omarchy"
    )
    pass.notify("Creating hide-my-email alias…", "info")
    if (!pass.createAlias(prefix, "")) {
      pendingAliasFill = false
      pass.notify("Could not create alias", "error")
    }
  }

  function generateAndFill() {
    if (pass.generating || blocked) return
    pendingGenerateFill = true
    pass.notify("Generating password…", "info")
    pass.generate({ mode: "random", length: 20, uppercase: true, numbers: true, symbols: true })
  }

  function runQuickAction(action) {
    if (!action) return
    if (action.action === "my-email") fillMyEmail()
    else if (action.action === "new-alias") createAndFillAlias()
    else if (action.action === "gen-password") generateAndFill()
  }

  function executeEnter(ctrl, shift, alt) {
    if (blocked) return
    commitQuery()
    if (cursorAction) runQuickAction(cursorAction)
    else if (ctrl) runFill(cursorItem, "totp")
    else if (alt) runFill(cursorItem, fieldKind === "email" ? "email" : "username")
    else if (shift) runFill(cursorItem, isTerminal ? "username" : "login")
    else activatePrimary(cursorItem)
  }

  function submitEnter(ctrl, shift, alt) {
    if (blocked) return
    commitQuery()
    // If the user hit Enter in the first ~30ms right after hotkey summon before
    // inspectTarget() landed, wait briefly so Enter autofills instead of copying.
    if (inspectingTarget && !target) {
      _pendingEnter = { ctrl: !!ctrl, shift: !!shift, alt: !!alt }
      pendingEnterExpiry.restart()
      return
    }
    executeEnter(ctrl, shift, alt)
  }

  onListModelChanged: {
    if (cursor >= itemCount) cursor = Math.max(0, itemCount - 1)
  }

  readonly property bool wantsLiveTotp: opened && !blocked && pass.items.some(function(i) { return i && i.hasTotp === true })
  onWantsLiveTotpChanged: if (wantsLiveTotp) pass.startLiveTotp()

  FileView {
    id: shellConfigFile
    path: Quickshell.env("HOME") + "/.config/omarchy/shell.json"
    watchChanges: true
    printErrors: false
    onLoaded: root.loadPluginSettings(text())
    onFileChanged: reload()
  }

  function loadPluginSettings(raw) {
    pluginSettings = Model.pluginSettingsFromShellConfig(raw)
  }

  PassService {
    id: pass
    settings: root.pluginSettings
    backgroundSync: false
  }

  Connections {
    target: pass
    ignoreUnknownSignals: true
    function onTargetInspected(info) {
      root.inspectingTarget = false
      if (root.opened && !root.target) root.target = info
      if (root._pendingEnter && root.opened) {
        var req = root._pendingEnter
        root._pendingEnter = null
        pendingEnterExpiry.stop()
        root.executeEnter(req.ctrl, req.shift, req.alt)
      }
    }
    function onCopied(label) {
      if (root.opened) {
        root.sendPillStatus("success", label + " copied")
        root.dismiss()
      }
    }
    function onFilled(label) {
      if (root._pendingHandoffItem && root._pendingHandoffTarget) {
        root.triggerTotpHandoff(root._pendingHandoffTarget, root._pendingHandoffItem)
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
      }
    }
    function onAutofillFailed(msg) {
      root._pendingHandoffTarget = null
      root._pendingHandoffItem = null
      if (msg) root.sendPillStatus("error", msg, 2800)
    }
    function onFillingChanged() {
      if (!pass.filling) Qt.callLater(function() {
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
      })
    }
    function onAliasCreated(aliasEmail) {
      if (!root.pendingAliasFill || !root.opened) return
      root.pendingAliasFill = false
      if (root.canAutofill) {
        var captured = root.target
        root.dismiss()
        pass.autofillText(captured, aliasEmail, "Alias", false)
      } else {
        pass.copyText(aliasEmail, "Alias", false)
      }
    }
    function onAliasFailed() {
      root.pendingAliasFill = false
    }
    function onCreatingAliasChanged() {
      if (!pass.creatingAlias) Qt.callLater(function() {
        if (root.pendingAliasFill) root.pendingAliasFill = false
      })
    }
    function onGeneratedChanged() {
      if (!root.pendingGenerateFill || !root.opened || pass.generated === "") return
      root.pendingGenerateFill = false
      var pwd = pass.generated
      pass.generated = ""
      if (root.canAutofill) {
        var captured = root.target
        root.dismiss()
        pass.autofillText(captured, pwd, "Generated password", false)
      } else {
        pass.copyText(pwd, "Generated password", true)
      }
    }
    function onGenerateFailed() {
      root.pendingGenerateFill = false
    }
    function onGeneratingChanged() {
      if (!pass.generating) Qt.callLater(function() {
        if (root.pendingGenerateFill) root.pendingGenerateFill = false
      })
    }
  }

  Timer {
    id: searchDebounce
    interval: 75
    onTriggered: {
      root.debouncedQuery = root.query
      root.cursor = 0
    }
  }

  Timer {
    id: pendingEnterExpiry
    interval: 350
    onTriggered: {
      if (!root._pendingEnter || !root.opened) return
      var req = root._pendingEnter
      root._pendingEnter = null
      root.inspectingTarget = false
      root.executeEnter(req.ctrl, req.shift, req.alt)
    }
  }

  Timer {
    id: heightSettle
    interval: 120
    onTriggered: if (root.opened) root.heightLive = true
  }

  // Uses "omarchy-menu" namespace so Hyprland skips compositor layer animations
  // and lets the card reveal crisply in one smooth pass.
  OverlayWindow {
    id: overlay
    shown: root.opened
    WlrLayershell.namespace: "omarchy-menu"

    // Freeze the top edge once revealed or on first search edit so filtering
    // grows/shrinks downward with zero vertical jump of the search line.
    property int cardTop: -1
    readonly property int centeredTop: Math.max(Style.gapsOut * 2, Math.round((height - card.targetHeight) * 0.34))
    readonly property int effectiveCardTop: cardTop >= 0 ? cardTop : centeredTop
    function freezeCardTop() {
      if (shown && height > 1 && cardTop < 0) cardTop = centeredTop
    }
    onShownChanged: if (!shown) cardTop = -1
    onTargetScreenChanged: cardTop = -1
    onContentRevealedChanged: {
      if (contentRevealed && root.opened) Qt.callLater(root.revealCard)
    }

    Rectangle {
      anchors.fill: parent
      color: root.scrim
    }

    MouseArea {
      anchors.fill: parent
      onClicked: root.dismiss()
    }

    BorderSurface {
      id: card
      readonly property int desiredListHeight: {
        if (root.blocked) return Style.space(root.needsPanel ? 116 : 96)
        if (listView.count === 0) return Style.space(92)
        return Math.min(Style.space(320), Math.max(Style.space(92), listView.contentHeight + Style.space(4)))
      }
      readonly property int targetHeight: Math.min(
        Math.max(Style.space(180), overlay.height - Style.gapsOut * 4),
        contentTopInset + contentBottomInset + topBar.implicitHeight + desiredListHeight + footerBar.implicitHeight + Style.spacing.xl * 2 + Style.space(6)
      )

      anchors.horizontalCenter: parent.horizontalCenter
      y: overlay.effectiveCardTop
      width: Math.min(Style.space(460), Math.max(Style.space(320), overlay.width - Style.gapsOut * 4))
      height: Math.min(targetHeight, Math.max(Style.space(180), overlay.height - Style.gapsOut * 2 - overlay.effectiveCardTop))
      color: root.background
      radius: root.cornerRadius
      borderSpec: root.borderSpec
      padding: Style.spacing.panelPadding
      clip: true

      opacity: root.cardRevealed ? 1 : 0
      scale: root.cardRevealed ? 1 : 0.97
      Behavior on opacity { NumberAnimation { duration: Style.duration(150); easing.type: Easing.OutCubic } }
      Behavior on scale { NumberAnimation { duration: Style.duration(150); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
      Behavior on height {
        enabled: root.heightLive
        NumberAnimation { duration: Style.duration(140); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
      }

      MouseArea { anchors.fill: parent }

      Item {
        id: keyCatcher
        anchors.fill: parent

        Keys.onPressed: function(event) {
          var ctrl = (event.modifiers & Qt.ControlModifier) !== 0
          var shift = (event.modifiers & Qt.ShiftModifier) !== 0
          var alt = (event.modifiers & Qt.AltModifier) !== 0
          var handled = true

          if (event.key === Qt.Key_Escape) {
            if (root.query !== "") {
              root.setQuery("")
            } else {
              root.dismiss()
            }
          } else if (Util.editsFilter(event, root.query)) {
            root.setQuery(Util.editedFilter(event, root.query))
          } else if ((ctrl && event.key === Qt.Key_U && !shift && !alt)
                     || (ctrl && event.key === Qt.Key_Backspace)
                     || event.key === Qt.Key_Left
                     || event.key === Qt.Key_Right) {
            // Keep append-only FilterInput calm on empty edit chords & horizontal arrows.
          } else if (event.key === Qt.Key_Down) {
            root.moveCursor(1)
          } else if (event.key === Qt.Key_Up) {
            root.moveCursor(-1)
          } else if (event.key === Qt.Key_PageDown) {
            root.moveCursor(6)
          } else if (event.key === Qt.Key_PageUp) {
            root.moveCursor(-6)
          } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
            // Keep keyboard focus locked on the search input.
            root.moveCursor(event.key === Qt.Key_Backtab || shift ? -1 : 1)
          } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            if (root.blocked && root.needsPanel) root.openPanel()
            else root.submitEnter(ctrl, shift, alt)
          } else if (ctrl && !alt && event.key === Qt.Key_E) {
            root.fillMyEmail()
          } else if (ctrl && !alt && event.key === Qt.Key_A) {
            root.createAndFillAlias()
          } else if (ctrl && !alt && event.key === Qt.Key_G) {
            root.generateAndFill()
          } else if (ctrl && !alt && !shift && event.key === Qt.Key_P) {
            root.togglePin()
          } else if (ctrl && !alt && event.key === Qt.Key_C) {
            if (root.cursorItem) {
              if (Model.canonicalItemType(root.cursorItem.itemType) === "alias" && String(root.cursorItem.email || "") !== "")
                pass.copyText(root.cursorItem.email, "Alias", false)
              else if (Model.primaryCopyField(root.cursorItem))
                pass.copyField(root.cursorItem, "password", "Password")
              else if (root.cursorItem.hasTotp === true)
                pass.copyLiveCode(root.cursorItem)
            }
          } else if (ctrl && !alt && event.key === Qt.Key_R) {
            pass.refresh(true)
          } else {
            handled = false
          }
          event.accepted = handled
        }
      }

      ColumnLayout {
        anchors.fill: parent
        anchors.topMargin: card.contentTopInset
        anchors.rightMargin: card.contentRightInset
        anchors.bottomMargin: card.contentBottomInset
        anchors.leftMargin: card.contentLeftInset
        spacing: Style.spacing.lg

        // Borderless Omarchy menu-style heading search bar.
        RowLayout {
          id: topBar
          Layout.fillWidth: true
          // A nested layout fills height by default and would take the list's room.
          Layout.fillHeight: false
          implicitHeight: Math.max(Style.space(32), Style.font.heading + Style.space(8))
          spacing: Style.spacing.lg

          PassIcon {
            Layout.alignment: Qt.AlignVCenter
            iconSize: Style.font.icon + 2
            color: root.foreground
          }

          Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: !root.blocked

            Text {
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              visible: filterInput.text === "" && !filterInput.preeditText
              text: root.canAutofill
                ? (root.targetLabel !== "" ? "Fill into " + root.targetLabel + "…" : "Search logins…")
                : "Search logins…"
              textFormat: Text.PlainText
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.heading
              elide: Text.ElideRight
            }

            FilterInput {
              id: filterInput
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              keyHandler: keyCatcher
              readOnly: root.blocked
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.heading
              onTextChanged: if (text !== root.query) root.setQuery(text)
            }
          }

          PanelActionButton {
            visible: !root.blocked && root.query !== ""
            Layout.alignment: Qt.AlignVCenter
            iconText: "󰅖"
            tooltipText: "Clear search (Esc)"
            foreground: root.dim
            hoverColor: root.foreground
            fontFamily: root.fontFamily
            onClicked: {
              root.setQuery("")
              filterInput.forceActiveFocus()
            }
          }

          Text {
            visible: root.blocked
            Layout.fillWidth: true
            text: "Proton Pass"
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.heading
            font.bold: true
          }

          Text {
            visible: root.contextText !== ""
            Layout.alignment: Qt.AlignVCenter
            text: root.contextText
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.weight: Font.DemiBold
          }
        }

        PanelSeparator {
          Layout.fillWidth: true
          foreground: root.foreground
          strength: 0.12
        }

        // Blocked state.
        ColumnLayout {
          Layout.fillWidth: true
          Layout.fillHeight: true
          visible: root.blocked
          spacing: Style.spacing.md

          Item { Layout.fillHeight: true }
          Text {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            text: root.blockedMessage
            textFormat: Text.PlainText
            color: root.needsPanel ? root.foreground : root.dim
            wrapMode: Text.WordWrap
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
          }
          Button {
            Layout.alignment: Qt.AlignHCenter
            visible: root.needsPanel
            text: pass.status === "missing" ? "Open the panel" : "Sign in"
            iconText: pass.status === "missing" ? "" : "󰍂"
            selected: true
            bordered: true
            foreground: root.foreground
            fontFamily: root.fontFamily
            onClicked: root.openPanel()
          }
          Item { Layout.fillHeight: true }
        }

        // Results list.
        ListView {
          id: listView
          Layout.fillWidth: true
          Layout.fillHeight: true
          visible: !root.blocked
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          reuseItems: true
          model: root.listModel.rows
          spacing: Style.space(2)
          ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

          WheelHandler {
            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            target: null
            onWheel: function(event) { Util.wheelScroll(listView, event, Style.space(44) * 3) }
          }

          delegate: Loader {
            id: rowLoader
            required property var modelData
            required property int index
            width: listView.width
            sourceComponent: modelData.kind === "header" ? sectionComp
              : (modelData.kind === "action" ? actionComp : itemComp)

            Component {
              id: sectionComp
              Item {
                implicitHeight: secHeader.implicitHeight + Style.space(rowLoader.index === 0 ? 2 : 12)
                PanelSectionHeader {
                  id: secHeader
                  anchors.left: parent.left
                  anchors.leftMargin: Style.space(4)
                  anchors.bottom: parent.bottom
                  anchors.bottomMargin: Style.space(2)
                  text: String(rowLoader.modelData.title || "")
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                }
              }
            }

            Component {
              id: actionComp
              CursorSurface {
                id: actRow
                readonly property var act: rowLoader.modelData.action
                readonly property int cursorIndex: rowLoader.modelData.cursor
                foreground: root.foreground
                accent: root.accent
                hasCursor: root.cursor === cursorIndex
                implicitHeight: Style.space(42)

                MouseArea {
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onEntered: root.cursor = actRow.cursorIndex
                  onClicked: root.runQuickAction(actRow.act)
                }

                RowLayout {
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  anchors.leftMargin: Style.spacing.lg
                  anchors.rightMargin: Style.spacing.lg
                  spacing: Style.spacing.xl

                  Rectangle {
                    Layout.alignment: Qt.AlignVCenter
                    implicitWidth: Style.space(28)
                    implicitHeight: Style.space(28)
                    radius: Style.cornerRadius
                    color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.06)

                    Text {
                      anchors.centerIn: parent
                      text: actRow.act ? actRow.act.glyph : ""
                      textFormat: Text.PlainText
                      color: root.foreground
                      opacity: 0.84
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.body
                    }
                  }

                  ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    spacing: Style.space(1)

                    Text {
                      Layout.fillWidth: true
                      text: actRow.act ? actRow.act.title : ""
                      textFormat: Text.PlainText
                      color: root.foreground
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.body
                      elide: Text.ElideRight
                    }
                    Text {
                      Layout.fillWidth: true
                      text: actRow.act ? actRow.act.subtitle : ""
                      textFormat: Text.PlainText
                      color: root.dim
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                      elide: Text.ElideRight
                    }
                  }

                  Text {
                    visible: actRow.hasCursor && actRow.act && actRow.act.hint !== ""
                    Layout.alignment: Qt.AlignVCenter
                    text: actRow.act ? actRow.act.hint : ""
                    textFormat: Text.PlainText
                    color: root.foreground
                    opacity: 0.85
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.weight: Font.DemiBold
                  }
                }
              }
            }

            Component {
              id: itemComp
              ItemRow {
                readonly property int cursorIndex: rowLoader.modelData.cursor
                item: rowLoader.modelData.item
                active: root.opened
                multiVault: root.multiVault
                pinMark: rowLoader.modelData.section !== "Pinned"
                hasCursor: root.cursor === cursorIndex
                code: item && item.hasTotp ? Model.liveCode(pass.liveCodes, item, pass.now) : null
                hint: root.rowHint(item)
                foreground: root.foreground
                dim: root.dim
                urgent: root.urgent
                accent: root.accent
                fontFamily: root.fontFamily
                onHovered: root.cursor = cursorIndex
                onActivated: root.activatePrimary(item)
                onCodeClicked: root.runFill(item, "totp")
              }
            }
          }

          Text {
            anchors.centerIn: parent
            visible: listView.count === 0
            text: root.searching ? "Nothing matches “" + root.debouncedQuery.trim() + "”" : "No items found"
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
          }
        }

        PanelSeparator {
          Layout.fillWidth: true
          foreground: root.foreground
          strength: 0.10
        }

        // Calm footer hints.
        RowLayout {
          id: footerBar
          Layout.fillWidth: true
          Layout.fillHeight: false
          implicitHeight: Style.space(20)
          spacing: Style.space(12)

          Text {
            visible: pass.notice !== ""
            Layout.fillWidth: true
            text: pass.notice
            textFormat: Text.PlainText
            color: pass.noticeTone === "error" ? root.urgent : root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
            elide: Text.ElideRight
          }

          Row {
            visible: pass.notice === ""
            spacing: Style.space(14)

            Repeater {
              model: root.blocked
                ? (root.needsPanel ? [["↵", pass.needsSignIn ? "sign in" : "open the panel"], ["Esc", "close"]] : [["Esc", "close"]])
                : root.canAutofill
                ? (root.isTerminal
                    ? [["↵", "fill"], ["^E", "email"], ["^A", "alias"], ["^G", "pass"]]
                    : [["↵", "fill"], ["⇧↵", "login"], ["^A", "alias"], ["^E", "email"]])
                : [["↵", "copy"], ["^E", "email"], ["^A", "alias"], ["^G", "pass"]]

              Row {
                required property var modelData
                spacing: Style.space(4)
                Text {
                  text: modelData[0]
                  textFormat: Text.PlainText
                  color: root.foreground
                  opacity: 0.82
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                  font.bold: true
                }
                Text {
                  text: modelData[1]
                  textFormat: Text.PlainText
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
              }
            }
          }
        }
      }
    }
  }
}
