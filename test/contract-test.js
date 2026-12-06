#!/usr/bin/env node
"use strict"

// Source-level guarantees that unit tests can't see: how secrets flow between
// pass-cli, the shell and the clipboard, and how the UI is wired.

const assert = require("assert")
const fs = require("fs")
const path = require("path")

const ROOT = path.join(__dirname, "..")
const read = function (name) { return fs.readFileSync(path.join(ROOT, name), "utf8") }
const service = read("PassService.qml")
const job = read("CliJob.qml")
const panel = read("Panel.qml")
const list = read("ListPage.qml")
const detail = read("DetailPage.qml")
const create = read("CreatePage.qml")
const generator = read("GeneratorPage.qml")
const readme = read("README.md")
const fetchPy = read("fetch.py")
const feedPy = read("totp_feed.py")
const manifest = JSON.parse(read("manifest.json"))
const qmlFiles = fs.readdirSync(ROOT).filter(function (f) { return f.endsWith(".qml") })
const allQml = qmlFiles.map(read).join("\n")

function block(source, id) {
  const start = source.indexOf("id: " + id)
  assert.ok(start >= 0, "missing " + id)
  const open = source.lastIndexOf("{", start)
  let depth = 0
  for (let i = open; i < source.length; i++) {
    if (source[i] === "{") depth++
    else if (source[i] === "}" && --depth === 0) return source.slice(open, i + 1)
  }
  throw new Error("unterminated " + id)
}

