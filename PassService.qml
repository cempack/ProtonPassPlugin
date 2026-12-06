import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import "Model.js" as Model

// Talks to pass-cli for one panel instance: item list + cache, sign-in, copying,
// the item inspector, live 2FA codes, the password generator and login creation.
// Secrets only pass through pass-cli | wl-copy pipes or the open inspector; the
// on-disk cache holds metadata only. The bar panel, the Quick Fill overlay and
// the floating bar each own an instance; they meet in that cache, which also
// carries pins and the clipboard-clear deadline between them.
Item {
  id: root
  visible: false

  property var settings: ({})
  property bool backgroundSync: true

  // ── List state ──────────────────────────────────────────────────────────────
  property string status: "idle"  // idle | loading | ready | missing | unauthenticated | locked | migration-required | error
  property string lastError: ""
  property string fetchWarning: ""
  property var fetchWarningMetadata: null
  property string email: ""
  property var items: []
  property double fetchedAt: 0
  property bool refreshing: false
  property bool signingIn: false

  // ── Inspector ───────────────────────────────────────────────────────────────
  property var inspector: null
  property string inspectorKey: ""
  property var totpCodes: ({})
  readonly property bool inspecting: inspectJob.running

  // ── Live 2FA codes for list rows: { "<shareId>/<itemId>": { code, period, expires } }
  property var liveCodes: ({})
  property double now: Date.now()

  // ── Generator ───────────────────────────────────────────────────────────────
  property string generated: ""
  readonly property bool generating: generateJob.running

  // ── Feedback ────────────────────────────────────────────────────────────────
  property string notice: ""
  property string noticeTone: "info"  // info | success | error
  readonly property bool copying: copyJob.running || clipboardJob.running

  // ── Clipboard auto-clear ────────────────────────────────────────────────────
  // When the copied secret will be wiped (ms since epoch); 0 while nothing is pending.
  property double clipboardClearAt: 0
  readonly property int clipboardSecondsLeft: Model.clipboardSecondsLeft(clipboardClearAt, now)
  readonly property bool creating: createJob.running || createGenerateJob.running || _pendingCreate !== null
  readonly property bool creatingAlias: aliasJob.running
  readonly property bool filling: autofillJob.running
  readonly property string excludedApps: String(setting("excludedApps", "") || "")

  readonly property bool needsSignIn: Model.isSessionBlockingStatus(status)
  readonly property int cacheMs: {
    var minutes = parseInt(String(setting("cacheMinutes", 15)), 10)
    if (!isFinite(minutes) || minutes < 1) minutes = 15
    return Math.min(minutes, 120) * 60 * 1000
  }
  readonly property int clipboardClearMs: Model.clipboardClearDelayMs(setting("clipboardClearSeconds", 0))
  readonly property string passCli: String(setting("passCliPath", "pass-cli") || "").trim() || "pass-cli"
  // The plugin keeps its own pass-cli session so a `pass-cli login` run in a terminal
  // (which uses a different key store) can never make the stored database unreadable here.
  readonly property string sessionDir: (Quickshell.env("XDG_DATA_HOME") || (Quickshell.env("HOME") + "/.local/share")) + "/omarchy-proton-pass"
  readonly property var passCliEnvironment: ({
    "PROTON_PASS_LINUX_KEYRING": "dbus",
    "PROTON_PASS_SESSION_DIR": sessionDir
  })
  readonly property string cacheDir: Quickshell.env("HOME") + "/.cache/omarchy"
  readonly property string cachePath: cacheDir + "/proton-pass.json"
  readonly property int peerLockMs: 90000

  signal copied(string label)
  signal filled(string label)
  signal autofillFailed(string message)
  signal generateFailed(string message)
  signal aliasCreated(string aliasEmail)
  signal aliasFailed(string message)
  signal targetInspected(var target)
  signal created()
  signal createFailed(string message)
  signal itemUpdated(var item)

  property var _pendingCreate: null
  property bool _dirReady: false
  property bool _cacheHydrated: false
  property bool _startupRefreshDone: false
  property bool _openWantsFresh: false
  property bool _writingCache: false
  property double _peerRefreshingAt: 0
  property string _lastCacheText: ""
  property bool _liveTotpWanted: false
  property string _liveTotpShares: ""
  property double _clipboardSetAt: 0
  // The account last filled into each app, so it is offered first next time.
  property var appChoices: ({})
  property bool _fetchForced: false
  property string _fetchPasskeys: ""

  function setting(name, fallback) {
    var value = settings ? settings[name] : undefined
    return value === undefined || value === null ? fallback : value
  }

  function pluginFile(name) {
    var url = String(Qt.resolvedUrl(name))
    return url.indexOf("file://") === 0 ? decodeURIComponent(url.slice(7)) : url
  }

  function statusMessageFor(kind, detail) {
    if (kind === "missing") return "pass-cli is not installed"
    if (kind === "unauthenticated") return "Sign in to Proton Pass"
    if (kind === "locked") return "Session is locked. Sign in again"
    if (kind === "migration-required")
      return "The saved session could not be read. Sign in again"
    if (kind === "timeout") return "pass-cli did not answer in time."
    if (kind === "launch") return "Could not start pass-cli."
    return Model.displayError(detail) || "Could not load Proton Pass"
  }

  function notify(text, tone) {
    notice = String(text || "")
    noticeTone = tone || "info"
    noticeTimer.interval = noticeTone === "error" ? 4000 : 1600
    noticeTimer.restart()
  }

  function clearNotice() {
    noticeTimer.stop()
    notice = ""
  }

  // A job failed: latch session problems into `status`, otherwise surface the error.
  function handleFailure(result, fallback) {
    if (Model.isSessionBlockingStatus(result.kind) || result.kind === "missing") {
      blockSession(result.kind)
      return
    }
    var message = result.kind === "error"
      ? (Model.displayError(result.stderr || result.stdout) || fallback)
      : statusMessageFor(result.kind, result.stderr)
    notify(message, "error")
  }

  function blockSession(kind) {
    stopLiveTotp()
    closeInspector()
    clearNotice()
    status = kind
    lastError = statusMessageFor(kind, "")
    refreshing = false
    generated = ""
    if (_pendingCreate !== null) {
      createGenerateJob.stop()
      _pendingCreate = null
      createFailed(lastError)
    }
  }

  function applyReady() {
    status = "ready"
    lastError = ""
    refreshing = false
    if (_liveTotpWanted) startLiveTotp()
  }

  // ── Refresh & cache ─────────────────────────────────────────────────────────

  function isStale() {
    return fetchedAt === 0 || (Date.now() - fetchedAt) > cacheMs
  }

  function isPeerRefreshing() {
    return _peerRefreshingAt > 0 && (Date.now() - _peerRefreshingAt) < peerLockMs
  }

  function ensureFresh() {
    if (fetchJob.running) return
    if (!_cacheHydrated) {
      _openWantsFresh = true
      return
    }
    if (items.length > 0 && !isStale()) return
    refresh(false)
  }

  function refresh(force, silent) {
    if (fetchJob.running || signingIn) return
    if (needsSignIn && force !== true) return
    if (force !== true && (!isStale() || isPeerRefreshing())) return
    if (silent !== true || items.length === 0) {
      if (items.length === 0 && !needsSignIn && status !== "missing") status = "loading"
      refreshing = true
    }
    lastError = ""
    _fetchForced = force === true && silent !== true
    _fetchPasskeys = Model.passkeySignature(items)
    _peerRefreshingAt = Date.now()
    writeCache(_peerRefreshingAt)
    fetchJob.run(["python3", pluginFile("fetch.py"), passCli])
  }

  function applyFetch(result) {
    refreshing = false
    _peerRefreshingAt = 0
    var parsed = Model.parseFetchResult(result.stdout)
    if (parsed.status === "busy") {
      writeCache(0)
      return
    }
    if (!parsed.ok) {
      var kind = parsed.status && parsed.status !== "error"
        ? parsed.status
        : (result.ok ? "error" : result.kind)
      if (Model.isSessionBlockingStatus(kind) || kind === "missing") {
        blockSession(kind)
      } else {
        var message = statusMessageFor(kind, parsed.message || result.stderr || result.stdout)
        if (items.length === 0) {
          status = "error"
          lastError = message
        } else {
          notify(message, "error")
        }
      }
      writeCache(0)
      return
    }
    email = parsed.email
    var warning = parsed.warning || null
    items = parsed.status === "partial"
      ? Model.mergePartialItemLists(items, parsed.items, warning ? warning.failedShareIds : [])
      : Model.mergeItemLists(items, parsed.items)
    fetchedAt = Date.now()
    fetchWarningMetadata = parsed.status === "partial" ? warning : null
    fetchWarning = fetchWarningMetadata ? String(fetchWarningMetadata.message || "") : ""
    applyReady()
    writeCache(0)
    // A passkey created, removed or edited since the last sync (or an explicit
    // sync) reaches the virtual authenticator now instead of after its own TTL.
    if (_fetchForced || Model.passkeySignature(items) !== _fetchPasskeys) refreshPasskeyIndex()
    _fetchForced = false
  }

  // Asks the FIDO2 daemon to rebuild its index. Exits quietly when it is not installed.
  function refreshPasskeyIndex() {
    Quickshell.execDetached(["timeout", "10s", "python3", pluginFile("passkey_uhid.py"), "--refresh"])
  }

  function applyCache(raw) {
    var parsed = Model.parseCache(raw)
    _peerRefreshingAt = parsed.refreshingAt || 0
    _cacheHydrated = true
    adoptClipboardState(parsed.clipboard)
    appChoices = Model.mergeAppChoices(appChoices, parsed.appChoices)
    if (parsed.ok && parsed.fetchedAt >= fetchedAt) {
      var wasNewer = parsed.fetchedAt > fetchedAt
      email = parsed.email || email
      items = Model.mergeItemLists(items, parsed.items)
      if (wasNewer) {
        fetchWarningMetadata = parsed.warning || null
        fetchWarning = parsed.warning ? String(parsed.warning.message || "") : ""
      }
      fetchedAt = parsed.fetchedAt
      var hasData = items.length > 0 || parsed.fetchedAt > 0
      if (hasData && (wasNewer || status === "idle" || status === "loading" || status === "error")) {
        applyReady()
      } else if (status === "ready" && _liveTotpWanted) {
        startLiveTotp()
      }
    }
    afterCacheReady()
  }

  function afterCacheReady() {
    if (!_dirReady || !_cacheHydrated) return
    if (_openWantsFresh) {
      _openWantsFresh = false
      ensureFresh()
    }
    if (_startupRefreshDone) return
    _startupRefreshDone = true
    if (root.backgroundSync && !fetchJob.running && (items.length === 0 || isStale())) refresh(false)
  }

  function writeCache(refreshingAt) {
    if (!_dirReady) return
    if (!_cacheHydrated && items.length === 0 && fetchedAt === 0 && !(refreshingAt > 0)) return
    var started = Number(refreshingAt || 0)
    var text = JSON.stringify(Model.serializeCache(email, fetchedAt, items, isFinite(started) ? started : 0,
      fetchWarningMetadata, { clearAt: clipboardClearAt, setAt: _clipboardSetAt }, appChoices)) + "\n"
    if (text === _lastCacheText) return
    _lastCacheText = text
    _writingCache = true
    cacheFile.setText(text)
    Qt.callLater(function() { root._writingCache = false })
  }

  // Writes local state (usage, pins, clipboard deadline) for the other instances
  // without dropping a refresh marker that this or another instance holds.
  function shareState() {
    cacheWriteTimer.stop()
    writeCache(fetchJob.running || isPeerRefreshing() ? _peerRefreshingAt : 0)
  }

  function findItem(item) {
    if (!item) return null
    for (var i = 0; i < items.length; i++) {
      var current = items[i]
      if (current && current.id === item.id && current.shareId === item.shareId) return current
    }
    return null
  }

  function replaceItem(updated) {
    if (!updated || !updated.id) return
    var next = []
    for (var i = 0; i < items.length; i++) {
      var current = items[i]
      next.push(current && current.id === updated.id && current.shareId === updated.shareId ? updated : current)
    }
    items = next
    itemUpdated(updated)
    cacheWriteTimer.restart()
  }

  function touchItem(item) {
    var current = findItem(item)
    if (current) replaceItem(Model.withChanges(current, { lastUsedAt: Date.now() }))
  }

  // Pins are local to this machine: they live in the metadata cache, survive
  // syncs, and reach the other instances as soon as they are toggled.
  // Returns the updated item, or null when it is no longer in the list.
  function togglePin(item) {
    var current = findItem(item)
    if (!current) return null
    var updated = Model.withChanges(current, { pinned: current.pinned !== true, pinChangedAt: Date.now() })
    replaceItem(updated)
    shareState()
    return updated
  }

  // ── Sign-in ─────────────────────────────────────────────────────────────────

  // Runs `pass-cli login` in the plugin's own session and opens the sign-in page it prints.
  // A locked or unreadable session belongs to this plugin alone, so it is cleared first.
  function signIn() {
    if (signingIn || status === "missing") return
    if (fetchJob.running) {
      fetchJob.stop()
      refreshing = false
    }
    var reset = status === "locked" || status === "migration-required"
    signingIn = true
    lastError = ""
    loginJob.run(["sh", "-c",
      'if [ "$2" = reset ]; then "$1" logout --force >/dev/null 2>&1; fi; exec "$1" login',
      "proton-pass-sign-in", passCli, reset ? "reset" : "keep"])
  }

  function cancelSignIn() {
    if (!signingIn) return
    loginJob.stop()
    signingIn = false
  }

  function handleSignInLine(line) {
    var url = Model.cleanCliText(line)
    if (!/^https:\/\/account\.proton\.me\/\S+$/.test(url)) return
    Quickshell.execDetached(["xdg-open", url])
  }

  function finishSignIn(result) {
    signingIn = false
    if (!result.ok) {
      lastError = result.kind === "timeout"
        ? "Sign-in timed out."
        : (Model.displayError(result.stderr) || "Sign-in did not complete.")
      return
    }
    status = "idle"
    lastError = ""
    refresh(true)
  }

  // ── Clipboard ───────────────────────────────────────────────────────────────

  // Copies one field without the secret ever entering QML: autofill.py reads the
  // item from pass-cli and hands the field to wl-copy --sensitive (so Omarchy's
  // clipboard history never records it). The request on stdin names the item only.
  function copyField(item, field, label) {
    if (!item || !item.shareId || !item.id || copying) return
    touchItem(item)
    clearNotice()
    copyJob.label = label || Model.fieldLabel(field)
    copyJob.run(["python3", pluginFile("autofill.py"), "copy"], JSON.stringify({
      cli: passCli,
      shareId: String(item.shareId),
      itemId: String(item.id),
      field: String(field || "password")
    }) + "\n")
  }

  // Copies a value the panel already holds (a 2FA code, a generated password).
  // Redirects wl-copy stdout/stderr to /dev/null so its forked selection server
  // never holds CliJob's pipes open until timeout.
  function copyText(value, label, sensitive) {
    var text = String(value || "")
    if (text === "" || copying) return
    clearNotice()
    clipboardJob.label = label || "Value"
    clipboardJob.sensitive = sensitive !== false
    var cmd = ["timeout", "--signal=TERM", "--kill-after=2s", "30s",
      "sh", "-c", 'wl-copy "$@" >/dev/null 2>&1', "wl-copy-wrap"]
    if (sensitive !== false) cmd.push("--sensitive")
    clipboardJob.run(cmd, text)
  }

  function copyLiveCode(item) {
    if (copying) return false
    var entry = Model.liveCode(liveCodes, item, Date.now())
    if (!entry || !entry.code) return false
    touchItem(item)
    copyText(entry.code, "2FA code", true)
    return true
  }

  // ── System-wide autofill (non-browser text fields) ──────────────────────────

  function inspectTarget() {
    var args = ["python3", pluginFile("autofill.py"), "inspect"]
    if (excludedApps !== "") args.push("--exclude", excludedApps)
    inspectTargetJob.run(args)
  }

  function autofillItem(target, item, mode, options) {
    if (!target || !target.eligible || !item || filling) return false
    var opts = options || {}
    appChoices = Model.rememberAppChoice(appChoices, target, item, Date.now())
    touchItem(item)
    var fieldKind = target.field ? String(target.field.kind || "") : ""
    var preferEmail = opts.preferEmail === true || mode === "email" || fieldKind === "email" || fieldKind === "login-text"
    var payload = {
      cli: passCli,
      targetAddress: String(target.address || ""),
      isTerminal: target.isTerminal === true,
      excludedApps: excludedApps,
      mode: String(mode || "password"),
      shareId: String(item.shareId || ""),
      itemId: String(item.id || ""),
      field: String(opts.field || ""),
      username: String(item.username || ""),
      email: String(item.email || ""),
      preferEmail: preferEmail,
      value: String(opts.value || ""),
      autoSubmit: opts.autoSubmit === true,
      waitMs: Number(opts.waitMs || 140)
    }
    autofillJob.label = String(opts.label || (
      mode === "login" ? "Login"
      : mode === "totp" ? "2FA code"
      : mode === "email" ? "Email"
      : Model.fieldLabel(opts.field || mode)
    ))
    autofillJob.run(["python3", pluginFile("autofill.py"), "fill"], JSON.stringify(payload) + "\n")
    return true
  }

  function autofillText(target, value, label, autoSubmit) {
    var text = String(value || "")
    if (!target || !target.eligible || text === "" || filling) return false
    var payload = {
      cli: passCli,
      targetAddress: String(target.address || ""),
      isTerminal: target.isTerminal === true,
      excludedApps: excludedApps,
      mode: "text",
      value: text,
      autoSubmit: autoSubmit === true,
      waitMs: 140
    }
    autofillJob.label = String(label || "Value")
    autofillJob.run(["python3", pluginFile("autofill.py"), "fill"], JSON.stringify(payload) + "\n")
    return true
  }

  function finishCopy(result, label, sensitive) {
    if (result.ok) {
      notify(label + " copied", "success")
      copied(label)
      if (sensitive !== false && clipboardClearMs > 0) scheduleClipboardClear(Date.now() + clipboardClearMs)
      else if (clipboardClearAt > 0) scheduleClipboardClear(0)
    } else {
      handleFailure(result, "Could not copy " + label.toLowerCase() + ".")
    }
  }

  // Arms the wipe of a just-copied secret (or drops a pending one when
  // `clearAt` is 0) and shares the deadline with the other instances.
  function scheduleClipboardClear(clearAt) {
    now = Date.now()
    _clipboardSetAt = now
    clipboardClearAt = clearAt > now ? clearAt : 0
    if (clipboardClearAt > 0) {
      clipboardClearTimer.interval = Math.max(1, clipboardClearAt - now)
      clipboardClearTimer.restart()
    } else {
      clipboardClearTimer.stop()
    }
    shareState()
  }

  // Another instance copied or wiped a secret more recently: show its deadline.
  // That instance does the wipe; this timer only fires late, in case it is gone.
  function adoptClipboardState(state) {
    var current = Date.now()
    if (!state || !(state.setAt > _clipboardSetAt) || state.setAt > current + 1000) return
    _clipboardSetAt = state.setAt
    now = current
    clipboardClearAt = state.clearAt > current ? state.clearAt : 0
    if (clipboardClearAt > 0) {
      clipboardClearTimer.interval = Math.max(1, clipboardClearAt - current) + 1500
      clipboardClearTimer.restart()
    } else {
      clipboardClearTimer.stop()
    }
  }

  function clearClipboard() {
    if (copying) {
      clipboardClearTimer.interval = 1000
      clipboardClearTimer.restart()
      return
    }
    wipeClipboard()
  }

  // Wipes the copied secret before its countdown ends.
  function clearClipboardNow() {
    if (clipboardClearAt > 0) wipeClipboard()
  }

  // Clears the clipboard only while it still holds a secret (wl-copy --sensitive
  // marks it with x-kde-passwordManagerHint), so anything copied since is left
  // alone. A fixed script with no interpolated values.
  function wipeClipboard() {
    Quickshell.execDetached(["timeout", "10s", "sh", "-c",
      "wl-paste --list-types 2>/dev/null | grep -qxF x-kde-passwordManagerHint && exec wl-copy --clear"])
    scheduleClipboardClear(0)
  }

  // ── Inspector ───────────────────────────────────────────────────────────────

  function inspect(item) {
    if (!item || !item.shareId || !item.id) return
    closeInspector()
    inspectorKey = Model.itemKey(item)
    inspectJob.run([passCli, "item", "view", "--share-id=" + item.shareId, "--item-id=" + item.id, "--output", "json"])
  }

  function closeInspector() {
    inspectJob.stop()
    inspectTotpJob.stop()
    inspector = null
    inspectorKey = ""
    totpCodes = ({})
  }

  function refreshInspectorTotp() {
    if (!inspector || inspector.hasTotp !== true || inspectorKey === "") return
    var parts = inspectorKey.split("/")
    inspectTotpJob.run([passCli, "item", "totp", "--share-id=" + parts[0], "--item-id=" + parts.slice(1).join("/"), "--output", "json"])
  }

  // ── Live 2FA ────────────────────────────────────────────────────────────────

  function startLiveTotp() {
    _liveTotpWanted = true
    if (status !== "ready") return
    var shareIds = Model.totpShareIds(items)
    if (shareIds.length === 0) {
      if (totpFeed.running) {
        totpFeed.stop()
        _liveTotpShares = ""
        liveCodes = ({})
      }
      return
    }
    var sharesKey = shareIds.join(",")
    if (totpFeed.running && _liveTotpShares === sharesKey) return
    restartFeed.stop()
    _liveTotpShares = sharesKey
    totpFeed.run(["python3", pluginFile("totp_feed.py"), passCli].concat(shareIds))
  }

  function stopLiveTotp() {
    _liveTotpWanted = false
    restartFeed.stop()
    totpFeed.stop()
    _liveTotpShares = ""
    liveCodes = ({})
  }

  function applyLiveCodes(line) {
    var parsed = Model.parseTotpFeedLine(line)
    if (!parsed) return
    if (!parsed.ok) {
      if (Model.isSessionBlockingStatus(parsed.status)) blockSession(parsed.status)
      return
    }
    liveCodes = parsed.codes
  }

  // ── Generator & creation ────────────────────────────────────────────────────

  function generate(options) {
    if (status === "missing") {
      var msg = statusMessageFor("missing", "")
      notify(msg, "error")
      generateFailed(msg)
      return
    }
    generateJob.run([passCli].concat(Model.generatorArgs(options)))
  }

  function createAlias(prefix, shareId) {
    if (creatingAlias) return false
    if (status === "missing") {
      var msg = statusMessageFor("missing", "")
      notify(msg, "error")
      aliasFailed(msg)
      return false
    }
    var vaults = Model.vaultsFromItems(items)
    var chosenShare = String(shareId || (vaults.length > 0 ? vaults[0].shareId : ""))
    aliasJob.run([passCli].concat(Model.buildCreateAliasArgs(prefix, chosenShare)))
    return true
  }

  function createLogin(fields) {
    if (creating) return
    if (status === "missing") {
      var msg = statusMessageFor("missing", "")
      notify(msg, "error")
      createFailed(msg)
      return
    }
    var data = fields || {}
    var title = String(data.title || "").trim()
    if (title === "") {
      createFailed("Title is required.")
      return
    }
    var request = {
      shareId: data.shareId,
      title: title,
      username: String(data.username || "").trim(),
      email: String(data.email || "").trim(),
      password: String(data.password || ""),
      url: String(data.url || "").trim()
    }
    if (request.password === "") {
      // Generate first, then create with the result over stdin.
      _pendingCreate = request
      createGenerateJob.run([passCli].concat(Model.generatorArgs({ mode: "random", length: 20 })))
      return
    }
    startCreate(request)
  }

  function startCreate(request) {
    _pendingCreate = null
    var built = Model.buildCreateLoginRequest({
      shareId: request.shareId,
      title: request.title,
      username: request.username,
      email: request.email,
      password: request.password,
      generatePassword: false,
      url: request.url
    })
    createJob.run([passCli].concat(built.args), built.stdin)
  }

  function openUrl(url) {
    var target = Model.openableUrl(url)
    if (target !== "") Quickshell.execDetached(["xdg-open", target])
  }

  // ── Jobs ────────────────────────────────────────────────────────────────────

  CliJob {
    id: fetchJob
    environment: root.passCliEnvironment
    timeoutMs: 120000
    maxOutput: 16777216
    onFinished: function(result) { root.applyFetch(result) }
  }

  CliJob {
    id: loginJob
    environment: root.passCliEnvironment
    timeoutMs: 300000
    streamLines: true
    onLine: function(text) { root.handleSignInLine(text) }
    onFinished: function(result) { root.finishSignIn(result) }
  }

  CliJob {
    id: copyJob
    property string label: "Password"
    environment: root.passCliEnvironment
    timeoutMs: 30000
    maxOutput: 8192
    onFinished: function(result) {
      var parsed = Model.parseJson(result.stdout)
      if (result.ok && parsed && parsed.ok === true) {
        root.finishCopy(result, label, true)
        return
      }
      if (parsed && (Model.isSessionBlockingStatus(parsed.status) || parsed.status === "missing")) {
        root.blockSession(parsed.status)
        return
      }
      if (parsed && parsed.message) {
        root.notify(String(parsed.message), "error")
        return
      }
      root.finishCopy(result.ok ? { ok: false, kind: "error", stderr: "" } : result, label, true)
    }
  }

  CliJob {
    id: clipboardJob
    property string label: "Value"
    property bool sensitive: true
    timeoutMs: 35000
    onFinished: function(result) { root.finishCopy(result, label, sensitive) }
  }

  CliJob {
    id: inspectJob
    environment: root.passCliEnvironment
    onFinished: function(result) {
      if (!result.ok) {
        root.inspectorKey = ""
        root.handleFailure(result, "Could not open this item.")
        return
      }
      var parsed = Model.parseItemInspector(result.stdout)
      if (!parsed) {
        root.inspectorKey = ""
        root.notify("Could not read this item.", "error")
        return
      }
      root.inspector = parsed
      root.refreshInspectorTotp()
    }
  }

  CliJob {
    id: inspectTotpJob
    environment: root.passCliEnvironment
    maxOutput: 8192
    onFinished: function(result) {
      if (result.ok) root.totpCodes = Model.parseTotpCodes(result.stdout)
      else if (Model.isSessionBlockingStatus(result.kind)) root.blockSession(result.kind)
    }
  }

  CliJob {
    id: totpFeed
    environment: root.passCliEnvironment
    timeoutMs: 0
    streamLines: true
    holdStdin: true
    onLine: function(text) { root.applyLiveCodes(text) }
    onFinished: function(result) {
      root._liveTotpShares = ""
      if (!result.ok && Model.isSessionBlockingStatus(result.kind)) {
        root.blockSession(result.kind)
        return
      }
      // The feed ends itself after a while; keep codes flowing while someone is looking.
      // A failed run is retried too, slowly, so codes do not stay blank for good.
      if (root._liveTotpWanted) {
        restartFeed.interval = result.ok ? 250 : 5000
        restartFeed.restart()
      }
    }
  }

  CliJob {
    id: generateJob
    environment: root.passCliEnvironment
    maxOutput: 4096
    onFinished: function(result) {
      var password = result.ok ? Model.parseGeneratedPassword(result.stdout) : ""
      if (password !== "") {
        root.generated = password
        return
      }
      root.handleFailure(result.ok ? { kind: "error", stderr: "No password was generated." } : result, "Could not generate a password.")
      root.generateFailed(root.notice || root.lastError)
    }
  }

  CliJob {
    id: createGenerateJob
    environment: root.passCliEnvironment
    maxOutput: 4096
    onFinished: function(result) {
      var pending = root._pendingCreate
      if (!pending) return
      var password = result.ok ? Model.parseGeneratedPassword(result.stdout) : ""
      if (password === "") {
        root._pendingCreate = null
        root.handleFailure(result.ok ? { kind: "error", stderr: "No password was generated." } : result, "Could not generate a password.")
        root.createFailed(root.notice || root.lastError)
        return
      }
      pending.password = password
      root.startCreate(pending)
    }
  }

  CliJob {
    id: createJob
    environment: root.passCliEnvironment
    onFinished: function(result) {
      if (result.ok) {
        root.notify("Login created", "success")
        root.created()
        root.refresh(true, true)
        return
      }
      root.handleFailure(result, "Could not create the login.")
      root.createFailed(root.notice || root.lastError)
    }
  }

  CliJob {
    id: aliasJob
    environment: root.passCliEnvironment
    maxOutput: 16384
    onFinished: function(result) {
      if (result.ok) {
        var aliasEmail = Model.parseCreatedAlias(result.stdout)
        if (aliasEmail !== "") {
          root.aliasCreated(aliasEmail)
          root.refresh(true, true)
          return
        }
        root.notify("Could not read generated alias.", "error")
        root.aliasFailed(root.notice)
        return
      }
      root.handleFailure(result, "Could not create alias.")
      root.aliasFailed(root.notice || root.lastError)
    }
  }

  CliJob {
    id: inspectTargetJob
    timeoutMs: 3000
    maxOutput: 16384
    onFinished: function(result) {
      if (!result.ok) {
        root.targetInspected(null)
        return
      }
      var parsed = Model.parseJson(result.stdout)
      root.targetInspected(parsed && typeof parsed === "object" ? parsed : null)
    }
  }

  CliJob {
    id: autofillJob
    property string label: "Password"
    environment: root.passCliEnvironment
    timeoutMs: 25000
    maxOutput: 8192
    onFinished: function(result) {
      var parsed = Model.parseJson(result.stdout)
      if (result.ok && parsed && parsed.ok === true) {
        // autofill.py never puts a secret clipboard entry back, so a pending wipe is moot.
        if (root.clipboardClearAt > 0) root.scheduleClipboardClear(0)
        root.filled(label)
        return
      }
      if (parsed && (Model.isSessionBlockingStatus(parsed.status) || parsed.status === "missing")) {
        root.blockSession(parsed.status)
        root.autofillFailed(root.lastError)
        return
      }
      var msg = parsed && parsed.message ? String(parsed.message) : ""
      if (!msg && !result.ok) msg = root.statusMessageFor(result.kind, result.stderr)
      var finalMsg = msg || ("Could not fill " + label.toLowerCase() + ".")
      root.notify(finalMsg, "error")
      root.autofillFailed(finalMsg)
    }
  }

  // ── Timers & files ──────────────────────────────────────────────────────────

  Timer {
    id: noticeTimer
    interval: 1600
    onTriggered: root.notice = ""
  }

  Timer {
    id: clipboardClearTimer
    onTriggered: root.clearClipboard()
  }

  Timer {
    id: cacheWriteTimer
    interval: 1500
    onTriggered: root.shareState()
  }

  Timer {
    id: restartFeed
    interval: 250
    onTriggered: if (root._liveTotpWanted) root.startLiveTotp()
  }

  // Drives countdown rings, the inspector's 2FA refresh and the clipboard countdown.
  Timer {
    interval: 1000
    repeat: true
    running: root._liveTotpWanted || (root.inspector !== null && root.inspector.hasTotp === true)
      || root.clipboardClearAt > 0
    triggeredOnStart: true
    onTriggered: {
      var previous = root.now
      root.now = Date.now()
      if (root.inspector && root.inspector.hasTotp === true
          && Math.floor(previous / 30000) !== Math.floor(root.now / 30000))
        root.refreshInspectorTotp()
    }
  }

  Timer {
    interval: 60000
    running: root.backgroundSync
    repeat: true
    onTriggered: {
      if (root._cacheHydrated && !fetchJob.running && !root.needsSignIn && root.status !== "missing" && root.isStale())
        root.refresh(false)
    }
  }

  Component.onCompleted: {
    if (root.backgroundSync) ensureKeyring.running = true
    else ensureDirs.running = true
  }

  Process {
    id: ensureKeyring
    command: ["python3", root.pluginFile("ensure_keyring.py")]
    onExited: ensureDirs.running = true
  }

  Process {
    id: ensureDirs
    command: ["mkdir", "-p", "-m", "0700", root.cacheDir, root.sessionDir]
    onExited: {
      root._dirReady = true
      cacheFile.reload()
      root.afterCacheReady()
    }
  }

  FileView {
    id: cacheFile
    path: root.cachePath
    watchChanges: true
    atomicWrites: true
    printErrors: false
    onLoaded: {
      if (root._writingCache) return
      var raw = text()
      if (root._cacheHydrated && raw === root._lastCacheText) return
      root._lastCacheText = raw
      root.applyCache(raw)
    }
    onLoadFailed: {
      root._cacheHydrated = true
      root.afterCacheReady()
    }
    onFileChanged: reload()
  }
}
