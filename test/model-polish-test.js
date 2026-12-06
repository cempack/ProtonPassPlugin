#!/usr/bin/env node
"use strict"

// Passkey metadata, pinned items, acronym / abbreviation search, the shared
// clipboard deadline and the in-memory password strength helper.

const assert = require("assert")
const fs = require("fs")
const path = require("path")

const SOURCE = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8")
const NAMES = Array.from(SOURCE.matchAll(/^function ([A-Za-z0-9_]+)\(/gm), function (m) { return m[1] })
const Model = new Function(SOURCE + "\nreturn { " + NAMES.join(", ") + " }\n")()

const titles = function (list) { return list.map(function (item) { return item.title }) }
const login = function (id, title, extra) {
  return Object.assign({ id: id, shareId: "p", title: title, itemType: "login", urls: [] }, extra || {})
}

// ── Passkey metadata ──────────────────────────────────────────────────────────
const fetched = Model.parseFetchResult(JSON.stringify({ ok: true, items: [
  { id: "ms", share_id: "p", title: "Work account", item_type: "login", complete: true,
    has_passkey: true, passkey_count: 2, passkey_domains: ["login.microsoft.com", "LOGIN.MICROSOFT.COM", "bad domain", 7, "github.com"] },
  { id: "plain", share_id: "p", title: "Plain", item_type: "login", complete: true },
  { id: "note", share_id: "p", title: "A note", item_type: "note", has_passkey: true, passkey_domains: ["x.example"] }
] })).items
assert.strictEqual(fetched[0].hasPasskey, true)
assert.strictEqual(fetched[0].passkeyCount, 2)
assert.deepStrictEqual(fetched[0].passkeyDomains, ["login.microsoft.com", "github.com"], "domains are validated and deduplicated")
assert.strictEqual(fetched[1].hasPasskey, false)
assert.deepStrictEqual(fetched[1].passkeyDomains, [])
assert.strictEqual(fetched[2].hasPasskey, false, "only logins carry passkeys")
assert.strictEqual(Model.normalizeItem({ id: "x", item_type: "login", passkey_domains: ["a.example"] }, "").passkeyCount, 1)
assert.strictEqual(
  Model.normalizeItem({ id: "x", item_type: "login", passkey_domains: Array.from({ length: 60 }, function (_, i) { return "s" + i + ".example" }) }, "").passkeyDomains.length,
  16, "the domain list is bounded")

// The cache keeps passkey metadata, and only for items that have one.
const cache = Model.serializeCache("me@example.com", 5, fetched, 0)
assert.deepStrictEqual(cache.items[0].passkeyDomains, ["login.microsoft.com", "github.com"])
assert.strictEqual(cache.items[0].passkeyCount, 2)
assert.ok(!("hasPasskey" in cache.items[1]) && !("passkeyDomains" in cache.items[1]))
const reloaded = Model.parseCache(JSON.stringify(cache)).items
assert.strictEqual(reloaded[0].hasPasskey, true)
assert.deepStrictEqual(reloaded[0].passkeyDomains, ["login.microsoft.com", "github.com"])
assert.ok(!/credential|private|user_handle|key_id/i.test(JSON.stringify(cache)), "no key material in the cache")

// Filter tab: present only when a passkey exists, right after 2FA.
assert.deepStrictEqual(Model.filterChips(fetched, "").map(function (c) { return c.key + ":" + c.count }), ["all:3", "passkey:1", "login:2", "note:1"])
assert.ok(!Model.filterChips([fetched[1], fetched[2]], "").some(function (c) { return c.key === "passkey" }))
assert.strictEqual(Model.filterLabel("passkey"), "Passkeys")
assert.strictEqual(Model.filterGlyph("passkey").codePointAt(0), 0xF0237)
assert.deepStrictEqual(titles(Model.filterItems(fetched, "passkey", "")), ["Work account"])
assert.strictEqual(Model.nextFilter(Model.filterChips(fetched, ""), "all", 1), "passkey")

// Search and app / SSO matching answer to passkey domains.
assert.deepStrictEqual(titles(Model.searchItems(fetched, "microsoft")), ["Work account"])
assert.deepStrictEqual(titles(Model.searchItems(fetched, "passkey")), ["Work account"])
assert.deepStrictEqual(titles(Model.matchItemsForApp(fetched, "github-desktop", "GitHub Desktop", "password")), ["Work account"])
assert.deepStrictEqual(
  titles(Model.matchItemsForApp(fetched, { appClass: "electron", title: "Sign in to your account", ssoProvider: "Microsoft" }, "email")),
  ["Work account"], "an SSO provider matches through the passkey's relying party")
assert.deepStrictEqual(titles(Model.suggestedItems(fetched, "", "Sign in · GitHub", 4)), ["Work account"])
assert.deepStrictEqual(Model.itemHostTokens({ urls: ["https://www.github.com/login"], passkeyDomains: ["github.com", "login.microsoft.com"] }), ["github", "microsoft"])

// A metadata-only refresh keeps the passkey info we already knew.
const bare = Model.normalizeItem({ id: "ms", share_id: "p", title: "Work account", item_type: "login" }, "")
const keptPasskey = Model.mergeCached(bare, Object.assign({}, fetched[0], { previewed: true }))
assert.strictEqual(keptPasskey.hasPasskey, true)
assert.deepStrictEqual(keptPasskey.passkeyDomains, ["login.microsoft.com", "github.com"])
const removed = Model.mergeCached(Object.assign({}, bare, { previewed: true }), fetched[0])
assert.strictEqual(removed.hasPasskey, false, "a complete listing without passkeys clears them")

// The authenticator index is rebuilt only when a passkey could have changed.
const sig = Model.passkeySignature(fetched)
assert.ok(sig.indexOf("p/ms") === 0)
assert.strictEqual(Model.passkeySignature([fetched[1], fetched[2]]), "")
assert.strictEqual(Model.passkeySignature(fetched.slice().reverse()), sig, "order does not matter")
assert.notStrictEqual(Model.passkeySignature([Model.withChanges(fetched[0], { modifyTime: "2026-12-01T00:00:00" })]), sig)
assert.notStrictEqual(Model.passkeySignature([Model.withChanges(fetched[0], { passkeyCount: 3 })]), sig)
assert.strictEqual(Model.passkeySignature([Model.withChanges(fetched[0], { lastUsedAt: 99, pinned: true })]), sig, "local state is ignored")

// The inspector lists relying parties and accounts, never key material.
const inspected = Model.parseItemInspector(JSON.stringify({ item: { id: "i", content: { title: "GitHub", content: { Login: {
  username: "octo", password: "PASSWORD-SECRET", urls: ["https://github.com"],
  passkeys: [
    { rp_id: "GitHub.com", domain: "github.com", user_name: "octo", key_id: "KEY-ID-SECRET", credential_id: [1, 2], user_handle: [3], content: [222, 173] },
    { domain: "login.microsoft.com", content: [1] },
    { rp_name: "no domain", content: [2] },
    "junk"
  ]
} } } } }))
const passkeySection = inspected.sections.filter(function (s) { return s.title === "Passkeys" })[0]
assert.ok(passkeySection, "logins with passkeys get a Passkeys section")
assert.deepStrictEqual(passkeySection.fields.map(function (f) { return f.label + "=" + f.value }), ["Passkey · octo=github.com", "Passkey=login.microsoft.com"])
assert.ok(passkeySection.fields.every(function (f) { return f.kind === "passkey" && f.field === "" && f.revealable === false }))
assert.ok(!/KEY-ID-SECRET|credential|user_handle|222/.test(JSON.stringify(passkeySection)))
assert.ok(!Model.parseItemInspector(JSON.stringify({ id: "i", content: { title: "T", content: { Login: { passkeys: [] } } } }))
  .sections.some(function (s) { return s.title === "Passkeys" }))

// ── Pins ──────────────────────────────────────────────────────────────────────
const a = login("a", "Zeta")
const b = login("b", "alpha", { pinned: true, pinChangedAt: 200 })
const c = login("c", "Éclair", { pinned: true, pinChangedAt: 100 })
assert.deepStrictEqual(titles(Model.pinnedItems([a, b, c])), ["alpha", "Éclair"], "pinned items sort A–Z, accents folded")
assert.deepStrictEqual(Model.pinnedItems(null), [])

// Pins survive a sync, and the most recent toggle wins between instances.
const synced = Model.mergeItemLists([b], [login("b", "alpha renamed")])
assert.strictEqual(synced[0].pinned, true)
assert.strictEqual(synced[0].pinChangedAt, 200)
assert.strictEqual(synced[0].title, "alpha renamed")
const unpinnedLater = Model.mergeCached(Object.assign({}, b, { pinned: false, pinChangedAt: 300 }), b)
assert.strictEqual(unpinnedLater.pinned, false, "a newer unpin from the cache beats an older pin in memory")
const staleCache = Model.mergeCached(b, Object.assign({}, b, { pinned: false, pinChangedAt: 300 }))
assert.strictEqual(staleCache.pinned, false, "an older cache entry cannot re-pin")
assert.strictEqual(staleCache.pinChangedAt, 300)
const partial = Model.mergePartialItemLists([b, login("d", "Other vault", { shareId: "w", pinned: true, pinChangedAt: 5 })], [login("b", "alpha")], ["w"])
assert.deepStrictEqual(partial.map(function (i) { return i.pinned }), [true, true], "a failed vault keeps its pins")

// The cache round-trips pins and omits the keys for never-pinned items.
const pinCache = Model.serializeCache("", 1, [a, b, Object.assign({}, c, { pinned: false, pinChangedAt: 400 })], 0)
assert.ok(!("pinned" in pinCache.items[0]) && !("pinChangedAt" in pinCache.items[0]))
assert.deepStrictEqual([pinCache.items[1].pinned, pinCache.items[1].pinChangedAt], [true, 200])
assert.deepStrictEqual([pinCache.items[2].pinned, pinCache.items[2].pinChangedAt], [false, 400], "an unpin is remembered so it can win later merges")
const pinLoaded = Model.parseCache(JSON.stringify(pinCache)).items
assert.deepStrictEqual(pinLoaded.map(function (i) { return i.pinned }), [false, true, false])
assert.strictEqual(Model.normalizeItem({ id: "x", pinned: true }, "").pinChangedAt, 1, "a pin without a timestamp still survives a sync")
assert.strictEqual(Model.normalizeItem({ id: "x", pinned: "yes", pinChangedAt: -4 }, "").pinned, false)

// Sections: Suggested, then Pinned, then the rest; a pinned item is listed once.
const sections = Model.buildListRows([
  { title: "Suggested", items: [a] },
  { title: "Pinned", items: Model.pinnedItems([a, b, c]) },
  { title: "Recent", items: [a, b, c] }
])
assert.deepStrictEqual(sections.rows.map(function (r) { return r.kind === "header" ? "#" + r.title : r.item.title }),
  ["#Suggested", "Zeta", "#Pinned", "alpha", "Éclair"])
assert.strictEqual(Model.cursorIndexOf(sections, c), 2)
assert.strictEqual(Model.cursorIndexOf(sections, Object.assign({}, c, { pinned: false })), 2, "the cursor follows an item by key, not identity")
assert.strictEqual(Model.cursorIndexOf(sections, login("nope", "x")), -1)
assert.strictEqual(Model.cursorIndexOf(null, c), -1)
assert.strictEqual(Model.cursorIndexOf(sections, null), -1)

// ── Acronym & abbreviation search ─────────────────────────────────────────────
const vault = [
  login("1", "GitHub", { urls: ["https://github.com"] }),
  login("2", "Proton Pass", { urls: ["https://pass.proton.me"] }),
  login("3", "Microsoft", { urls: ["https://login.live.com"] }),
  login("4", "Lighthouse", { username: "hugh" }),
  login("5", "PayPal"),
  login("6", "Amazon Web Services", { urls: ["https://aws.amazon.com"] }),
  login("7", "Apps", { username: "pp-admin" }),
  login("8", "Mastodon"),
  login("9", "YouTube")
]
assert.deepStrictEqual(titles(Model.searchItems(vault, "gh")), ["Lighthouse", "GitHub"], "a literal hit always outranks an acronym")
assert.deepStrictEqual(titles(Model.searchItems(vault, "pp")), ["Apps", "Proton Pass", "PayPal"], "literal first, then word initials in input order")
assert.deepStrictEqual(titles(Model.searchItems(vault, "ms")), ["Microsoft", "Mastodon"], "abbreviations match in order from the first letter")
assert.deepStrictEqual(titles(Model.searchItems(vault, "yt")), ["YouTube"])
assert.deepStrictEqual(titles(Model.searchItems(vault, "aws")), ["Amazon Web Services"], "a literal host hit is not treated as loose")
assert.deepStrictEqual(titles(Model.searchItems(vault, "awsr")), [], "an acronym must be a prefix of the initials")
assert.deepStrictEqual(titles(Model.searchItems(vault, "mcrsft")), ["Microsoft"])
assert.deepStrictEqual(titles(Model.searchItems(vault, "icrosoft")), ["Microsoft"], "substrings still match literally")
assert.deepStrictEqual(titles(Model.searchItems(vault, "crsft")), [], "abbreviations are anchored to the start of a word")
assert.deepStrictEqual(titles(Model.searchItems(vault, "hugh pp")), [], "every term must still match")
assert.deepStrictEqual(titles(Model.searchItems(vault, "gh hugh")), ["Lighthouse"], "a loose term never crosses into another item")
assert.deepStrictEqual(titles(Model.searchItems(vault, "proton pp")), ["Proton Pass"])
assert.deepStrictEqual(titles(Model.searchItems(vault, "y")), ["YouTube", "PayPal"], "one letter is never fuzzy")
assert.deepStrictEqual(titles(Model.searchItems(vault, "q")), [])
assert.doesNotThrow(function () { Model.searchItems(vault, "g+ (h") })

// Loose scores stay strictly under the weakest literal score, however many terms.
const literalWeak = Model.searchScore(vault[3], ["hugh"], "hugh")
const looseBest = Model.searchScore(vault[1], ["pp", "pp", "pp", "pp", "pp", "pp"], "pp pp pp pp pp pp")
assert.strictEqual(literalWeak, 3)
assert.ok(looseBest > 0 && looseBest < 1, "loose totals are scaled below 1")
assert.ok(Model.searchScore(vault[1], ["proton", "pp"], "proton pp") < literalWeak, "one loose term demotes the whole item")
assert.deepStrictEqual(Model.titleWords("GitHub Enterprise-Cloud v2"), ["git", "hub", "enterprise", "cloud", "v2"])
assert.deepStrictEqual(Model.titleWords("AWSConsole"), ["aws", "console"])
assert.deepStrictEqual(Model.titleWords(""), [])
assert.strictEqual(Model.isAnchoredSubsequence("ms", "microsoft"), true)
assert.strictEqual(Model.isAnchoredSubsequence("ms", "ms"), false, "an identical word is a literal match, not an abbreviation")
assert.strictEqual(Model.isAnchoredSubsequence("sm", "microsoft"), false)

// ── Shared clipboard deadline ─────────────────────────────────────────────────
assert.deepStrictEqual(Model.clipboardState(1000, 500), { clearAt: 1000, setAt: 500 })
assert.deepStrictEqual(Model.clipboardState("x", -1), { clearAt: 0, setAt: 0 })
assert.deepStrictEqual(Model.clipboardState(5000, 0), { clearAt: 0, setAt: 0 }, "a deadline without a timestamp is ignored")
assert.deepStrictEqual(Model.clipboardState(10 * 3600 * 1000, 1000), { clearAt: 301000, setAt: 1000 }, "a forged far-future deadline is capped at the maximum delay")
assert.strictEqual(Model.clipboardSecondsLeft(31000, 1000), 30)
assert.strictEqual(Model.clipboardSecondsLeft(31000, 30100), 1)
assert.strictEqual(Model.clipboardSecondsLeft(31000, 31000), 0)
assert.strictEqual(Model.clipboardSecondsLeft(0, 1000), 0)
assert.strictEqual(Model.clipboardSecondsLeft("soon", 1000), 0)
const clipCache = Model.serializeCache("", 1, [], 0, null, { clearAt: 9000, setAt: 4000 })
assert.deepStrictEqual([clipCache.clipboardClearAt, clipCache.clipboardSetAt], [9000, 4000])
assert.deepStrictEqual(Model.parseCache(JSON.stringify(clipCache)).clipboard, { clearAt: 9000, setAt: 4000 })
assert.ok(!("clipboardClearAt" in Model.serializeCache("", 1, [], 0)), "nothing is written until a secret was copied")
assert.deepStrictEqual(Model.parseCache("{}").clipboard, { clearAt: 0, setAt: 0 })
assert.deepStrictEqual(Model.parseCache("nope").clipboard, { clearAt: 0, setAt: 0 })

// ── Password strength ─────────────────────────────────────────────────────────
const label = function (value) { return Model.passwordStrength(value).label }
assert.deepStrictEqual(Model.passwordStrength(""), { level: -1, label: "", bits: 0 })
assert.deepStrictEqual(Model.passwordStrength(null), { level: -1, label: "", bits: 0 })
for (const weak of ["password", "Password123!", "P@ssw0rd!2024", "123456789012", "aaaaaaaaaaaaaaaa", "abababababababababab",
  "aB3$aB3$aB3$aB3$", "19841984", "qwertyuiop", "abcdefghijkl", "x", "hunter2", "letmein2024", "Summer1"])
  assert.strictEqual(label(weak), "Weak", weak)
for (const fair of ["Summer2024!", "k3Yb0ard", "tr0ub4dor", "Tr0ub4dor&3"])
  assert.strictEqual(label(fair), "Fair", fair)
for (const good of ["Tr0ub4dor&3x", "c7#Lq9!wZp2"])
  assert.strictEqual(label(good), "Good", good)
for (const strong of ["v9$Kq2!mZx7#Lp4@Wd8^", "correct-horse-battery-staple", "Xk29!mPq#7LwZs4v"])
  assert.strictEqual(label(strong), "Strong", strong)
assert.strictEqual(Model.repeatedBlockLength(Array.from("abcabcabc")), 3)
assert.strictEqual(Model.repeatedBlockLength(Array.from("abcabcabd")), 0)
assert.strictEqual(Model.passwordStrength("x".repeat(100000)).label, "Weak", "very long values are scored on a bounded prefix")
assert.ok(Model.passwordStrength("aB3$aB3$aB3$aB3$").bits < Model.passwordStrength("aB3$xY7!qW9@eR5#").bits, "few distinct characters are worth less")
assert.strictEqual(Model.passwordStrength("пароль-для-входа-2026").level >= 2, true, "non-ASCII passwords are scored, not rejected")
assert.strictEqual(typeof Model.passwordStrength(12345678).label, "string")

assert.strictEqual(Model.isPasswordField({ id: "password", kind: "secret" }), true)
assert.strictEqual(Model.isPasswordField({ id: "Wi-Fi.Router password", label: "Router password", kind: "secret" }), true)
assert.strictEqual(Model.isPasswordField({ id: "number", label: "Number", kind: "secret" }), false)
assert.strictEqual(Model.isPasswordField({ id: "pin", label: "PIN", kind: "secret" }), false)
assert.strictEqual(Model.isPasswordField({ id: "password", label: "Password", kind: "text" }), false)
assert.strictEqual(Model.isPasswordField(null), false)

// ── Copy and labels ───────────────────────────────────────────────────────────
assert.strictEqual(Model.filterNoun("totp"), "2FA items")
assert.strictEqual(Model.filterNoun("wifi"), "Wi-Fi networks")
assert.strictEqual(Model.filterNoun("ssh-key"), "SSH keys")
assert.strictEqual(Model.filterNoun("all"), "items")
for (const key of ["totp", "passkey", "login", "alias", "note", "credit-card", "identity", "ssh-key", "wifi", "custom"])
  assert.ok(Model.filterNoun(key) !== "items", key + " has its own noun")
assert.strictEqual(Model.filterGlyph("all"), Model.itemTypeGlyph("login"))
assert.strictEqual(Model.itemMeta({ itemType: "login", vaultName: "Personal", urls: ["https://www.github.com/login"] }), "Login · Personal · github.com")
assert.strictEqual(Model.itemMeta({ itemType: "wifi", vaultName: "" }), "Wi-Fi")
assert.strictEqual(Model.itemMeta({ itemType: "note", vaultName: "Note" }), "Note", "a vault named like the type is not repeated")
assert.strictEqual(Model.itemMeta(null), "")
assert.strictEqual(Model.inspectorHasSecret(inspected), true)
assert.strictEqual(Model.inspectorHasSecret({ sections: [{ fields: [{ kind: "text" }, { kind: "note" }] }] }), false)
assert.strictEqual(Model.inspectorHasSecret(null), false)
assert.strictEqual(Model.sectionHeaderFor(inspected, 0, "Login"), "", "the first header is dropped when it repeats the type")
assert.strictEqual(Model.sectionHeaderFor(inspected, 1, "Passkeys"), "Passkeys")
assert.strictEqual(Model.sectionHeaderFor(inspected, 1, "Login"), "Login")
assert.strictEqual(Model.sectionHeaderFor({ itemType: "identity" }, 0, "Personal"), "Personal")
assert.strictEqual(Model.sectionHeaderFor(null, 0, "Login"), "Login")

// ── Remembered account per app, and the 2FA handoff rule ──────────────────────
const teams = { appClass: "teams-for-linux", title: "Sign in to your account", ssoProvider: "Microsoft" }
const discordWin = { appClass: "discord", title: "Discord" }
assert.strictEqual(Model.appChoiceKey(teams), "microsoft", "a sign-in provider is the key, whatever app shows it")
assert.strictEqual(Model.appChoiceKey(discordWin), "discord")
assert.strictEqual(Model.appChoiceKey({}), "")
assert.strictEqual(Model.appChoiceKey(null), "")
const epitech = login("ep", "Epitech", { email: "me@school.example" })
const msMain = login("ms1", "Microsoft", { urls: ["https://login.live.com"] })
let choices = Model.rememberAppChoice({}, teams, epitech, 1000)
assert.deepStrictEqual(choices, { microsoft: { key: "p/ep", at: 1000 } })
assert.deepStrictEqual(titles(Model.applyAppChoice([msMain], [msMain, epitech], choices, teams)), ["Epitech", "Microsoft"],
  "the account picked last time comes first even when matching alone would not find it")
assert.deepStrictEqual(titles(Model.applyAppChoice([msMain, epitech], [msMain, epitech], choices, teams)), ["Epitech", "Microsoft"], "no duplicates")
assert.deepStrictEqual(titles(Model.applyAppChoice([msMain], [msMain, epitech], choices, discordWin)), ["Microsoft"], "other apps are untouched")
assert.deepStrictEqual(titles(Model.applyAppChoice([msMain], [msMain], choices, teams)), ["Microsoft"], "a deleted item is ignored")
assert.deepStrictEqual(Model.applyAppChoice(null, [], choices, teams), [])
choices = Model.rememberAppChoice(choices, teams, msMain, 2000)
assert.strictEqual(choices.microsoft.key, "p/ms1", "the latest pick replaces the old one")
assert.deepStrictEqual(Model.mergeAppChoices({ a: { key: "p/1", at: 5 } }, { a: { key: "p/2", at: 3 }, b: { key: "p/3", at: 1 } }),
  { a: { key: "p/1", at: 5 }, b: { key: "p/3", at: 1 } }, "merging keeps the newest pick per app")
assert.deepStrictEqual(Model.normalizeAppChoices({ ok: { key: "p/1", at: 5 }, bad: { key: "nokey", at: 5 }, old: { key: "p/1", at: -1 }, junk: "x", "": { key: "p/1", at: 1 } }),
  { ok: { key: "p/1", at: 5 } })
assert.deepStrictEqual(Model.normalizeAppChoices([1, 2]), {})
assert.strictEqual(Object.keys(Model.normalizeAppChoices(Object.fromEntries(Array.from({ length: 500 }, function (_, i) { return ["app" + i, { key: "p/" + i, at: 1 }] })))).length, 200, "bounded")
assert.deepStrictEqual(Model.rememberAppChoice({}, {}, epitech, 1), {}, "nothing to remember without an app")
const choiceCache = Model.serializeCache("", 1, [], 0, null, null, choices)
assert.deepStrictEqual(Model.parseCache(JSON.stringify(choiceCache)).appChoices, choices)
assert.ok(!("appChoices" in Model.serializeCache("", 1, [], 0)), "nothing is written before the first fill")
assert.deepStrictEqual(Model.parseCache("{}").appChoices, {})

assert.strictEqual(Model.wantsTotpHandoff({ hasTotp: true }, "password"), true)
assert.strictEqual(Model.wantsTotpHandoff({ hasTotp: true }, "login"), true)
assert.strictEqual(Model.wantsTotpHandoff({ hasTotp: true, hasPasskey: true }, "login"), false, "a passkey item is not followed by a 2FA bar")
assert.strictEqual(Model.wantsTotpHandoff({ hasTotp: true }, "email"), false)
assert.strictEqual(Model.wantsTotpHandoff({ hasTotp: false }, "password"), false)
assert.strictEqual(Model.wantsTotpHandoff(null, "password"), false)

// A cache or feed key named __proto__ is dropped instead of touching the prototype.
assert.deepStrictEqual(Model.normalizeAppChoices(JSON.parse('{"__proto__": {"key": "p/1", "at": 5}, "ok": {"key": "p/2", "at": 5}}')), { ok: { key: "p/2", at: 5 } })
assert.deepStrictEqual(Object.keys(Model.parseTotpFeedLine('{"ok": true, "codes": {"__proto__": {"code": "123456", "period": 30, "expires": 99}}}').codes), [])
const slim = JSON.parse(Model.handoffPayload({ address: "0x1", eligible: true, title: "Secret window title", appClass: "x" }, { id: "i", shareId: "s", username: "octo", email: "o@e.co", urls: ["https://x"] }))
assert.deepStrictEqual(slim, { target: { address: "0x1", eligible: true, isTerminal: false }, item: { id: "i", shareId: "s" } }, "a handoff names the item; it carries no username, email, website or window title")
assert.strictEqual(Model.findItemByKey([epitech, msMain], { id: "ms1", shareId: "p" }), msMain)
assert.strictEqual(Model.findItemByKey([epitech], { id: "nope", shareId: "p" }), null)
assert.strictEqual(Model.findItemByKey([epitech], null), null)

console.log("ok")
