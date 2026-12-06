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
//  - Scrolling over the bar steps through the matched logins (or passkey accounts) in place.
//  - After generating and filling a password, offers for 12 seconds to save it as a new login.
Item {
  id: root
  visible: false

  property var shell: null
  property var manifest: null

  property string promptMode: "smart"     // smart | password | all | off
  property string excludedApps: ""
  property var pluginSettings: ({})
  property var cachedItems: []
  property var cachedChoices: ({})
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
  // True while fprintd-verify is waiting for a finger on the reader.
  property bool passkeyFpWaiting: false

  // Which matched login the bar offers; the mouse wheel steps through them.
  property int matchIdx: 0
  property bool cycled: false
  property real _wheelTravel: 0

  // A password the bar just generated, offered for saving as a new login. It
  // lives in memory only: the bar widget collects it in-process, and it is
  // dropped on dismiss, on timeout and the moment it is handed over.
  property var pendingSave: null            // { title, password }
  property bool _saveAccepted: false
  property string _generatedForSave: ""     // generated password while its fill is in flight
  property string _generatedTitle: ""
  readonly property bool saveOfferActive: pendingSave !== null && !_saveAccepted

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
  property bool _dispSave: false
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
  // The 2FA bar steps aside when the window is back on a login field: the
  // sign-in did not move on to a code, so a 2FA button would be wrong there.
  readonly property bool onLoginField: !!activeField && activeField.show === true
    && (fieldKind === "password" || fieldKind === "email" || fieldKind === "login-text")
  readonly property bool handoffActive: handoffItem !== null && handoffTarget !== null && !onLoginField
    && (!activeField || !activeField.address || String(activeField.address) === String(handoffTarget.address || ""))
  readonly property bool showingPrompt: !showingFlash
    && (passkeyActive
      || busyAction
      || saveOfferActive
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
    return String(Model.detectSsoProvider(activeField) || "")
  }
  readonly property string targetLabel: {
    if (!activeField) return ""
    if (ssoProvider !== "") return ssoProvider
    return Model.targetAppLabel(activeField)
  }

  readonly property var matchedItems: {
    if (!showingPrompt || !activeField || cachedItems.length === 0) return []
    return Model.applyAppChoice(Model.matchItemsForApp(cachedItems, activeField, fieldKind), cachedItems, cachedChoices, activeField)
  }
  // Identity of the current matches: the selection resets only when they change,
  // not on every watcher line that rebuilds the same list.
  readonly property string matchedKeys: matchedItems.map(function(entry) { return Model.itemKey(entry) }).join("|")
  onMatchedKeysChanged: {
    cycled = false
    matchIdx = 0
  }
  readonly property var matchedItem: matchedItems.length > 0
    ? matchedItems[Math.max(0, Math.min(matchIdx, matchedItems.length - 1))] : null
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
    _dispSave = false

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
      var hasFp = passkeyReq.hasFingerprint === true && passkeyFpWaiting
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
    if (saveOfferActive) {
      _dispItem = null
      _dispExtra = 0
      _dispSave = true
      _dispPrimary = "Save to Proton Pass?"
      _dispSecondary = String(pendingSave.title || "")
      _dispPrimaryBtn = "Save"
      _dispPrimaryKind = "save"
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
      var emailHint = String(matchedItem.email || "").trim()
      if (emailHint.indexOf("@") < 1) emailHint = ""
      // Once the wheel has stepped through several matches, say which one this is.
      if (cycled && matchedItems.length > 1) {
        var position = (Math.max(0, Math.min(matchIdx, matchedItems.length - 1)) + 1) + "/" + matchedItems.length
        emailHint = emailHint !== "" ? position + " · " + emailHint : position
      }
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
  onCycledChanged: syncSnapshot()
  onSaveOfferActiveChanged: syncSnapshot()
  onPasskeyFpWaitingChanged: syncSnapshot()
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
  onPasskeyIdxChanged: {
    syncSnapshot()
    sendPasskeySelection()
  }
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
      cachedChoices = parsed.appChoices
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
    if (!target || !target.eligible || !item || item.hasTotp !== true || item.hasPasskey === true) return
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
    passkeyFpWaiting = false
    if (action === "approve") {
      clearHandoff()
      if (currentDismissKey !== "") dismissedKey = currentDismissKey
      activeField = null
    }
    Quickshell.execDetached(["python3", pluginFile("passkey_uhid.py"), "--reply", JSON.stringify(payload)])
  }

  // Mouse wheel over the bar: step through the matched logins, or through the
  // accounts of a passkey request, without opening the overlay.
  function cyclePill(step) {
    if (_dispBusy || _dispFlash) return false
    if (passkeyActive) {
      var accts = passkeyReq && Array.isArray(passkeyReq.accounts) ? passkeyReq.accounts : []
      if (accts.length < 2) return false
      passkeyIdx = (Math.max(0, Math.min(passkeyIdx, accts.length - 1)) + step + accts.length) % accts.length
      return true
    }
    if (saveOfferActive || handoffActive || directPass.filling || matchedItems.length < 2) return false
    cycled = true
    matchIdx = (Math.max(0, Math.min(matchIdx, matchedItems.length - 1)) + step + matchedItems.length) % matchedItems.length
    return true
  }

  // One step per wheel notch; a touchpad's stream of small deltas adds up to one.
  function handlePillWheel(event) {
    var delta = event.angleDelta.y !== 0 ? event.angleDelta.y : event.pixelDelta.y * 4
    if (delta === 0) return
    _wheelTravel += delta
    wheelSettle.restart()
    if (Math.abs(_wheelTravel) < 120) return
    var step = _wheelTravel < 0 ? 1 : -1
    _wheelTravel = 0
    cyclePill(step)
  }

  // ── Post-generate "Save to Proton Pass?" ────────────────────────────────────

  function offerSave(title, password) {
    var value = String(password || "")
    if (value === "") return
    _saveAccepted = false
    pendingSave = { title: String(title || ""), password: value }
    saveOfferTimer.interval = 12000
    saveOfferTimer.restart()
  }

  function dismissSaveOffer() {
    saveOfferTimer.stop()
    _saveAccepted = false
    pendingSave = null
  }

  // Save: ask the bar widget to open the new-login form. Only the request goes
  // over IPC; the widget collects the password in-process via takePendingSave().
  function acceptSaveOffer() {
    if (!pendingSave || _saveAccepted) return
    _saveAccepted = true
    saveOfferTimer.interval = 3000
    saveOfferTimer.restart()
    Quickshell.execDetached(["omarchy-shell", "-q", "io.github.cempack.proton-pass", "saveGenerated"])
  }

  // Hands the pending password to the caller exactly once and forgets it.
  function takePendingSave() {
    var pending = pendingSave
    dismissSaveOffer()
    return pending
  }

  function saveOfferExpired() {
    var unclaimed = _saveAccepted ? pendingSave : null
    dismissSaveOffer()
    // Save was clicked but no bar widget came for the password (the plugin is
    // not on a bar): leave it on the clipboard rather than lose it.
    if (unclaimed) {
      directPass.copyText(unclaimed.password, "Password", true)
      flash("info", "Password copied. Add Proton Pass to the bar to save it", 4000)
    }
  }

  // × on the bar.
  function closePill() {
    if (!passkeyActive && saveOfferActive) dismissSaveOffer()
    else dismissForWindow()
  }

  // A fingerprint touch approves without a click, so the daemon has to know
  // which account the bar is showing. Older daemons do not take this message.
  function sendPasskeySelection() {
    var req = passkeyReq
    if (!req || req.selectable !== true) return
    var accts = Array.isArray(req.accounts) ? req.accounts : []
    if (accts.length < 2) return
    var acct = accts[Math.max(0, Math.min(passkeyIdx, accts.length - 1))]
    if (!acct || !acct.credentialId) return
    Quickshell.execDetached(["python3", pluginFile("passkey_uhid.py"), "--reply",
      JSON.stringify({ id: String(req.id || ""), action: "select", credentialId: String(acct.credentialId) })])
  }

  function runPrimaryAction() {
    if (_dispBusy || _dispFlash) return
    if (_dispPrimaryKind === "passkey") sendPasskeyReply("approve")
    else if (_dispPrimaryKind === "save") acceptSaveOffer()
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
    if (Model.wantsTotpHandoff(chosen, mode)) {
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
      // Cancelling a passkey also drops a 2FA bar it was covering.
      clearHandoff()
      sendPasskeyReply("cancel")
      return
    }
    clearHandoff()
    if (currentDismissKey !== "") dismissedKey = currentDismissKey
    activeField = null
  }

  function flash(tone, text, durationMs) {
    // Tone first: the snapshot is taken when the text changes.
    flashTone = String(tone || "success")
    flashText = String(text || "").trim()
    syncSnapshot()
    if (flashText === "") return
    flashTimer.interval = durationMs || (flashTone === "error" ? 2800 : 1400)
    flashTimer.restart()
  }

  Component.onCompleted: restartWatcher()
  Component.onDestruction: {
    dismissSaveOffer()
    _generatedForSave = ""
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
      if (root._generatedForSave !== "") {
        var generatedPassword = root._generatedForSave
        root._generatedForSave = ""
        root.offerSave(root._generatedTitle, generatedPassword)
      }
    }
    onFillingChanged: {
      if (!filling) Qt.callLater(function() {
        root._pendingHandoffTarget = null
        root._pendingHandoffItem = null
        root._generatedForSave = ""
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
      var title = captured ? Model.targetAppLabel(captured) : ""
      if (captured && captured.eligible) {
        root.dismissForWindow()
        if (directPass.autofillText(captured, pwd, "Password", false)) {
          // Offered for saving once the fill has landed.
          root._generatedForSave = pwd
          root._generatedTitle = title
          return
        }
      }
      directPass.copyText(pwd, "Password", true)
      root.flash("success", "Password copied")
      root.offerSave(title, pwd)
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
      root._generatedForSave = ""
      if (msg) root.flash("error", msg)
    }
  }

  Timer {
    id: flashTimer
    onTriggered: root.flashText = ""
  }

  Timer {
    id: saveOfferTimer
    interval: 12000
    onTriggered: root.saveOfferExpired()
  }

  Timer {
    id: wheelSettle
    interval: 300
    onTriggered: root._wheelTravel = 0
  }

  Timer {
    id: handoffExpiry
    interval: 60000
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
      var handoffItem = Model.findItemByKey(root.cachedItems, parsed.item)
      if (parsed.target && handoffItem) root.activateHandoff(parsed.target, handoffItem)
      return "ok"
    }

    function passkeyPrompt(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      root.passkeyIdx = 0
      root.passkeyStatusText = ""
      root.passkeyFpWaiting = parsed.hasFingerprint === true
      root.passkeyReq = parsed
      return "ok"
    }

    function passkeyStatus(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      if (root.passkeyReq && (!parsed.id || String(parsed.id) === String(root.passkeyReq.id || ""))) {
        // The reader gave up (no match three times, or unavailable): stop pulsing.
        if (parsed.fingerprint === false) root.passkeyFpWaiting = false
        root.passkeyStatusText = String(parsed.status || "")
      }
      return "ok"
    }

    function passkeyClear(payloadJson: string): string {
      var parsed = Model.parseJson(payloadJson)
      if (!parsed || typeof parsed !== "object") return "bad payload"
      if (parsed.id && root.passkeyReq && String(parsed.id) !== String(root.passkeyReq.id || "")) return "ignored"
      root.passkeyReq = null
      root.passkeyIdx = 0
      root.passkeyStatusText = ""
      root.passkeyFpWaiting = false
      if (parsed && typeof parsed === "object" && parsed.signed === true) {
        root.clearHandoff()
        if (root.currentDismissKey !== "") root.dismissedKey = root.currentDismissKey
        root.activeField = null
      }
      return "ok"
    }

    function dismiss(): void {
      root.closePill()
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

      // Scroll anywhere on the bar to step through matched logins or passkeys.
      WheelHandler {
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        target: null
        onWheel: function(event) {
          root.handlePillWheel(event)
          event.accepted = true
        }
      }

      RowLayout {
        id: contentRow
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: pillCard.contentLeftInset
        anchors.rightMargin: pillCard.contentRightInset
        spacing: Style.spacing.lg

        // Leading mark. Every state uses the same 22px slot, so the title starts
        // at the same place whether it follows a favicon, the shield or a glyph.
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

        Item {
          visible: !root._dispFlash && root._dispItem === null && !root._dispPasskey
          Layout.alignment: Qt.AlignVCenter
          implicitWidth: Style.space(22)
          implicitHeight: Style.space(22)
          Layout.minimumWidth: implicitWidth

          PassIcon {
            anchors.centerIn: parent
            iconSize: Style.space(18)
            color: root.ink
          }
        }

        Text {
          id: passkeyGlyph
          visible: !root._dispFlash && root._dispPasskey
          Layout.alignment: Qt.AlignVCenter
          Layout.preferredWidth: Style.space(22)
          Layout.minimumWidth: Style.space(22)
          horizontalAlignment: Text.AlignHCenter
          text: root._dispPasskeyFp ? "󰈷" : "󰌋"
          textFormat: Text.PlainText
          color: root.ink
          font.family: Style.font.family
          font.pixelSize: Style.space(18)

          // Breathes while the fingerprint reader is waiting for a touch.
          SequentialAnimation on opacity {
            running: root.pillVisible && root._dispPasskey && root._dispPasskeyFp && !root._dispFlash
              && Style.duration(900) > 0
            loops: Animation.Infinite
            NumberAnimation { from: 1; to: 0.4; duration: Style.duration(900); easing.type: Easing.InOutSine }
            NumberAnimation { from: 0.4; to: 1; duration: Style.duration(900); easing.type: Easing.InOutSine }
            onStopped: passkeyGlyph.opacity = 1
          }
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
          spacing: Style.spacing.lg

          Text {
            Layout.alignment: Qt.AlignBaseline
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
            Layout.maximumWidth: Style.space(root._dispFlash ? 560 : (root._dispSave ? 200 : 160))
          }

          // The matched login also has a passkey. The bar cannot start a passkey
          // sign-in (the app has to ask for one), so say where to find it.
          Text {
            id: passkeyHint
            visible: !root._dispFlash && !root._dispPasskey && !root._dispSave
              && root._dispItem !== null && root._dispItem.hasPasskey === true
            Layout.alignment: Qt.AlignVCenter
            Layout.minimumWidth: implicitWidth
            text: "󰈷"
            textFormat: Text.PlainText
            color: passkeyHintMouse.containsMouse ? root.ink : root.mutedInk
            font.family: Style.font.family
            font.pixelSize: Style.font.body

            MouseArea {
              id: passkeyHintMouse
              anchors.fill: parent
              anchors.margins: -Style.space(4)
              hoverEnabled: true
              acceptedButtons: Qt.NoButton
            }
            PanelToolTip {
              visible: passkeyHintMouse.containsMouse
              text: "This login has a passkey. Pick the app's passkey or security key option and Proton Pass will answer."
            }
          }

          Text {
            Layout.alignment: Qt.AlignBaseline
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
            Layout.maximumWidth: Style.space(root._dispPasskey || root._dispExtra > 0 ? 200 : 120)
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
          Layout.leftMargin: Style.space(4)
          spacing: Style.spacing.md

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
              : (root._dispSecondaryKind === "passkey-next" ? "Switch passkey account (or scroll)" : "Fill email only")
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
            tooltipText: "Fill the 2FA code"
            bordered: true
            foreground: root.ink
            fontFamily: Style.font.family
            verticalPadding: Style.space(3)
            horizontalPadding: Style.space(8)
            onClicked: root.directFillTotp()
          }

          // Pick another account (+N badge or search button).
          Button {
            visible: !root._dispHandoff && !root._dispPasskey && !root._dispSave
            anchors.verticalCenter: parent.verticalCenter
            text: root._dispExtra > 0 ? ("+" + root._dispExtra) : ""
            iconText: root._dispExtra > 0 ? "" : "󰍉"
            tooltipText: root._dispExtra > 0 ? "Choose another login (or scroll to switch)" : "Choose another login"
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
            tooltipText: root._dispPasskey ? "Cancel passkey"
              : (root._dispSave ? "Not now" : (root._dispHandoff ? "Close 2FA" : "Dismiss for this window"))
            foreground: root.mutedInk
            hoverColor: root.ink
            fontFamily: Style.font.family
            onClicked: root.closePill()
          }
        }
      }
    }
  }
}