// ── Session ──────────────────────────────────────────────────────────────────
assert.match(service, /"PROTON_PASS_SESSION_DIR":\s*sessionDir/, "pass-cli runs in the plugin's private session")
assert.match(service, /"\/omarchy-proton-pass"/, "the session lives outside the read-only omarchy data symlink")
assert.match(fetchPy, /setdefault\("PROTON_PASS_SESSION_DIR"/, "fetch.py inherits the same session")
for (const id of ["fetchJob", "loginJob", "copyJob", "inspectJob", "inspectTotpJob", "totpFeed", "generateJob", "createJob", "aliasJob", "autofillJob"])
  assert.match(block(service, id), /environment:\s*root\.passCliEnvironment/, id + " uses the private session")
assert.match(service, /\^https:\\\/\\\/account\\\.proton\\\.me\\\//, "sign-in only opens Proton account URLs")
assert.strictEqual(service.split("logout --force").length - 1, 1, "only the plugin's own sign-in reset logs out")
assert.match(readme, /never touches your terminal/i)

// ── Secrets ──────────────────────────────────────────────────────────────────
const copyFn = service.match(/function copyField\(item, field, label\) \{[\s\S]*?\n  \}/)
assert.ok(copyFn, "copyField exists")
assert.match(copyFn[0], /copyJob\.run\(\["python3", pluginFile\("autofill\.py"\), "copy"\], JSON\.stringify\(/, "copied secrets go pass-cli → autofill.py → wl-copy --sensitive without entering QML")
assert.ok(!/password|secret|value/i.test(copyFn[0].replace(/"password"/g, "").replace(/secret ever|the secret/gi, "")), "the copy request names the item and field, never a value")
const performCopy = read("autofill.py").match(/def perform_copy[\s\S]*?return \{"ok": True, "status": "copied"\}/)
assert.ok(performCopy && /set_sensitive_clipboard\(value\)/.test(performCopy[0]), "the helper writes the field with wl-copy --sensitive")
assert.ok(!/print\(|emit\([^)]*value/.test(performCopy[0]), "the helper never prints the field")
assert.match(block(service, "copyJob"), /timeoutMs: 30000/, "a hung copy is bounded")
assert.match(block(service, "clipboardJob"), /onFinished/, "in-panel values go to wl-copy over stdin")
assert.match(service, /if \(sensitive !== false\) cmd\.push\("--sensitive"\)\s*clipboardJob\.run\(cmd, text\)/, "copyText writes the value on stdin with --sensitive by default")
assert.match(service, /createJob\.run\(\[passCli\]\.concat\(built\.args\), built\.stdin\)/, "new logins are sent on stdin")
assert.ok(!/"--password"/.test(allQml + read("Model.js")), "passwords are never passed as flags")
assert.match(job, /if \(!job\.holdStdin\) stdinEnabled = false/, "stdin closes after the write so wl-copy sees EOF")
assert.match(service, /function closeInspector\(\)[\s\S]*?inspector = null[\s\S]*?totpCodes = \(\{\}\)/, "closing the inspector drops secrets")
assert.match(panel, /onOpenedChanged:[\s\S]*?pass\.closeInspector\(\)[\s\S]*?pass\.generated = ""[\s\S]*?createPage\.prepare\("", "", ""\)/, "closing the panel clears inspector, generator and form")
assert.match(create, /onVisibleChanged:\s*\{[\s\S]*?if \(!visible\) \{[\s\S]*?awaitingGenerated = false[\s\S]*?awaitingAlias = false/, "a late generated password or alias cannot refill a closed form")
assert.ok(!/print\([^)]*(totp_uri|secret|seed)/i.test(feedPy), "the 2FA feed never prints seeds")
assert.match(fetchPy, /def sanitize_item/, "fetch.py reduces items to metadata")
assert.match(read("autofill.py"), /wl-copy", "--sensitive"/, "autofill pastes via --sensitive so clipboard history stays clean")
assert.match(read("autofill.py"), /x-kde-passwordManagerHint/, "autofill never backs up an existing secret clipboard entry")

// ── Clipboard clearing ───────────────────────────────────────────────────────
assert.strictEqual(manifest.barWidget.defaults.clipboardClearSeconds, 0, "auto-clear is opt-in")
const wipe = service.match(/function wipeClipboard\(\) \{[\s\S]*?\n  \}/)
assert.ok(wipe, "the clipboard wipe lives in one function")
assert.match(wipe[0], /execDetached\(\["timeout", "10s", "sh", "-c",\s*"wl-paste --list-types 2>\/dev\/null \| grep -qxF x-kde-passwordManagerHint && exec wl-copy --clear"\]\)/,
  "only a clipboard that still holds a secret is cleared, by a fixed script")
assert.ok(!/\+|\$\{/.test(wipe[0]), "nothing is interpolated into the wipe script")
assert.strictEqual(service.split("wl-copy --clear").length - 1, 1, "the guarded wipe is the only clear")
assert.match(service, /property double clipboardClearAt: 0/, "the wipe deadline is exposed")
assert.match(service, /function clearClipboardNow\(\) \{\s*if \(clipboardClearAt > 0\) wipeClipboard\(\)/, "the countdown can be cut short")
assert.match(service, /if \(sensitive !== false && clipboardClearMs > 0\) scheduleClipboardClear\(Date\.now\(\) \+ clipboardClearMs\)/, "only secrets arm the wipe, and only when the setting is on")
assert.match(service, /if \(!state \|\| !\(state\.setAt > _clipboardSetAt\)/, "instances follow the most recent clipboard change")
assert.match(read("HintBar.qml"), /onClicked: pass\.clearClipboardNow\(\)/, "clicking the footer countdown wipes now")
assert.match(read("HintBar.qml"), /readonly property bool shown: root\.clipboardSeconds > 0/, "the countdown shows only while a wipe is pending")
assert.match(read("BarWidget.qml"), /tooltipText: root\.clipboardSecondsLeft > 0/, "the bar tooltip carries the countdown")

// ── Jobs ─────────────────────────────────────────────────────────────────────
assert.match(job, /function _complete\(gen, result\) \{\s*if \(gen !== _generation \|\| !_active\) return/, "stale or cancelled results are dropped")
assert.match(job, /if \(job\._exitedGeneration === gen\) return/, "a normal exit is never reported as a launch failure")
assert.match(job, /proc\.signal\(9\)[\s\S]*kind: "timeout"/, "the watchdog kills hung commands")

// ── Refresh & cache ──────────────────────────────────────────────────────────
assert.match(service, /"mkdir", "-p", "-m", "0700"/, "cache and session dirs are owner-only")
assert.match(block(service, "cacheFile"), /atomicWrites: true/)
assert.match(service, /if \(parsed\.status === "busy"\) \{\s*writeCache\(0\)\s*return/, "a busy peer fetch keeps the list")
assert.match(service, /if \(needsSignIn && force !== true\) return/, "automatic refreshes stop while signed out")

// ── Keyboard & UI wiring ─────────────────────────────────────────────────────
assert.match(panel, /event\.key === Qt\.Key_Tab[\s\S]*switchPanel/, "Tab switches bar panels")
assert.match(list, /Key_Escape\) \{\s*panel\.back\(\)/, "Escape clears search, then closes")
assert.match(list, /if \(ctrl\) \{[\s\S]*?else if \(shift\) \{[\s\S]*?else \{\s*panel\.activate\(\)/, "Enter / Shift+Enter / Ctrl+Enter")
assert.match(list, /panel\.commitQuery\(\)/, "Enter acts on the live query, not a stale debounce")
assert.match(panel, /if \(Model\.primaryCopyField\(target\)\) copy\(target, "password"\)\s*else openDetail\(target\)/, "Enter copies logins and opens other types when not autofilling")
assert.match(detail, /event\.key === Qt\.Key_Space\)[\s\S]*toggleReveal/, "Space reveals the selected secret")
assert.match(generator, /pass\.generate\(options\)/)
assert.match(panel, /setCenterHoverRevealSuppressed\(value\)/, "uses the bar API setter, not a read-only property")
assert.ok(!/\.centerHoverRevealSuppressed\s*=/.test(allQml), "never assigns the read-only bar property")
assert.match(service, /Model\.openableUrl\(url\)/, "only web URLs reach xdg-open")
for (const file of ["ItemRow.qml", "Favicon.qml"]) assert.match(read(file), /asynchronous: true|Favicon \{/, file + " loads icons off the UI thread")

// ── Omarchy UI safety & conventions ──────────────────────────────────────────
assert.ok(!/(?<!Commons\.)\bColor\.(foreground|urgent|accent|background|popups|menu)\b/.test(allQml), "all Color references use Commons.Color")
assert.match(read("BarWidget.qml"), /ShellIpc\s*\{/, "BarWidget uses ShellIpc instead of raw IpcHandler")
assert.match(read("AutofillService.qml"), /WlrKeyboardFocus\.None/, "floating autofill pill never steals keyboard focus")
for (const file of qmlFiles) {
  const src = read(file)
  const bareDur = src.match(/duration:\s*\d+/g)
  assert.strictEqual(bareDur, null, file + " uses Style.duration(...) instead of bare ms: " + bareDur)
}
// Every Text element displaying dynamic/untrusted data must set PlainText (or explicitly StyledText with escaping).
for (const file of ["DetailPage.qml", "ListPage.qml", "StatusPage.qml", "Header.qml", "HintBar.qml", "ItemRow.qml", "QuickFillOverlay.qml", "AutofillService.qml"]) {
  const src = read(file)
  const re = /\bText\s*\{/g
  let m
  while ((m = re.exec(src)) !== null) {
    let depth = 0
    let i = m.index + m[0].length - 1
    for (; i < src.length; i++) {
      if (src[i] === "{") depth++
      else if (src[i] === "}" && --depth === 0) break
    }
    const blk = src.slice(m.index, i + 1)
    assert.match(blk, /textFormat:\s*Text\.PlainText/, file + " has a Text without textFormat: Text.PlainText:\n" + blk.slice(0, 180))
  }
}

// ── Passkeys ─────────────────────────────────────────────────────────────────
const autofill = read("AutofillService.qml")
const overlay = read("QuickFillOverlay.qml")
const header = read("Header.qml")
const row = read("ItemRow.qml")
const uhid = read("passkey_uhid.py")
const store = read("passkey_store.py")
const FINGERPRINT = String.fromCodePoint(0xF0237)
const passkeyMeta = fetchPy.match(/def passkey_metadata[\s\S]*?\n    return count, domains/)
assert.ok(passkeyMeta, "fetch.py reduces passkeys in one place")
assert.ok(!/"content"|credential_id|user_handle|key_id|user_name/.test(passkeyMeta[0]), "the cache extractor never reads key material or account names")
assert.match(row, new RegExp('visible: root\\.passkey[\\s\\S]{0,80}text: "' + FINGERPRINT + '"'), "passkey items carry a quiet fingerprint mark")
assert.match(overlay, /ItemRow \{/, "the overlay lists items with the same row, marks included")
assert.match(detail, /fieldRow\.passkey/, "the detail page renders passkey rows")
assert.match(service, /execDetached\(\["timeout", "10s", "python3", pluginFile\("passkey_uhid\.py"\), "--refresh"\]\)/, "a sync can refresh the authenticator index")
assert.match(service, /if \(_fetchForced \|\| Model\.passkeySignature\(items\) !== _fetchPasskeys\) refreshPasskeyIndex\(\)/, "the index is refreshed after a sync that changed a passkey")
assert.ok(uhid.indexOf("_client_status = client_command(sys.argv[1:])") < uhid.indexOf("from fido2 import cbor"), "client commands run before the crypto imports")
assert.match(uhid, /if str\(msg\.get\("action"\) or ""\)\.lower\(\) == "refresh":[\s\S]{0,260}return\n        req_id/, "a refresh never answers a pending prompt")
const noMatch = uhid.slice(uhid.indexOf("        if not matches:"), uhid.indexOf("        # Silent pre-flight probe"))
assert.ok(noMatch.length > 0, "the no-match branch is where it is expected")
assert.strictEqual(noMatch.split("return CTAP2_ERR_NO_CREDENTIALS").length - 1, 1, "only one path reports no credentials")
assert.match(noMatch, /if not up_opt:[\s\S]*?return CTAP2_ERR_NO_CREDENTIALS, None[\s\S]*?if cancel_ev\.wait\(timeout=CONFIRM_TIMEOUT_S\):\s*return CTAP2_ERR_KEEPALIVE_CANCEL, None/,
  "only silent probes report no credentials; interactive requests wait for the browser's cancel")
assert.match(uhid, /CTAP2 handler error: \{type\(exc\)\.__name__\}/, "a signing failure logs its type, never its message")
assert.ok(!/"--share-id",|"--item-id",/.test(store + uhid + fetchPy + feedPy + read("autofill.py")), "ids are always joined to their flag")
assert.match(store, /"--filter-state", "active"/, "trashed logins never sign in")

// ── Pins & search ────────────────────────────────────────────────────────────
assert.match(service, /function togglePin\(item\)[\s\S]*?pinChangedAt: Date\.now\(\)[\s\S]*?shareState\(\)/, "a pin is stamped and shared at once")
assert.match(list, /ctrl && !shift && event\.key === Qt\.Key_P\) \{\s*panel\.togglePin\(\)/, "Ctrl+P pins from the list")
assert.match(overlay, /ctrl && !alt && !shift && event\.key === Qt\.Key_P\) \{\s*root\.togglePin\(\)/, "Ctrl+P pins from Quick Fill")
assert.match(detail, /\(ctrl && event\.key === Qt\.Key_P\) \|\| \(!ctrl && event\.text === "p"\)/, "Ctrl+P (or p) pins from the detail page")
assert.match(header, /panel\.page === "detail"[\s\S]{0,260}onClicked: panel\.togglePin\(panel\.selectedItem\)/, "the detail header has a pin button")
for (const src of [panel, overlay])
  assert.match(src, /\{ title: "Suggested", items: suggested \},\s*\{ title: "Pinned", items: pinned \}/, "Pinned sits under Suggested, above the rest")

// ── Floating bar ─────────────────────────────────────────────────────────────
assert.match(autofill, /WheelHandler \{[\s\S]{0,220}root\.handlePillWheel\(event\)/, "scrolling the bar cycles matches")
assert.match(autofill, /function cyclePill\(step\)[\s\S]*?passkeyIdx = [\s\S]*?matchIdx = /, "the wheel steps through passkey accounts and logins")
assert.match(autofill, /onClicked: root\.openQuickFill\(\)/, "+N still opens Quick Fill")
assert.match(autofill, /SequentialAnimation on opacity \{[\s\S]{0,260}Style\.duration\(900\) > 0[\s\S]{0,400}duration: Style\.duration\(900\)/, "the fingerprint glyph breathes only while animations are on")
assert.match(autofill, /running: root\.pillVisible && root\._dispPasskey && root\._dispPasskeyFp/, "it pulses only while the reader waits for a touch")
assert.match(autofill, /execDetached\(\["omarchy-shell", "-q", "io\.github\.cempack\.proton-pass", "saveGenerated"\]\)/, "the save request carries no payload")
assert.match(autofill, /function takePendingSave\(\) \{\s*var pending = pendingSave\s*dismissSaveOffer\(\)\s*return pending/, "the generated password is handed over once, then forgotten")
assert.match(autofill, /function dismissSaveOffer\(\) \{[\s\S]{0,120}pendingSave = null/, "dismissing drops the generated password")
assert.match(autofill, /id: saveOfferTimer\s*interval: 12000\s*onTriggered: root\.saveOfferExpired\(\)/, "the save offer lasts 12 seconds")
assert.match(autofill, /Component\.onDestruction: \{\s*dismissSaveOffer\(\)/, "a reload drops the generated password")
for (const ipc of autofill.match(/execDetached\(\[[^\]]*\]\)/g) || [])
  assert.ok(!/password|pendingSave|pwd|generated(?!")/i.test(ipc.replace("saveGenerated", "")), "no secret is passed on a command line: " + ipc)
assert.match(read("BarWidget.qml"), /shell\.serviceFor\(root\.moduleName\)[\s\S]{0,200}service\.takePendingSave\(\)/, "the bar widget collects the password in-process")
assert.match(panel, /function openCreateWith\(title, password\)[\s\S]{0,200}createPage\.prepare\(/, "the panel opens on the new-login form")
assert.match(autofill, /function sendPasskeySelection\(\)[\s\S]{0,120}req\.selectable !== true\) return/, "account switches are only sent to a daemon that understands them")
assert.ok(!/"(Password|Login|Email|2FA code|Alias) filled"/.test(allQml), "no success toast after a fill")
// The automatic bar may show an email, never a raw username.
assert.ok(!/_dispSecondary = [^\n]*\.username/.test(autofill), "the floating bar never shows a raw username")
assert.ok(!/_dispPrimary = [^\n]*(username|password)/i.test(autofill.replace(/"[^"\n]*"/g, '""')), "the floating bar never shows a credential as its title")

// ── UX guarantees ────────────────────────────────────────────────────────────
const hint = read("HintBar.qml")
assert.match(autofill, /function flash\(tone, text, durationMs\) \{[\s\S]{0,120}flashTone = [\s\S]{0,80}flashText = /, "a flash sets its tone before its text, so the icon matches the message")
assert.match(list, /id: emptyState[\s\S]*?Button \{[\s\S]*?panel\.openCreate\(""\)/, "an empty list offers a next step")
assert.match(overlay, /if \(root\.blocked && root\.needsPanel\) root\.openPanel\(\)/, "Enter on a signed-out Quick Fill opens the panel")
assert.match(overlay, /execDetached\(\["omarchy-shell", "-q", "io\.github\.cempack\.proton-pass", "open"\]\)/)
assert.ok(!/toUpperCase\(\)/.test(detail + list + header + hint), "section headers are sentence case, like the rest of the shell")
assert.ok(!/font\.bold: (root|actRow)\.hasCursor/.test(row + overlay), "the cursor row does not change weight (it reflowed the title)")
assert.match(detail, /opacity: fieldRow\.hasCursor \? 1 : 0/, "the copy button shows on the row under the cursor only")
assert.match(detail, /readonly property string itemIdentity: Model\.itemKey\(item\)/, "pinning the open item keeps what was revealed")
assert.match(header, /Favicon \{\s*visible: root\.detailPage/, "the detail header carries the item's icon")
assert.match(hint, /if \(Model\.inspectorHasSecret\(pass\.inspector\)\) detail\.push\(\["Space", "reveal"\]\)/, "hints only list what the open item can do")

for (const src of [panel, overlay, autofill])
  assert.match(src, /Model\.wantsTotpHandoff\(/, "every fill path uses the same 2FA handoff rule")
assert.match(service, /appChoices = Model\.rememberAppChoice\(appChoices, target, item, Date\.now\(\)\)/, "every item fill remembers the account for that app")
assert.match(autofill, /Model\.applyAppChoice\(Model\.matchItemsForApp\(cachedItems, activeField, fieldKind\), cachedItems, cachedChoices, activeField\)/, "the bar offers the remembered account first")
assert.match(autofill, /readonly property bool handoffActive: handoffItem !== null && handoffTarget !== null && !onLoginField/, "the 2FA bar steps aside on login fields")

// ── Imports ──────────────────────────────────────────────────────────────────
for (const file of qmlFiles) {
  const src = read(file)
  if (/^\s*(FileView|Process|SplitParser|IpcHandler)\s*\{/m.test(src))
    assert.match(src, /^import Quickshell\.Io$/m, file + " uses Quickshell.Io types without importing the module")
  if (/\bWlrLayershell\.|\bToplevelManager\./.test(src))
    assert.match(src, /^import Quickshell\.Wayland$/m, file + " uses Wayland types without importing the module")
}

// ── Manifest ─────────────────────────────────────────────────────────────────
assert.strictEqual(manifest.entryPoints.barWidget, "BarWidget.qml")
assert.strictEqual(manifest.entryPoints.overlay, "QuickFillOverlay.qml")
assert.strictEqual(manifest.entryPoints.service, "AutofillService.qml")
assert.deepStrictEqual(manifest.kinds, ["bar-widget", "overlay", "service"])
for (const file of qmlFiles) assert.ok(read(file).trim().length > 0, file)

console.log("ok")
