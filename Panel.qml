import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Panel controller: navigation state, the derived list model, actions and the
// keyboard map. Pages (ListPage, DetailPage, GeneratorPage, CreatePage,
// StatusPage) render this state and call back into it.
Panel {
  id: root
  moduleName: "io.github.cempack.proton-pass"
  ipcTarget: "io.github.cempack.proton-pass"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root

  // ── Theme ───────────────────────────────────────────────────────────────────
  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color accent: Commons.Color.accent
  readonly property color dim: Util.alpha(foreground, 0.58)
  readonly property color faint: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.08)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  // ── Navigation ──────────────────────────────────────────────────────────────
  property string page: "list"  // list | detail | generator | create
  property string query: ""
  property string debouncedQuery: ""
  property string filter: "all"
  property string vault: ""
  property int cursor: 0
  property var selectedItem: null
  property bool closeAfterCopy: true
  property string snapshotAppId: ""
  property string snapshotTitle: ""
  property var activeTarget: null
  property string createPassword: ""
  property bool _pendingListAlias: false
  property var _pendingHandoffTarget: null
  property var _pendingHandoffItem: null

  readonly property bool canAutofill: !!(activeTarget && activeTarget.eligible === true)
  readonly property bool targetIsTerminal: !!(activeTarget && activeTarget.isTerminal === true)
  readonly property string targetLabel: {
    if (!canAutofill) return ""
    return Model.targetAppLabel(activeTarget)
  }

  readonly property var toplevel: ToplevelManager.activeToplevel
  readonly property bool blocked: pass.needsSignIn || pass.status === "missing"
    || (pass.items.length === 0 && (pass.status === "error" || pass.status === "loading" || pass.status === "idle"))

  // ── Derived list ────────────────────────────────────────────────────────────
  readonly property var vaults: Model.vaultsFromItems(pass.items)
  readonly property var chips: Model.filterChips(pass.items, vault)
  readonly property var scoped: Model.filterItems(pass.items, filter, vault)
  readonly property var ranked: Model.recentlyUsed(scoped)
  readonly property bool searching: debouncedQuery.trim() !== ""
  readonly property var suggested: {
    if (searching || filter !== "all") return []
    if (activeTarget) return Model.applyAppChoice(Model.suggestedItems(scoped, activeTarget, 4), scoped, pass.appChoices, activeTarget)
    return Model.suggestedItems(scoped, snapshotAppId, snapshotTitle, 4)
  }
  readonly property var pinned: searching ? [] : Model.pinnedItems(scoped)
  // Suggested stays first so Enter still acts on the match for the focused app.
  readonly property var listModel: searching
    ? Model.buildListRows([{ title: "", items: Model.searchItems(ranked, debouncedQuery) }])
    : Model.buildListRows([
        { title: "Suggested", items: suggested },
        { title: "Pinned", items: pinned },
        { title: filter === "all" ? "Recent" : (suggested.length + pinned.length > 0 ? Model.filterLabel(filter) : ""), items: ranked }
      ])
  readonly property int itemCount: listModel.items.length
  readonly property var cursorItem: {
    if (itemCount === 0) return null
    var row = listModel.rows[listModel.items[Math.max(0, Math.min(cursor, itemCount - 1))]]
    return row ? row.item : null
  }

  // ── Opening & closing ───────────────────────────────────────────────────────

  function open() {
    snapshotActiveContext()
    activeTarget = null
    pass.inspectTarget()
    resetList(true)
    root.controller.show()
    pass.ensureFresh()
  }

  function openFromHotkey() {
    open()
    Qt.callLater(function() { if (root.opened) root.setHoverRevealSuppressed(true) })
  }

  function close() {
    root.controller.hide()
    setHoverRevealSuppressed(false)
  }

  function toggle() {
    if (root.opened) close()
    else open()
  }

  function refresh() {
    pass.refresh(true)
  }

  // ── Clipboard countdown (shown by the footer and the bar tooltip) ───────────
  readonly property int clipboardSecondsLeft: pass.clipboardSecondsLeft

  function clearClipboardNow() {
    pass.clearClipboardNow()
  }

  function switchPanel(direction) {
    if (root.bar && typeof root.bar.switchPanelFrom === "function")
      return root.bar.switchPanelFrom(root.barIdentity, direction)
    return false
  }

  function setHoverRevealSuppressed(value) {
    if (root.bar && typeof root.bar.setCenterHoverRevealSuppressed === "function")
      root.bar.setCenterHoverRevealSuppressed(value)
  }

  function snapshotActiveContext() {
    snapshotAppId = toplevel ? String(toplevel.appId || "") : ""
    snapshotTitle = toplevel ? String(toplevel.title || "") : ""
  }

  function resetList(clearQuery) {
    page = "list"
    selectedItem = null
    cursor = 0
    pass.closeInspector()
    if (clearQuery) {
      searchDebounce.stop()
      query = ""
      debouncedQuery = ""
      filter = "all"
      if (listPage) listPage.clearSearch()
    }
    if (listPage) listPage.resetScroll()
  }

  onOpenedChanged: {
    if (opened) {
      focusPage()
    } else {
      pass.stopLiveTotp()
      pass.closeInspector()
      pass.clearNotice()
      resetList(true)
      createPassword = ""
      _pendingListAlias = false
      pass.generated = ""
      createPage.prepare("", "", "")
    }
  }

  // ── List navigation ─────────────────────────────────────────────────────────

  function setQuery(value) {
    query = String(value || "")
    cursor = 0
    if (query.trim() === "") {
      searchDebounce.stop()
      debouncedQuery = ""
    } else {
      searchDebounce.restart()
    }
  }

  function commitQuery() {
    searchDebounce.stop()
    debouncedQuery = query
  }

  function setFilter(key) {
    filter = String(key || "all")
    cursor = 0
    if (listPage) listPage.resetScroll()
  }

  function cycleFilter(step) {
    setFilter(Model.nextFilter(chips, filter, step))
  }

  function setVault(shareId) {
    vault = String(shareId || "")
    if (!Model.filterChips(pass.items, vault).some(function(c) { return c.key === filter })) filter = "all"
    cursor = 0
  }

  function moveCursor(step) {
    if (itemCount === 0) return
    cursor = Math.max(0, Math.min(itemCount - 1, cursor + step))
    if (listPage) listPage.revealCursor()
  }

  onListModelChanged: {
    if (cursor >= itemCount) cursor = Math.max(0, itemCount - 1)
  }

  // ── Actions ─────────────────────────────────────────────────────────────────

  // Pins or unpins an item (Ctrl+P). In the list the cursor follows the item
  // into or out of the Pinned section, so pressing again undoes it.
  function togglePin(item) {
    var target = item || (page === "detail" ? selectedItem : cursorItem)
    if (!target || blocked) return
    var updated = pass.togglePin(target)
    if (!updated || page !== "list") return
    var index = Model.cursorIndexOf(listModel, updated)
    if (index < 0) return
    cursor = index
    if (listPage) listPage.revealCursor()
  }

  function rowHint(item) {
    if (!item) return ""
    if (canAutofill) {
      var action = Model.primaryAutofillAction(item, activeTarget)
      return "↵ " + action.label
    }
    if (Model.canonicalItemType(item.itemType) === "alias" && String(item.email || "") !== "")
      return "↵ copy"
    return Model.primaryCopyField(item) ? "↵ copy" : "↵ open"
  }

  // Enter: autofill when a non-browser target window is ready; otherwise copy
  // the password for logins (or email for aliases) and open details for everything else.
  function activate(item) {
    var target = item || cursorItem
    if (!target) return
    if (canAutofill) {
      var action = Model.primaryAutofillAction(target, activeTarget)
      if (action.mode !== "open") {
        fill(target, action.mode, action.field || "")
        return
      }
      openDetail(target)
      return
    }
    if (Model.canonicalItemType(target.itemType) === "alias" && String(target.email || "") !== "") {
      pass.touchItem(target)
      pass.copyText(target.email, "Alias", false)
      return
    }
    if (Model.primaryCopyField(target)) copy(target, "password")
    else openDetail(target)
  }

  function fillMyEmail() {
    var addr = String(pass.email || "").trim()
    if (addr === "") return pass.notify("Account email not loaded yet", "info")
    if (canAutofill) fillText(addr, "Email")
    else pass.copyText(addr, "Email", false)
  }

  function createAndUseAlias() {
    if (pass.creatingAlias) return
    _pendingListAlias = true
    var prefix = Model.aliasPrefixFor(
      (activeTarget && (activeTarget.ssoProvider || activeTarget.appClass || activeTarget.title)) || query.trim() || "omarchy"
    )
    pass.notify("Creating hide-my-email alias…", "info")
    if (!pass.createAlias(prefix, vault)) {
      _pendingListAlias = false
      pass.notify("Could not create alias", "error")
    }
  }

  function fill(item, mode, fieldOverride) {
    var target = item || cursorItem
    if (!target) return
    if (!canAutofill) {
      if (mode === "totp") copyCode(target)
      else if (mode === "username" || mode === "email") copy(target, "username")
      else if (mode === "field" && fieldOverride) copy(target, fieldOverride)
      else copy(target, "password")
      return
    }
    if (pass.filling) return
    var fillMode = String(mode || "password")
    var opts = {}
    if (fieldOverride) opts.field = String(fieldOverride)
    if (fillMode === "totp") {
      if (target.hasTotp !== true) return pass.notify("No 2FA on this item", "error")
      var live = pass.liveCodes[Model.itemKey(target)]
      if (live && live.code) opts.value = live.code
    }
    var capturedTarget = activeTarget
    if (Model.wantsTotpHandoff(target, fillMode)) {
      _pendingHandoffTarget = capturedTarget
      _pendingHandoffItem = target
    } else {
      _pendingHandoffTarget = null
      _pendingHandoffItem = null
    }
    close()
    if (!pass.autofillItem(capturedTarget, target, fillMode, opts)) {
      _pendingHandoffTarget = null
      _pendingHandoffItem = null
    }
  }

  function fillField(item, field, label) {
    if (!item || !canAutofill) return
    close()
    pass.autofillItem(activeTarget, item, "field", { field: field, label: label })
  }

  function fillCode(item) {
    fill(item, "totp")
  }

  function fillText(value, label) {
    if (!canAutofill) return pass.copyText(value, label, true)
    close()
    pass.autofillText(activeTarget, value, label, false)
  }

  function copy(item, field) {
    if (!item) return
    if (field === "username") {
      var value = String(item.username || item.email || "")
      if (value === "") return pass.notify("No username on this item", "error")
      pass.touchItem(item)
      pass.copyText(value, item.username ? "Username" : "Email", false)
      return
    }
    pass.copyField(item, field, Model.fieldLabel(field))
  }

  function copyCode(item) {
    var target = item || cursorItem
    if (!target) return
    if (target.hasTotp !== true) return pass.notify("No 2FA on this item", "error")
    if (!pass.copyLiveCode(target)) pass.notify("2FA code is still loading", "info")
  }

  function openWebsite(item) {
    var target = item || cursorItem
    var url = Model.primaryUrl(target)
    if (url === "") return pass.notify("No website on this item", "error")
    pass.touchItem(target)
    pass.openUrl(url)
    close()
  }

  function openDetail(item) {
    var target = item || cursorItem
    if (!target) return
    selectedItem = target
    page = "detail"
    pass.touchItem(target)
    pass.inspect(target)
    focusPage()
  }

  function openGenerator() {
    page = "generator"
    if (pass.generated === "") generatorPage.regenerate()
    focusPage()
  }

  function openCreate(password) {
    createPassword = String(password || "")
    page = "create"
    createPage.prepare(query.trim(), createPassword, vault || (vaults.length > 0 ? vaults[0].shareId : ""))
    focusPage()
  }

  // Opens straight on the new-login form for a password the floating bar just
  // generated. The password arrives in memory and leaves with the form: it is
  // dropped when the panel closes, like everything else the form holds.
  function openCreateWith(title, password) {
    open()
    createPassword = ""
    page = "create"
    createPage.prepare(String(title || ""), String(password || ""), vault || (vaults.length > 0 ? vaults[0].shareId : ""))
    focusPage()
  }

  function back() {
    if (page === "list") {
      if (query !== "") {
        setQuery("")
        listPage.clearSearch()
      } else {
        close()
      }
      return
    }
    if (page === "create" && createPassword !== "") {
      page = "generator"
    } else {
      pass.closeInspector()
      selectedItem = null
      page = "list"
    }
    focusPage()
  }

  function focusPage() {
    Qt.callLater(function() {
      if (!root.opened) return
      if (root.blocked) statusPage.forceActiveFocus()
      else if (root.page === "list") listPage.focusSearch()
      else if (root.page === "detail") detailPage.forceActiveFocus()
      else if (root.page === "generator") generatorPage.forceActiveFocus()
      else createPage.focusFirst()
    })
  }

  onBlockedChanged: focusPage()

  // Shared shortcuts for every page except text entry in the create form.
  function handleGlobalKey(event) {
    var ctrl = (event.modifiers & Qt.ControlModifier) !== 0
    if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
      switchPanel((event.modifiers & Qt.ShiftModifier) || event.key === Qt.Key_Backtab ? -1 : 1)
      return true
    }
    if (!ctrl) return false
    if (event.key === Qt.Key_R) { refresh(); return true }
    if (blocked) return false
    if (event.key === Qt.Key_G) { openGenerator(); return true }
    if (event.key === Qt.Key_N) { openCreate(""); return true }
    return false
  }

  Connections {
    target: pass
    ignoreUnknownSignals: true
    function onCopied(label) {
      if (root.closeAfterCopy && root.page === "list") root.close()
    }
    function onFilled(label) {
      if (root._pendingHandoffItem && root._pendingHandoffTarget) {
        var handoffPayload = Model.handoffPayload(root._pendingHandoffTarget, root._pendingHandoffItem)
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
        Quickshell.execDetached(["omarchy-shell", "-q", "io.github.cempack.proton-pass.autofill", "handoffTotp", handoffPayload])
      }
    }
    function onAutofillFailed(msg) {
      root._pendingHandoffTarget = null
      root._pendingHandoffItem = null
      if (msg && !root.opened) {
        var payload = JSON.stringify({ tone: "error", text: String(msg), durationMs: 2800 })
        Quickshell.execDetached(["omarchy-shell", "-q", "io.github.cempack.proton-pass.autofill", "flash", payload])
      }
    }
    function onFillingChanged() {
      if (!pass.filling) Qt.callLater(function() {
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
      })
    }
    function onTargetInspected(target) {
      root.activeTarget = target
    }
    function onAliasCreated(aliasEmail) {
      if (!root._pendingListAlias) return
      root._pendingListAlias = false
      if (root.canAutofill) root.fillText(aliasEmail, "Alias")
      else pass.copyText(aliasEmail, "Alias", false)
    }
    function onAliasFailed() {
      root._pendingListAlias = false
    }
    function onCreatingAliasChanged() {
      if (!pass.creatingAlias) Qt.callLater(function() {
        if (root._pendingListAlias) root._pendingListAlias = false
      })
    }
    function onCreated() {
      root.createPassword = ""
      root.resetList(true)
      root.focusPage()
    }
    function onItemUpdated(item) {
      if (root.selectedItem && item && root.selectedItem.id === item.id && root.selectedItem.shareId === item.shareId)
        root.selectedItem = item
    }
  }

  PassService {
    id: pass
    settings: root.settings
  }

  // Live codes start once a 2FA row is on screen and run until the panel closes.
  readonly property bool wantsLiveTotp: root.opened && root.page === "list" && !root.blocked && listPage.showsTotp
  onWantsLiveTotpChanged: if (wantsLiveTotp) pass.startLiveTotp()

  Timer {
    id: searchDebounce
    interval: 90
    onTriggered: {
      root.debouncedQuery = root.query
      root.cursor = 0
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    focusTarget: listPage
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.cappedContentHeight(Style.space(580))

    Item {
      anchors.fill: parent

      Header {
        id: header
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        panel: root
        pass: pass
      }

      Item {
        id: body
        anchors.top: header.bottom
        anchors.topMargin: Style.space(10)
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: footer.top
        anchors.bottomMargin: Style.space(6)

        StatusPage {
          id: statusPage
          anchors.fill: parent
          readonly property bool activePage: root.blocked
          visible: activePage || opacity > 0.01
          enabled: activePage
          opacity: activePage ? 1 : 0
          Behavior on opacity { NumberAnimation { duration: Style.duration(statusPage.activePage ? 150 : 80); easing.type: Easing.OutCubic } }
          panel: root
          pass: pass
        }

        ListPage {
          id: listPage
          anchors.fill: parent
          readonly property bool activePage: !root.blocked && root.page === "list"
          visible: activePage || opacity > 0.01
          enabled: activePage
          opacity: activePage ? 1 : 0
          Behavior on opacity { NumberAnimation { duration: Style.duration(listPage.activePage ? 150 : 80); easing.type: Easing.OutCubic } }
          panel: root
          pass: pass
        }

        DetailPage {
          id: detailPage
          anchors.fill: parent
          readonly property bool activePage: !root.blocked && root.page === "detail"
          visible: activePage || opacity > 0.01
          enabled: activePage
          opacity: activePage ? 1 : 0
          Behavior on opacity { NumberAnimation { duration: Style.duration(detailPage.activePage ? 150 : 80); easing.type: Easing.OutCubic } }
          panel: root
          pass: pass
        }

        GeneratorPage {
          id: generatorPage
          anchors.fill: parent
          readonly property bool activePage: !root.blocked && root.page === "generator"
          visible: activePage || opacity > 0.01
          enabled: activePage
          opacity: activePage ? 1 : 0
          Behavior on opacity { NumberAnimation { duration: Style.duration(generatorPage.activePage ? 150 : 80); easing.type: Easing.OutCubic } }
          panel: root
          pass: pass
        }

        CreatePage {
          id: createPage
          anchors.fill: parent
          readonly property bool activePage: !root.blocked && root.page === "create"
          visible: activePage || opacity > 0.01
          enabled: activePage
          opacity: activePage ? 1 : 0
          Behavior on opacity { NumberAnimation { duration: Style.duration(createPage.activePage ? 150 : 80); easing.type: Easing.OutCubic } }
          panel: root
          pass: pass
        }
      }

      HintBar {
        id: footer
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        panel: root
        pass: pass
      }
    }
  }
}
