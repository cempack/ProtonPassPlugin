import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Background service for system-wide non-browser autofill:
//  - Watches non-browser credential fields via field_watch.py (Hyprland + fcitx5 + AT-SPI2).
//  - Renders a native Omarchy floating bar (matching OSD / popup tokens and corner radius)
//    ONLY when a credential field is focused outside a browser.
//  - Offers 1-click Fill / Fill login / Fill 2FA / My email / New alias / Generate password.
//  - After filling a password/login for an item that has 2FA, automatically hands off into
//    a live 6-digit 2FA bar (with countdown TotpRing) for that same window so multi-step
//    logins like Discord's 6-digit auth screen are 1 click away.
Item {
  id: root
  visible: false

  property var shell: null
  property var manifest: null

  property string promptMode: "smart"     // smart | password | all | off
  property string excludedApps: ""
  property var pluginSettings: ({})
  property var cachedItems: []
  property string cachedEmail: ""
  property var activeField: null
  property string dismissedKey: ""

  // Pending async generation/alias targets.
  property var _pendingTarget: null
  property bool _pendingGenerate: false
  property bool _pendingAlias: false

  // Post-password 2FA handoff state (kept only while staying on the same window, max 90 s).
  property var handoffTarget: null
  property var handoffItem: null
  property var _pendingHandoffTarget: null
  property var _pendingHandoffItem: null

  // Virtual FIDO2 / Passkey confirmation request from passkey_uhid.py.
  property var passkeyReq: null
  property int passkeyIdx: 0
  property string passkeyStatusText: ""

  property string flashText: ""
  property string flashTone: "success"    // success | error | info

  // Separate visual reveal flag so PanelWindow maps at opacity 0 first, then
  // animates cleanly on the next frame with zero first-frame pop-in.
  property bool _shownVisual: false

  // Frozen display snapshot so the bar fades out cleanly without mutating mid-exit.
  property bool _dispFlash: false
  property string _dispFlashTone: "success"
  property var _dispItem: null
  property int _dispExtra: 0
  property string _dispPrimary: ""
  property string _dispSecondary: ""
  property string _dispPrimaryBtn: "Fill"
  property string _dispPrimaryKind: "match"  // match | totp | email | alias | generate | open | passkey
  property string _dispSecondaryBtn: ""      // "" | "Email" | "Alias" | "Next"
  property string _dispSecondaryKind: ""     // "" | "item-email" | "alias" | "passkey-next"
  property bool _dispShow2faBtn: false
  property bool _dispBusy: false
  property bool _dispShowTotp: false
  property bool _dispHandoff: false
  property bool _dispPasskey: false
  property bool _dispPasskeyFp: false
  property string _dispTotpCode: ""
  property int _dispTotpRemaining: 0
  property real _dispTotpFraction: 0
  property bool _dispTotpReady: false

  readonly property string currentDismissKey: activeField && activeField.address
    ? String(activeField.address) + ":" + (fieldKind === "password" ? "password" : "field")
    : ""
  readonly property bool busyAction: directPass.creatingAlias || directPass.generating
  readonly property bool showingFlash: flashText !== ""
  readonly property bool passkeyActive: passkeyReq !== null
  readonly property bool handoffActive: handoffItem !== null && handoffTarget !== null
    && (!activeField || !activeField.address || String(activeField.address) === String(handoffTarget.address || ""))
  readonly property bool showingPrompt: !showingFlash
    && (passkeyActive
      || busyAction
      || handoffActive
      || (promptMode !== "off"
        && activeField !== null
        && activeField.show === true
        && currentDismissKey !== dismissedKey))
  readonly property bool pillVisible: showingFlash || showingPrompt

  readonly property string fieldKind: activeField && activeField.field
    ? String(activeField.field.kind || "") : ""
  readonly property string ssoProvider: {
    if (!activeField) return ""
    if (typeof Model.detectSsoProvider === "function")
      return String(Model.detectSsoProvider(activeField) || "")
    return String(activeField.ssoProvider || "")
  }
  readonly property string targetLabel: {
    if (!activeField) return ""
    if (ssoProvider !== "") return ssoProvider
    return Model.targetAppLabel(activeField)
  }

  readonly property var matchedItems: {
    if (!showingPrompt || !activeField || cachedItems.length === 0) return []
    if (typeof Model.detectSsoProvider === "function")
      return Model.matchItemsForApp(cachedItems, activeField, fieldKind)
    return Model.matchItemsForApp(
      cachedItems,
      String(activeField.appClass || ""),
      String(activeField.title || ""),
      fieldKind
    )
  }
  readonly property var matchedItem: matchedItems.length > 0 ? matchedItems[0] : null
  readonly property int extraMatchCount: Math.max(0, matchedItems.length - 1)
  readonly property var directAction: matchedItem
    ? Model.primaryAutofillAction(matchedItem, activeField)
    : null

  // The item whose live 2FA code should be displayed right on the bar (handoff or OTP field).
  readonly property var liveTotpItem: {
    if (handoffActive && handoffItem && handoffItem.hasTotp === true) return handoffItem
    if (showingPrompt && !handoffActive && fieldKind === "otp" && matchedItem && matchedItem.hasTotp === true)
      return matchedItem
    return null
  }
  readonly property bool wantsLiveTotp: liveTotpItem !== null && !showingFlash
  readonly property var currentLiveCode: liveTotpItem
    ? Model.liveCode(directPass.liveCodes, liveTotpItem, directPass.now)
    : null

  onWantsLiveTotpChanged: {
    if (wantsLiveTotp) directPass.startLiveTotp()
    else directPass.stopLiveTotp()
  }

  readonly property color bg: Commons.Color.popups.background
  readonly property color ink: Commons.Color.popups.text
  readonly property color urgent: Commons.Color.urgent
  readonly property color mutedInk: Util.alpha(ink, 0.58)
  readonly property var borderSpec: Border.surfaceSpec(
    "popups",
    "border",
    Commons.Color.popups.border,
    Math.max(1, Style.space(1))
  )

  function syncTotpSnapshot() {
    if (!pillVisible || !_dispShowTotp) return
    var live = currentLiveCode
    if (live && live.code) {
      _dispTotpCode = String(live.code)
      _dispTotpRemaining = Number(live.remaining || 0)
      _dispTotpFraction = Number(live.fraction || 0)
      _dispTotpReady = true
    } else {
      _dispTotpCode = ""
      _dispTotpRemaining = 0
      _dispTotpFraction = 0
      _dispTotpReady = false
    }
  }

  function syncSnapshot() {
    if (!pillVisible) return
    _dispFlash = showingFlash
    _dispFlashTone = flashTone
    _dispBusy = busyAction
    _dispShowTotp = false
    _dispHandoff = false
    _dispPasskey = false
    _dispPasskeyFp = false

    if (showingFlash) {
      _dispItem = null
      _dispExtra = 0
      _dispPrimary = flashText
      _dispSecondary = ""
      _dispPrimaryBtn = ""
      _dispPrimaryKind = "open"
      _dispSecondaryBtn = ""
      _dispSecondaryKind = ""
      _dispShow2faBtn = false
      return
    }
    if (passkeyActive && passkeyReq) {
      var accts = Array.isArray(passkeyReq.accounts) ? passkeyReq.accounts : []
      var idx = accts.length > 0 ? Math.max(0, Math.min(passkeyIdx, accts.length - 1)) : 0
      var acct = accts.length > 0 ? accts[idx] : null
      var hasFp = passkeyReq.hasFingerprint === true
      _dispItem = null
      _dispExtra = 0
      _dispPasskey = true
      _dispPasskeyFp = hasFp
      _dispPrimary = String((acct && (acct.title || acct.rpName)) || passkeyReq.rpName || passkeyReq.rpId || "Passkey")
      if (passkeyStatusText !== "") {
        _dispSecondary = passkeyStatusText
      } else if (acct && acct.userName && String(acct.userName).indexOf("@") > 0) {
        _dispSecondary = String(acct.userName)
      } else {
        _dispSecondary = hasFp ? "Touch finger" : String(passkeyReq.rpId || "Passkey")
      }
      _dispPrimaryBtn = "Use passkey"
      _dispPrimaryKind = "passkey"
      if (accts.length > 1) {
        _dispSecondaryBtn = (idx + 1) + "/" + accts.length
        _dispSecondaryKind = "passkey-next"
      } else {
        _dispSecondaryBtn = ""
        _dispSecondaryKind = ""
      }
      _dispShow2faBtn = false
      return
    }
    if (busyAction) {
      _dispPrimary = directPass.creatingAlias ? "Creating alias…" : "Generating password…"
      _dispSecondary = ""
      _dispPrimaryBtn = ""
      _dispSecondaryBtn = ""
      _dispSecondaryKind = ""
      _dispShow2faBtn = false
      return
    }
    if (handoffActive && handoffItem) {
      _dispItem = handoffItem
      _dispExtra = 0
      _dispPrimary = String(handoffItem.title || "2FA")
      _dispSecondary = ""
      _dispPrimaryBtn = "Fill 2FA"
      _dispPrimaryKind = "totp"
      _dispSecondaryBtn = ""
      _dispSecondaryKind = ""
      _dispShow2faBtn = false
      _dispShowTotp = true
      _dispHandoff = true
      syncTotpSnapshot()
      return
    }

    _dispItem = matchedItem
    _dispExtra = extraMatchCount
    _dispShow2faBtn = false
    if (matchedItem) {
      _dispPrimary = String(matchedItem.title || "Login")
      var emailHint = String(matchedItem.email || matchedItem.aliasEmail || "").trim()
      if (emailHint.indexOf("@") < 1) emailHint = ""
      var isLoginStep = fieldKind === "email" || fieldKind === "login-text"
      var isPasswordStep = fieldKind === "password" || (directAction && directAction.mode === "password")
      _dispShowTotp = fieldKind === "otp" && matchedItem.hasTotp === true
      // Never display raw non-email usernames/IDs (or credentials on single-match
      // password prompts) in the automatic floating bar.
      _dispSecondary = _dispShowTotp ? ""
        : (isPasswordStep ? (extraMatchCount > 0 ? emailHint : "")
          : emailHint)
      _dispPrimaryBtn = _dispShowTotp ? "Fill 2FA"
        : (directAction && directAction.mode === "login" ? "Fill login"
          : (directAction && directAction.mode === "email" ? "Fill email" : "Fill"))
      _dispPrimaryKind = _dispShowTotp ? "totp" : "match"
      if (isLoginStep && directAction && directAction.mode === "login") {
        _dispSecondaryBtn = "Email"
        _dispSecondaryKind = "item-email"
      } else if (isLoginStep) {
        _dispSecondaryBtn = "Alias"
        _dispSecondaryKind = "alias"
      } else {
        _dispSecondaryBtn = ""
        _dispSecondaryKind = ""
      }
      // On login/single-line screens where the matched account has 2FA, expose a
      // direct 1-click 2FA button too (handles jumping straight into Discord's 6-digit screen).
      _dispShow2faBtn = isLoginStep && matchedItem.hasTotp === true
      if (_dispShowTotp) syncTotpSnapshot()
    } else if ((fieldKind === "email" || fieldKind === "login-text") && cachedEmail !== "") {
      _dispPrimary = ssoProvider !== "" ? ssoProvider : "My email"
      _dispSecondary = cachedEmail
      _dispPrimaryBtn = ssoProvider !== "" ? "My email" : "Fill"
      _dispPrimaryKind = "email"
      _dispSecondaryBtn = "Alias"
      _dispSecondaryKind = "alias"
    } else if (fieldKind === "email" || fieldKind === "login-text") {
      _dispPrimary = ssoProvider !== "" ? ssoProvider : "Hide-my-email"
      _dispSecondary = ssoProvider !== "" ? "Hide-my-email" : targetLabel
      _dispPrimaryBtn = "New alias"
      _dispPrimaryKind = "alias"
      _dispSecondaryBtn = ""
      _dispSecondaryKind = ""
    } else if (fieldKind === "password") {
      _dispPrimary = "Password"
      _dispSecondary = targetLabel
      _dispPrimaryBtn = "Generate"
      _dispPrimaryKind = "generate"
      _dispSecondaryBtn = ""
      _dispSecondaryKind = ""
    } else {
      _dispPrimary = fieldKind === "otp" ? "Autofill 2FA" : "Proton Pass"
      _dispSecondary = targetLabel
      _dispPrimaryBtn = ""
      _dispPrimaryKind = "open"
      _dispSecondaryBtn = ""
      _dispSecondaryKind = ""
    }
  }

  onPillVisibleChanged: {
    if (pillVisible) {
      syncSnapshot()
      Qt.callLater(function() {
        if (root.pillVisible) root._shownVisual = true
      })
    } else {
      _shownVisual = false
    }
  }
  onShowingFlashChanged: syncSnapshot()
  onFlashTextChanged: syncSnapshot()
  onMatchedItemChanged: syncSnapshot()
  onDirectActionChanged: syncSnapshot()
  onExtraMatchCountChanged: syncSnapshot()
  onFieldKindChanged: syncSnapshot()
  onSsoProviderChanged: syncSnapshot()
  onTargetLabelChanged: syncSnapshot()
  onBusyActionChanged: syncSnapshot()
  onCachedEmailChanged: syncSnapshot()
  onHandoffActiveChanged: syncSnapshot()
  onHandoffItemChanged: syncSnapshot()
  onPasskeyReqChanged: syncSnapshot()
  onPasskeyIdxChanged: syncSnapshot()
  onPasskeyStatusTextChanged: syncSnapshot()
  onCurrentLiveCodeChanged: syncTotpSnapshot()

  function pluginFile(name) {
    var url = String(Qt.resolvedUrl(name))
    return url.indexOf("file://") === 0 ? decodeURIComponent(url.slice(7)) : url
  }

  function loadSettings(raw) {
    var entry = Model.pluginSettingsFromShellConfig(raw)
    var nextMode = typeof entry.autofillPrompt === "string" ? entry.autofillPrompt : "smart"
    var nextExcluded = typeof entry.excludedApps === "string" ? entry.excludedApps : ""
    pluginSettings = entry
    var changed = nextMode !== promptMode || nextExcluded !== excludedApps
    promptMode = nextMode
    excludedApps = nextExcluded
    if (changed) restartWatcher()
  }

  function loadCache(raw) {
    var parsed = Model.parseCache(raw)
    if (parsed.ok) {
      cachedItems = parsed.items
      cachedEmail = parsed.email || cachedEmail
    }
  }

  function restartWatcher() {
    watcher.stop()
    activeField = null
    if (promptMode === "off") return
    var cmd = ["python3", pluginFile("field_watch.py"), "--mode", promptMode]
    if (excludedApps !== "") cmd.push("--exclude", excludedApps)
    watcher.run(cmd)
  }

  function handleWatcherLine(line) {
    var parsed = Model.parseJson(line)
    if (!parsed || typeof parsed !== "object") return
    var prevAddr = activeField ? String(activeField.address || "") : ""
    var nextAddr = String(parsed.address || "")
    if (nextAddr !== "" && nextAddr !== prevAddr)
      dismissedKey = ""
    // Clear an active 2FA handoff if the user switched to a different window.
    if (handoffTarget && nextAddr !== "" && nextAddr !== String(handoffTarget.address || ""))
      clearHandoff()
    activeField = parsed
  }

  function activateHandoff(target, item) {
    if (!target || !target.eligible || !item || item.hasTotp !== true) return
    handoffTarget = target
    handoffItem = item
    handoffExpiry.restart()
    syncSnapshot()
  }

  function clearHandoff() {
    handoffExpiry.stop()
    handoffTarget = null
    handoffItem = null
    _pendingHandoffTarget = null
    _pendingHandoffItem = null
  }

  function openQuickFill() {
    var targetObj = handoffActive ? handoffTarget : activeField
    var payload = targetObj ? JSON.stringify({ target: targetObj }) : "{}"
    if (root.shell && typeof root.shell.summon === "function") {
      root.shell.summon((root.manifest && root.manifest.id) || "io.github.cempack.proton-pass", payload)
    } else {
      Quickshell.execDetached(["omarchy-shell", "-q", "shell", "summon", "io.github.cempack.proton-pass", payload])
    }
  }

  function sendPasskeyReply(action) {
    if (!passkeyReq) return
    var req = passkeyReq
    var accts = Array.isArray(req.accounts) ? req.accounts : []
    var idx = accts.length > 0 ? Math.max(0, Math.min(passkeyIdx, accts.length - 1)) : 0
    var acct = accts.length > 0 ? accts[idx] : null
    var payload = { id: String(req.id || ""), action: String(action || "cancel") }
    if (action === "approve" && acct && acct.credentialId)
      payload.credentialId = String(acct.credentialId)
    passkeyReq = null
    passkeyIdx = 0
    passkeyStatusText = ""
    if (action === "approve") {
      clearHandoff()
      if (currentDismissKey !== "") dismissedKey = currentDismissKey
      activeField = null
    }
    Quickshell.execDetached(["python3", pluginFile("passkey_uhid.py"), "--reply", JSON.stringify(payload)])
  }

  function runPrimaryAction() {
    if (_dispBusy || _dispFlash) return
    if (_dispPrimaryKind === "passkey") sendPasskeyReply("approve")
    else if (_dispPrimaryKind === "totp") directFillTotp()
    else if (_dispPrimaryKind === "match") directFill()
    else if (_dispPrimaryKind === "email") directFillMyEmail()
    else if (_dispPrimaryKind === "alias") directCreateAndFillAlias()
    else if (_dispPrimaryKind === "generate") directGenerateAndFill()
    else openQuickFill()
  }

  function runSecondaryAction() {
    if (_dispBusy || _dispFlash) return
    if (_dispSecondaryKind === "passkey-next") {
      var accts = passkeyReq && Array.isArray(passkeyReq.accounts) ? passkeyReq.accounts : []
      if (accts.length > 1) passkeyIdx = (passkeyIdx + 1) % accts.length
    } else if (_dispSecondaryKind === "item-email") directFillItemEmail()
    else if (_dispSecondaryKind === "alias") directCreateAndFillAlias()
  }

  function directFillItemEmail() {
    if (!matchedItem || !activeField) return openQuickFill()
    if (directPass.filling) return
    var capturedTarget = activeField
    var chosen = matchedItem
    dismissForWindow()
    directPass.autofillItem(capturedTarget, chosen, "email", { label: "Email", preferEmail: true, waitMs: 60 })
  }

  function directFillTotp() {
    var targetObj = handoffActive ? handoffTarget : activeField
    var itemObj = handoffActive ? handoffItem : matchedItem
    if (!targetObj || !itemObj) return openQuickFill()
    if (directPass.filling) return
    var opts = { label: "2FA code", waitMs: 60 }
    if (currentLiveCode && currentLiveCode.code) opts.value = currentLiveCode.code
    clearHandoff()
    dismissForWindow()
    directPass.autofillItem(targetObj, itemObj, "totp", opts)
  }

  function directFillMyEmail() {
    if (!activeField || cachedEmail === "") return openQuickFill()
    if (directPass.filling) return
    var capturedTarget = activeField
    dismissForWindow()
    directPass.autofillText(capturedTarget, cachedEmail, "Email", false)
  }

  function directCreateAndFillAlias() {
    if (!activeField || directPass.creatingAlias) return
    _pendingTarget = activeField
    _pendingAlias = true
    var prefix = Model.aliasPrefixFor(ssoProvider || activeField.appClass || activeField.title || "omarchy")
    if (!directPass.createAlias(prefix, "")) {
      _pendingAlias = false
      _pendingTarget = null
      flash("error", "Could not create alias")
    }
  }

  function directGenerateAndFill() {
    if (!activeField || directPass.generating) return
    _pendingTarget = activeField
    _pendingGenerate = true
    directPass.generate({ mode: "random", length: 20, uppercase: true, numbers: true, symbols: true })
  }

  function directFill() {
    if (!matchedItem || !activeField || !directAction || directAction.mode === "open") {
      openQuickFill()
      return
    }
    if (directPass.filling) return
    var capturedTarget = activeField
    var chosen = matchedItem
    var mode = directAction.mode
    var label = mode === "login" ? "Login" : mode === "totp" ? "2FA code" : mode === "email" ? "Email" : "Password"
    var opts = { label: label, waitMs: 60 }
    if (directAction.field) opts.field = directAction.field
    // Dismiss the current prompt first, then arm the post-password 2FA handoff.
    dismissForWindow()
    if ((mode === "password" || mode === "login") && chosen.hasTotp === true) {
      _pendingHandoffTarget = capturedTarget
      _pendingHandoffItem = chosen
    }
    if (!directPass.autofillItem(capturedTarget, chosen, mode, opts)) {
      _pendingHandoffTarget = null
      _pendingHandoffItem = null
    }
  }

  function dismissForWindow() {
    if (passkeyActive) {
      sendPasskeyReply("cancel")
      return
    }
    clearHandoff()
    if (currentDismissKey !== "") dismissedKey = currentDismissKey
    activeField = null
  }

  function flash(tone, text, durationMs) {
    flashText = String(text || "").trim()
    flashTone = String(tone || "success")
    if (flashText === "") return
    flashTimer.interval = durationMs || (flashTone === "error" ? 2800 : 1400)
    flashTimer.restart()
  }

  Component.onCompleted: restartWatcher()
  Component.onDestruction: {
    flashTimer.stop()
    handoffExpiry.stop()
    watcherRetry.stop()
    directPass.stopLiveTotp()
    watcher.stop()
  }

  PassService {
    id: directPass
    settings: root.pluginSettings
    backgroundSync: false
    onFilled: function(label) {
      if (root._pendingHandoffItem && root._pendingHandoffTarget) {
        var ht = root._pendingHandoffTarget
        var hi = root._pendingHandoffItem
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
        root.activateHandoff(ht, hi)
      }
    }
    onFillingChanged: {
      if (!filling) Qt.callLater(function() {
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
      })
    }
    onAliasCreated: function(aliasEmail) {
      if (!root._pendingAlias) return
      root._pendingAlias = false
      var captured = root._pendingTarget
      root._pendingTarget = null
      if (captured && captured.eligible) {
        root.dismissForWindow()
        directPass.autofillText(captured, aliasEmail, "Alias", false)
      } else {
        directPass.copyText(aliasEmail, "Alias", false)
        root.flash("success", "Alias copied")
      }
    }
    onAliasFailed: function(msg) {
      if (!root._pendingAlias) return
      root._pendingAlias = false
      root._pendingTarget = null
      root.flash("error", msg || "Could not create alias")
    }
    onCreatingAliasChanged: {
      if (!creatingAlias) Qt.callLater(function() {
        if (root._pendingAlias) {
          root._pendingAlias = false
          root._pendingTarget = null
        }
      })
    }
    onGeneratedChanged: {
      if (!root._pendingGenerate || generated === "") return
      root._pendingGenerate = false
      var pwd = generated
      generated = ""
      var captured = root._pendingTarget
      root._pendingTarget = null
      if (captured && captured.eligible) {
        root.dismissForWindow()
        directPass.autofillText(captured, pwd, "Password", false)
      } else {
        directPass.copyText(pwd, "Password", true)
        root.flash("success", "Password copied")
      }
    }
    onGeneratingChanged: {
      if (!generating) Qt.callLater(function() {
        if (root._pendingGenerate) {
          root._pendingGenerate = false
          root._pendingTarget = null
          if (!root.showingFlash) root.flash("error", directPass.notice || "Could not generate password")
        }
      })
    }
    onNoticeChanged: {
      if (notice !== "" && noticeTone === "error") root.flash("error", notice)
    }
  }

  Connections {
    target: directPass
    ignoreUnknownSignals: true
    function onGenerateFailed(msg) {
      if (!root._pendingGenerate) return
      root._pendingGenerate = false
      root._pendingTarget = null
      root.flash("error", msg || "Could not generate password")
    }
    function onAutofillFailed(msg) {
      root._pendingHandoffTarget = null
      root._pendingHandoffItem = null
      if (msg) root.flash("error", msg)
    }
  }

  Timer {
    id: flashTimer
    onTriggered: root.flashText = ""
  }

  Timer {
    id: handoffExpiry
    interval: 90000
    onTriggered: root.clearHandoff()
  }

  Timer {
    id: watcherRetry
    interval: 2500
    onTriggered: if (root.promptMode !== "off") root.restartWatcher()
  }

  CliJob {
    id: watcher
    timeoutMs: 0
    streamLines: true
    holdStdin: true
    onLine: function(text) { root.handleWatcherLine(text) }
    onFinished: function(result) {
      if (root.promptMode !== "off") watcherRetry.restart()
    }
  }

  FileView {
    path: Quickshell.env("HOME") + "/.config/omarchy/shell.json"
    watchChanges: true
    printErrors: false
    onLoaded: root.loadSettings(text())
    onFileChanged: reload()
  }

  FileView {
    path: Quickshell.env("HOME") + "/.cache/omarchy/proton-pass.json"
    watchChanges: true
    printErrors: false
    onLoaded: root.loadCache(text())
    onFileChanged: reload()
  }

  ShellIpc {
    target: "io.github.cempack.proton-pass.autofill"

    function flash(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      root.flash(parsed.tone || "success", parsed.text || "", Number(parsed.durationMs || 0))
      return "ok"
    }

    function handoffTotp(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      if (parsed.target && parsed.item) root.activateHandoff(parsed.target, parsed.item)
      return "ok"
    }

    function passkeyPrompt(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      root.passkeyIdx = 0
      root.passkeyStatusText = ""
      root.passkeyReq = parsed
      return "ok"
    }

    function passkeyStatus(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      if (root.passkeyReq && (!parsed.id || String(parsed.id) === String(root.passkeyReq.id || "")))
        root.passkeyStatusText = String(parsed.status || "")
      return "ok"
    }

    function passkeyClear(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (parsed && typeof parsed === "object" && parsed.id && root.passkeyReq
          && String(parsed.id) !== String(root.passkeyReq.id || "")) {
        return "ignored"
      }
      root.passkeyReq = null
      root.passkeyIdx = 0
      root.passkeyStatusText = ""
      if (parsed && typeof parsed === "object" && parsed.signed === true) {
        root.clearHandoff()
        if (root.currentDismissKey !== "") root.dismissedKey = root.currentDismissKey
        root.activeField = null
      }
      return "ok"
    }

    function dismiss(): void {
      root.dismissForWindow()
    }
  }

  readonly property var activeScreen: {
    var focused = Hyprland.focusedMonitor
    if (focused && focused.name) {
      for (var i = 0; i < Quickshell.screens.length; i++) {
        if (Quickshell.screens[i].name === focused.name) return Quickshell.screens[i]
      }
    }
    return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null
  }

  // Native Omarchy floating bar at bottom-center (never steals keyboard focus).
  // Uses "omarchy-osd" namespace so Hyprland skips its own layer slide/fade.
  PanelWindow {
    id: pillWindow
    screen: root.activeScreen
    visible: root.pillVisible || pillCard.opacity > 0.005
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "omarchy-osd"
    mask: root.pillVisible && !root._dispFlash ? cardMask : emptyMask

    Region { id: emptyMask }
    Region { id: cardMask; item: pillCard }

    anchors {
      bottom: true
    }
    margins {
      bottom: Style.space(24)
    }

    implicitWidth: Math.min(
      root.activeScreen && root.activeScreen.width > 0
        ? Math.max(Style.space(320), root.activeScreen.width - Style.gapsOut * 4)
        : Style.space(760),
      Style.space(740)
    )
    implicitHeight: Math.max(Style.space(56), pillCard.implicitHeight + Style.space(14))

    BorderSurface {
      id: pillCard
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.bottom: parent.bottom
      anchors.bottomMargin: Style.space(6)
      color: root.bg
      radius: Style.cornerRadius
      borderSpec: root.borderSpec
      leftPadding: Style.space(12)
      rightPadding: Style.space(10)
      topPadding: Style.space(7)
      bottomPadding: Style.space(7)
      clip: true

      implicitWidth: Math.min(
        Math.min(pillWindow.implicitWidth - Style.space(16), Style.space(680)),
        contentLeftInset + contentRow.implicitWidth + contentRightInset
      )
      implicitHeight: contentTopInset + Math.max(Style.space(26), contentRow.implicitHeight) + contentBottomInset

      opacity: root._shownVisual ? 1 : 0
      scale: root._shownVisual ? 1 : 0.97
      transform: Translate {
        y: root._shownVisual ? 0 : Style.space(6)
        Behavior on y {
          NumberAnimation {
            duration: Style.duration(root._shownVisual ? 170 : 110)
            easing.type: Easing.Bezier
            easing.bezierCurve: Style.easeOut
          }
        }
      }
      Behavior on opacity {
        NumberAnimation {
          duration: Style.duration(root._shownVisual ? 170 : 110)
          easing.type: Easing.OutCubic
        }
      }
      Behavior on scale {
        NumberAnimation {
          duration: Style.duration(root._shownVisual ? 170 : 110)
          easing.type: Easing.Bezier
          easing.bezierCurve: Style.easeOut
        }
      }

      MouseArea {
        id: pillHover
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: root._dispFlash || root._dispBusy ? Qt.ArrowCursor : Qt.PointingHandCursor
        onClicked: root.runPrimaryAction()
      }

      RowLayout {
        id: contentRow
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: pillCard.contentLeftInset
        anchors.rightMargin: pillCard.contentRightInset
        spacing: Style.spacing.md

        // Clean mark or matched item favicon.
        Favicon {
          visible: !root._dispFlash && root._dispItem !== null
          Layout.alignment: Qt.AlignVCenter
          Layout.minimumWidth: implicitWidth
          item: root._dispItem
          active: pillWindow.visible && !root._dispFlash
          size: Style.space(22)
          foreground: root.ink
          fontFamily: Style.font.family
        }

        PassIcon {
          visible: !root._dispFlash && root._dispItem === null && !root._dispPasskey
          Layout.alignment: Qt.AlignVCenter
          Layout.minimumWidth: implicitWidth
          iconSize: Style.font.icon
          color: root.ink
        }

        Text {
          visible: !root._dispFlash && root._dispPasskey
          Layout.alignment: Qt.AlignVCenter
          text: root._dispPasskeyFp ? "󰈷" : "󰌋"
          textFormat: Text.PlainText
          color: root.ink
          font.family: Style.font.family
          font.pixelSize: Style.font.icon
        }

        Text {
          visible: root._dispFlash
          Layout.alignment: Qt.AlignVCenter
          text: root._dispFlashTone === "error" ? "󰅚" : "󰄬"
          textFormat: Text.PlainText
          color: root._dispFlashTone === "error" ? root.urgent : root.ink
          font.family: Style.font.family
          font.pixelSize: Style.font.body
        }

        // Primary label + quiet secondary text OR live 6-digit 2FA readout.
        RowLayout {
          Layout.fillWidth: true
          Layout.minimumWidth: Style.space(48)
          Layout.alignment: Qt.AlignVCenter
          spacing: Style.spacing.md

          Text {
            text: root._dispPrimary
            textFormat: Text.PlainText
            color: root.ink
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            font.bold: true
            elide: Text.ElideRight
            Layout.fillWidth: true
            Layout.minimumWidth: Style.space(48)
            Layout.preferredWidth: implicitWidth
            Layout.maximumWidth: Style.space(160)
          }

          Text {
            visible: !root._dispShowTotp && root._dispSecondary !== ""
            text: root._dispSecondary
            textFormat: Text.PlainText
            color: root.mutedInk
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredWidth: implicitWidth
            Layout.maximumWidth: Style.space(120)
          }

          // Live 6-digit 2FA code + countdown ring (for 2FA handoff & OTP fields).
          Row {
            visible: !root._dispFlash && !root._dispBusy && root._dispShowTotp
            Layout.alignment: Qt.AlignVCenter
            Layout.minimumWidth: implicitWidth
            spacing: Style.space(6)

            Text {
              anchors.verticalCenter: parent.verticalCenter
              text: root._dispTotpReady ? Model.formatCode(root._dispTotpCode) : "··· ···"
              textFormat: Text.PlainText
              color: root._dispTotpReady && root._dispTotpRemaining <= 5 ? root.urgent : root.ink
              opacity: root._dispTotpReady ? 1 : 0.45
              font.family: Style.font.family
              font.pixelSize: Style.font.body
              font.bold: true
              font.letterSpacing: 0.8
            }

            TotpRing {
              anchors.verticalCenter: parent.verticalCenter
              visible: root._dispTotpReady
              size: Style.space(14)
              fraction: root._dispTotpReady ? root._dispTotpFraction : 0
              remaining: root._dispTotpReady ? root._dispTotpRemaining : 0
              foreground: root.ink
              urgent: root.urgent
            }
          }
        }

        // Action cluster — never shrinks or clips; text above elides gracefully instead.
        Row {
          visible: !root._dispFlash && !root._dispBusy
          Layout.alignment: Qt.AlignVCenter
          Layout.minimumWidth: implicitWidth
          spacing: Style.spacing.sm

          // Native Omarchy Button for primary 1-click action.
          Button {
            visible: root._dispPrimaryBtn !== ""
            anchors.verticalCenter: parent.verticalCenter
            text: root._dispPrimaryBtn
            selected: true
            bordered: true
            foreground: root.ink
            fontFamily: Style.font.family
            verticalPadding: Style.space(3)
            horizontalPadding: Style.space(10)
            onClicked: root.runPrimaryAction()
          }

          // Optional secondary 1-click button (Email only on login forms, or Hide-my-email Alias).
          Button {
            visible: root._dispSecondaryBtn !== ""
            anchors.verticalCenter: parent.verticalCenter
            text: root._dispSecondaryBtn
            iconText: root._dispSecondaryKind === "alias" ? "󰗹" : ""
            tooltipText: root._dispSecondaryKind === "alias" ? "Create & fill hide-my-email alias"
              : (root._dispSecondaryKind === "passkey-next" ? "Switch passkey account" : "Fill email only")
            bordered: true
            foreground: root.ink
            fontFamily: Style.font.family
            verticalPadding: Style.space(3)
            horizontalPadding: Style.space(8)
            onClicked: root.runSecondaryAction()
          }

          // Direct 1-click 2FA button on login screens whose matched item has 2FA.
          Button {
            visible: root._dispShow2faBtn
            anchors.verticalCenter: parent.verticalCenter
            text: "2FA"
            iconText: "󰦯"
            tooltipText: "Fill 6-digit 2FA code"
            bordered: true
            foreground: root.ink
            fontFamily: Style.font.family
            verticalPadding: Style.space(3)
            horizontalPadding: Style.space(8)
            onClicked: root.directFillTotp()
          }

          // Pick another account (+N badge or search button).
          Button {
            visible: !root._dispHandoff && !root._dispPasskey
            anchors.verticalCenter: parent.verticalCenter
            text: root._dispExtra > 0 ? ("+" + root._dispExtra) : ""
            iconText: root._dispExtra > 0 ? "" : "󰍉"
            tooltipText: "Choose another login"
            bordered: false
            foreground: root.ink
            fontFamily: Style.font.family
            verticalPadding: Style.space(3)
            horizontalPadding: Style.space(6)
            onClicked: root.openQuickFill()
          }

          // Quiet close button.
          PanelActionButton {
            anchors.verticalCenter: parent.verticalCenter
            iconText: "󰅖"
            tooltipText: root._dispPasskey ? "Cancel passkey" : (root._dispHandoff ? "Close 2FA" : "Dismiss for this window")
            foreground: root.mutedInk
            hoverColor: root.ink
            fontFamily: Style.font.family
            onClicked: root.dismissForWindow()
          }
        }
      }
    }
  }
}
