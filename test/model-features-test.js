#!/usr/bin/env node
"use strict"

const assert = require("assert")
const fs = require("fs")
const path = require("path")

const SOURCE = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8")
const NAMES = Array.from(SOURCE.matchAll(/^function ([A-Za-z0-9_]+)\(/gm), function (m) { return m[1] })
const Model = new Function(SOURCE + "\nreturn { " + NAMES.join(", ") + " }\n")()

const items = [
  { id: "1", shareId: "p", title: "GitHub", itemType: "login", urls: ["https://github.com"], username: "octo", hasTotp: true },
  { id: "2", shareId: "p", title: "Gitea", itemType: "login", urls: [] },
  { id: "3", shareId: "p", title: "My notes about git", itemType: "note" },
  { id: "4", shareId: "w", title: "Company card", itemType: "credit-card" },
  { id: "5", shareId: "w", title: "Forge", itemType: "login", urls: ["https://git.example.com"], hasTotp: true }
]
const titles = function (list) { return list.map(function (item) { return item.title }) }

// Search: every term must match, title prefix ranks first, input order breaks ties.
assert.deepStrictEqual(titles(Model.searchItems(items, "git")), ["GitHub", "Gitea", "My notes about git", "Forge"])
assert.deepStrictEqual(titles(Model.searchItems(items, "git octo")), ["GitHub"])
assert.deepStrictEqual(titles(Model.searchItems(items, "  ")), titles(items))
assert.deepStrictEqual(Model.searchItems(items, "zzz"), [])
assert.doesNotThrow(function () { Model.searchItems(items, "c++ (") }, "regex metacharacters are escaped")

// Filters and chips.
const chips = Model.filterChips(items, "")
assert.deepStrictEqual(chips.map(function (c) { return c.key }), ["all", "totp", "login", "note", "credit-card"])
assert.deepStrictEqual(chips.map(function (c) { return c.count }), [5, 2, 3, 1, 1])
assert.deepStrictEqual(Model.filterChips(items, "w").map(function (c) { return c.key + ":" + c.count }), ["all:2", "totp:1", "login:1", "credit-card:1"])
assert.deepStrictEqual(titles(Model.filterItems(items, "totp", "")), ["GitHub", "Forge"])
assert.deepStrictEqual(titles(Model.filterItems(items, "login", "w")), ["Forge"])
assert.deepStrictEqual(titles(Model.filterItems(items, "all", "")), titles(items))
assert.strictEqual(Model.nextFilter(chips, "all", 1), "totp")
assert.strictEqual(Model.nextFilter(chips, "all", -1), "credit-card", "filter cycling wraps")
assert.strictEqual(Model.nextFilter([], "all", 1), "all")
assert.strictEqual(Model.filterLabel("totp"), "2FA")

// List rows skip duplicates across sections and drop empty sections.
const built = Model.buildListRows([
  { title: "Suggested", items: [items[0]] },
  { title: "Empty", items: [] },
  { title: "Recent", items: [items[0], items[1]] }
])
assert.deepStrictEqual(built.rows.map(function (r) { return r.kind + ":" + (r.title || r.item.title) }), [
  "header:Suggested", "item:GitHub", "header:Recent", "item:Gitea"
])
assert.deepStrictEqual(built.items, [1, 3])
assert.deepStrictEqual(built.rows.filter(function (r) { return r.kind === "item" }).map(function (r) { return r.cursor }), [0, 1])
assert.deepStrictEqual(Model.buildListRows([{ title: "", items: items.slice(0, 2) }]).items, [0, 1], "untitled sections add no header")

// Live 2FA.
assert.deepStrictEqual(Model.totpShareIds(items), ["p", "w"])
const feed = Model.parseTotpFeedLine(JSON.stringify({ ok: true, codes: {
  "p/1": { code: "123456", period: 30, expires: 1000 },
  "p/2": { code: "abc", period: 30, expires: 1000 },
  "w/5": { code: "12345678", period: 60, expires: 1020 }
} }))
assert.deepStrictEqual(Object.keys(feed.codes), ["p/1", "w/5"], "malformed codes are dropped")
assert.deepStrictEqual(Model.parseTotpFeedLine(JSON.stringify({ ok: false, status: "unauthenticated" })), { ok: false, status: "unauthenticated", codes: {} })
assert.strictEqual(Model.parseTotpFeedLine("not json"), null)
assert.deepStrictEqual(Model.liveCode(feed.codes, items[0], 990000), { code: "123456", remaining: 10, fraction: 10 / 30 })
assert.strictEqual(Model.liveCode(feed.codes, items[0], 1000000), null, "expired codes are hidden")
assert.strictEqual(Model.liveCode(feed.codes, items[1], 990000), null)
assert.strictEqual(Model.formatCode("123456"), "123 456")
assert.strictEqual(Model.formatCode("12345678"), "1234 5678")

// Generator.
assert.deepStrictEqual(Model.generatorArgs({ length: 4, symbols: false }), [
  "password", "generate", "random", "--length", "8", "--uppercase", "true", "--numbers", "true", "--symbols", "false", "--output", "json"
], "length is clamped to 8..64")
assert.deepStrictEqual(Model.generatorArgs({ mode: "passphrase", words: 99, separator: "rm -rf" }), [
  "password", "generate", "passphrase", "--count", "10", "--separator", "hyphens", "--capitalise", "true", "--numbers", "true", "--output", "json"
], "unknown separators fall back to hyphens")
assert.strictEqual(Model.parseGeneratedPassword('{"password":"a-b-c"}\n'), "a-b-c")
assert.strictEqual(Model.parseGeneratedPassword("plain\n"), "plain")
assert.strictEqual(Model.parseGeneratedPassword("{broken"), "")
assert.strictEqual(Model.parseGeneratedPassword("two\nlines"), "")
const weak = Model.generatorStrength({ length: 8, uppercase: false, numbers: false, symbols: false })
const strong = Model.generatorStrength({ length: 32 })
assert.ok(weak.level < strong.level)
assert.strictEqual(strong.label, "Excellent")
assert.ok(Model.generatorStrength({ mode: "passphrase", words: 6 }).bits > Model.generatorStrength({ mode: "passphrase", words: 4 }).bits)

// URLs handed to xdg-open must be web addresses.
assert.strictEqual(Model.openableUrl("github.com/login"), "https://github.com/login")
assert.strictEqual(Model.openableUrl("http://intranet"), "http://intranet")
for (const bad of ["", "javascript:alert(1)", "file:///etc/passwd", "ftp://x", "has space.com", "https://"])
  assert.strictEqual(Model.openableUrl(bad), "", bad)
assert.strictEqual(Model.primaryUrl({ urls: ["android://app", "example.org"] }), "https://example.org")
assert.strictEqual(Model.primaryUrl({}), "")

// Merging: fresh listings win, local usage and known login details survive a metadata-only refresh.
const cached = { id: "1", shareId: "p", title: "Old", username: "octo", urls: ["https://github.com"], hasTotp: true, previewed: true, lastUsedAt: 50 }
const freshComplete = { id: "1", shareId: "p", title: "New", username: "", urls: [], hasTotp: false, previewed: true, lastUsedAt: 0 }
const freshBare = { id: "1", shareId: "p", title: "New", username: "", urls: [], hasTotp: false, previewed: false, lastUsedAt: 0 }
assert.deepStrictEqual(Model.mergeCached(freshComplete, cached), Object.assign({}, freshComplete, { lastUsedAt: 50 }))
const keptDetails = Model.mergeCached(freshBare, cached)
assert.strictEqual(keptDetails.title, "New")
assert.strictEqual(keptDetails.username, "octo")
assert.strictEqual(keptDetails.hasTotp, true)
const changed = Model.withChanges(cached, { title: "X" })
assert.strictEqual(changed.title, "X")
assert.strictEqual(cached.title, "Old", "withChanges does not mutate")

// Fetch results built from sanitized items carry the 2FA flag and full details.
const fetched = Model.parseFetchResult(JSON.stringify({ ok: true, items: [
  { id: "x", share_id: "p", title: "T", item_type: "login", username: "u", urls: ["https://t.example"], has_totp: true, complete: true, vault_name: "Personal" }
] }))
assert.strictEqual(fetched.items[0].hasTotp, true)
assert.strictEqual(fetched.items[0].previewed, true)
assert.strictEqual(fetched.items[0].username, "u")

assert.strictEqual(Model.fieldLabel("password"), "Password")
assert.strictEqual(Model.fieldLabel("api_key"), "Api_key")

// Brief single-line list subtitles.
assert.strictEqual(Model.itemBriefSubtitle({ title: "GitHub", itemType: "login", username: "octo", email: "o@e.co", urls: ["https://github.com"], vaultName: "Personal" }, false), "octo")
assert.strictEqual(Model.itemBriefSubtitle({ title: "GitHub", itemType: "login", username: "", email: "o@e.co", urls: ["https://github.com"], vaultName: "Personal" }, false), "o@e.co")
assert.strictEqual(Model.itemBriefSubtitle({ title: "Work VPN", itemType: "login", username: "", email: "", urls: ["https://vpn.corp.io"], vaultName: "Work" }, true), "vpn.corp.io")
assert.strictEqual(Model.itemBriefSubtitle({ title: "SSH", itemType: "ssh-key", vaultName: "Work" }, true), "SSH key · Work")

// Browser exclusion and autofill action selection.
assert.strictEqual(Model.isBrowserWindow({ appClass: "brave-origin", tags: ["chromium-based-browser*"] }), true)
assert.strictEqual(Model.isBrowserWindow({ appClass: "brave-x.com__-Default", tags: [] }), true)
assert.strictEqual(Model.isBrowserWindow({ appClass: "firefox", tags: [] }), true)
assert.strictEqual(Model.isBrowserWindow({ appClass: "antigravity", tags: ["omarchy-titlebar*"] }), false)
assert.strictEqual(Model.isBrowserWindow({ appClass: "signal", tags: [] }, "signal, slack"), true)
assert.strictEqual(Model.isTerminalWindow({ appClass: "org.omarchy.agent", tags: ["terminal*"] }), true)
assert.strictEqual(Model.targetAppLabel({ appClass: "org.omarchy.agent", tags: ["terminal*"] }), "Terminal")
assert.strictEqual(Model.targetAppLabel({ appClass: "antigravity", tags: [] }), "Antigravity")
assert.deepStrictEqual(Model.primaryAutofillAction(items[0], { isTerminal: false, field: { kind: "password" } }), { mode: "password", label: "fill" })
assert.deepStrictEqual(Model.primaryAutofillAction(items[0], { isTerminal: false, field: { kind: "email" } }), { mode: "login", label: "fill login" })
assert.deepStrictEqual(Model.primaryAutofillAction(items[0], { isTerminal: false, field: { kind: "login-text" } }), { mode: "login", label: "fill login" })
assert.deepStrictEqual(Model.primaryAutofillAction(items[0], { isTerminal: true, field: { kind: "email" } }), { mode: "email", label: "fill email" })
assert.deepStrictEqual(Model.primaryAutofillAction(items[0], { isTerminal: false, field: { kind: "otp" } }), { mode: "totp", label: "fill 2FA" })

// Regression tests for accurate matching (no .co.uk -> "co" or "Arc" inside "Omarchy").
assert.strictEqual(Model.hostnameToken("https://www.amazon.co.uk/ap/signin"), "amazon")
assert.strictEqual(Model.hostnameToken("https://accounts.google.com.au"), "google")
assert.strictEqual(Model.hostnameToken("https://app.stremio.com"), "stremio")

const noisyVault = [
  { id: "a", shareId: "p", title: "Arc", itemType: "login", urls: ["https://arc.net"], username: "elliot" },
  { id: "b", shareId: "p", title: "amazon.co.uk (elliot)", itemType: "login", urls: ["https://amazon.co.uk"], username: "elliot" },
  { id: "c", shareId: "p", title: "Stremio", itemType: "login", urls: ["https://stremio.com"], username: "elliot@ex.com" }
]
assert.deepStrictEqual(Model.suggestedItems(noisyVault, "antigravity", "Omarchy Proton Pass Extension", 4), [], "Arc must not match Omarchy")
assert.strictEqual(Model.matchItemForApp(noisyVault, "antigravity", "Omarchy Proton Pass Extension", "password"), null)
assert.strictEqual(Model.matchItemForApp(noisyVault, "stremio", "Continue Watching — Stremio", "password").id, "c", "Stremio matches Stremio, never amazon.co.uk")
assert.strictEqual(Model.matchItemForApp(noisyVault.slice(0, 2), "stremio", "Continue Watching — Stremio", "password"), null, "Stremio without a Stremio login returns null")

// Alias normalization, prefix sanitization, parsing and quick actions.
const aliasItem = Model.normalizeItem({ id: "al1", share_id: "p", title: "Newsletter", item_type: "alias", alias_email: "news.xyz@passmail.net" }, "Personal")
assert.strictEqual(aliasItem.email, "news.xyz@passmail.net")
assert.strictEqual(Model.itemBriefSubtitle(aliasItem, false), "news.xyz@passmail.net")
assert.deepStrictEqual(Model.primaryAutofillAction(aliasItem, { isTerminal: false, field: { kind: "email" } }), { mode: "email", label: "fill alias" })
assert.strictEqual(Model.aliasPrefixFor("com.stremio.Stremio"), "stremio")
assert.strictEqual(Model.aliasPrefixFor("Café & Co!"), "cafe-co")
assert.strictEqual(Model.aliasPrefixFor("!!!"), "omarchy")
assert.deepStrictEqual(Model.buildCreateAliasArgs("Discord", "s1"), ["item", "alias", "create", "--prefix", "discord", "--share-id=s1", "--output", "json"])
assert.strictEqual(Model.parseCreatedAlias('{"item":{"alias_email":"discord.a1b2@passmail.net"}}'), "discord.a1b2@passmail.net")
assert.strictEqual(Model.parseCreatedAlias("Created alias discord.x9y8@passmail.net\n"), "discord.x9y8@passmail.net")
assert.strictEqual(Model.quickActionsFor("contact@elliotmoreau.fr", true, "alias", "text").length, 1)
assert.strictEqual(Model.quickActionsFor("contact@elliotmoreau.fr", true, "", "email").map(function (a) { return a.action }).join(","), "my-email,new-alias")

// Multi-type autofill actions and shell.json settings extraction.
assert.deepStrictEqual(Model.primaryAutofillAction({ id: "c1", itemType: "credit-card" }, { isTerminal: false }), { mode: "field", field: "number", label: "fill card" })
assert.deepStrictEqual(Model.primaryAutofillAction({ id: "w1", itemType: "wifi" }, { isTerminal: false }), { mode: "field", field: "password", label: "fill Wi-Fi" })
assert.deepStrictEqual(Model.primaryAutofillAction({ id: "s1", itemType: "ssh-key" }, { isTerminal: false }), { mode: "field", field: "public_key", label: "fill key" })
assert.deepStrictEqual(Model.primaryAutofillAction({ id: "n1", itemType: "note" }, { isTerminal: false }), { mode: "field", field: "note", label: "fill note" })
assert.deepStrictEqual(Model.primaryAutofillAction({ id: "i1", itemType: "identity" }, { isTerminal: false }), { mode: "field", field: "email", label: "fill email" })
assert.deepStrictEqual(
  Model.pluginSettingsFromShellConfig(JSON.stringify({ bar: { layout: { right: [{ id: "io.github.cempack.proton-pass", autofillPrompt: "password" }] } } })),
  { id: "io.github.cempack.proton-pass", autofillPrompt: "password" }
)
assert.deepStrictEqual(Model.pluginSettingsFromShellConfig("{}"), {})

// Accented search, exact-title ranking, and null resilience.
const accentedItems = [
  { id: "ac1", shareId: "p", title: "GitHub Enterprise", itemType: "login", urls: ["https://ghe.example.com"] },
  { id: "ac2", shareId: "p", title: "GitHub", itemType: "login", urls: ["https://github.com"] },
  { id: "ac3", shareId: "p", title: "Crédit Agricole", itemType: "login", urls: ["https://credit-agricole.fr"] },
  { id: "ac4", shareId: "p", title: "Impôts", itemType: "login", urls: ["https://impots.gouv.fr"] },
  null
]
assert.deepStrictEqual(titles(Model.searchItems(accentedItems, "github")), ["GitHub", "GitHub Enterprise"], "exact title ranks ahead of prefix")
assert.deepStrictEqual(titles(Model.searchItems(accentedItems, "credit")), ["Crédit Agricole"], "accented titles match plain queries")
assert.deepStrictEqual(titles(Model.searchItems(accentedItems, "impots")), ["Impôts"])
assert.deepStrictEqual(titles(Model.searchItems(accentedItems, "crédit")), ["Crédit Agricole"])

// Reverse-DNS generic segments in targetAppLabel and aliasPrefixFor.
assert.strictEqual(Model.targetAppLabel({ appClass: "com.spotify.Client" }), "Spotify")
assert.strictEqual(Model.targetAppLabel({ appClass: "org.telegram.desktop" }), "Telegram")
assert.strictEqual(Model.targetAppLabel({ appClass: "com.stremio.Stremio" }), "Stremio")
assert.strictEqual(Model.aliasPrefixFor("com.spotify.Client"), "spotify")
assert.strictEqual(Model.aliasPrefixFor("org.telegram.desktop"), "telegram")

// Multi-word app ranking, punctuation-wrapped titles, generic host exclusion, and alias matching on email fields.
const multiAppVault = [
  { id: "m1", shareId: "p", title: "Proton VPN", itemType: "login", urls: ["https://protonvpn.com"] },
  { id: "m2", shareId: "p", title: "Proton Mail", itemType: "login", urls: ["https://mail.proton.me"] },
  { id: "m3", shareId: "p", title: "Electron", itemType: "login", urls: ["https://electronjs.org"] },
  { id: "m4", shareId: "p", title: "Spotify", itemType: "alias", email: "spotify.1a@passmail.net" },
  { id: "m5", shareId: "p", title: "Crédit Mutuel", itemType: "login", urls: ["https://creditmutuel.fr"] }
]
assert.strictEqual(Model.matchItemForApp(multiAppVault, "proton-mail", "Proton Mail", "password").id, "m2", "multi-word exact phrase beats partial token")
assert.strictEqual(Model.matchItemForApp(multiAppVault, "electron", "(Stremio)", "password"), null)
assert.deepStrictEqual(Model.suggestedItems(multiAppVault, "electron", "Untitled Document", 4), [], "generic electron class must not suggest Electron login")
assert.strictEqual(Model.matchItemForApp(multiAppVault, "com.spotify.Client", "Spotify", "email").id, "m4", "alias matches on email field")
assert.strictEqual(Model.matchItemForApp(multiAppVault, "com.spotify.Client", "Spotify", "password"), null, "alias does not match on password field")
assert.strictEqual(Model.matchItemForApp(multiAppVault, "credit-mutuel", "Crédit Mutuel", "password").id, "m5", "accented app/title matches")

// Lunar Client + Microsoft OAuth / SSO provider detection and matching.
assert.strictEqual(Model.detectSsoProvider({ appClass: "Lunarclient", title: "", ssoProvider: "Microsoft" }), "Microsoft")
assert.strictEqual(Model.detectSsoProvider({ appClass: "Lunarclient", title: "Sign in to your Microsoft account" }), "Microsoft")
assert.strictEqual(Model.detectSsoProvider({ appClass: "Lunarclient", title: "Sign in to your account" }), "Microsoft")
assert.strictEqual(Model.detectSsoProvider({ appClass: "Lunarclient", title: "Se connecter à votre compte" }), "Microsoft")
assert.strictEqual(Model.detectSsoProvider({ appClass: "some-app", title: "Sign in - Google Accounts" }), "Google")
assert.strictEqual(Model.detectSsoProvider({ appClass: "some-app", title: "Continue with GitHub" }), "GitHub")
assert.strictEqual(Model.detectSsoProvider({ appClass: "some-app", title: "Sign in to your Epic Games account" }), "Epic Games")
assert.strictEqual(Model.detectSsoProvider({ appClass: "antigravity", title: "Omarchy Proton Pass Extension" }), "", "no false SSO on non-auth editor title")
assert.strictEqual(Model.detectSsoProvider({ appClass: "firefox", title: "GitHub - pull requests" }), "", "no false SSO on non-auth browsing title")
assert.strictEqual(Model.targetAppLabel({ appClass: "Lunarclient", title: "Sign in to your account", ssoProvider: "Microsoft" }), "Microsoft")
assert.strictEqual(Model.targetAppLabel({ appClass: "Lunarclient", title: "Sign in to your Microsoft account" }), "Microsoft")

const ssoVault = [
  { id: "l1", shareId: "p", title: "Lunarclient", itemType: "login", username: "lunar", urls: ["https://lunarclient.com"] },
  { id: "ms1", shareId: "p", title: "Microsoft", itemType: "login", email: "me@outlook.com", urls: ["https://account.microsoft.com"] },
  { id: "ms2", shareId: "p", title: "Xbox Live", itemType: "login", email: "gamer@live.com", urls: ["https://login.live.com"] },
  { id: "dc1", shareId: "p", title: "Discord", itemType: "login", email: "me@example.com", urls: ["https://discord.com"] }
]
const lunarExplicitTarget = { appClass: "Lunarclient", title: "Sign in", ssoProvider: "Microsoft", field: { kind: "login-text" } }
const lunarMatched = Model.matchItemsForApp(ssoVault, lunarExplicitTarget)
assert.strictEqual(lunarMatched[0].id, "ms1", "Microsoft ranks #1 on Lunar Client Microsoft OAuth popup")
assert.ok(lunarMatched.some(function (x) { return x.id === "ms2" }), "login.live.com alias host also matches Microsoft SSO")
assert.ok(lunarMatched.findIndex(function (x) { return x.id === "ms1" }) < lunarMatched.findIndex(function (x) { return x.id === "l1" }), "SSO logins rank ahead of host app login")
assert.strictEqual(
  Model.matchItemForApp(ssoVault, "Lunarclient", "Sign in to your Microsoft account", "login-text").id,
  "ms1",
  "legacy signature detects Microsoft from windowTitle"
)
assert.strictEqual(
  Model.matchItemForApp(ssoVault, "Lunarclient", "Sign in to your account", "login-text").id,
  "ms1",
  "legacy signature detects Microsoft from generic Sign in to your account title"
)
assert.strictEqual(
  Model.matchItemForApp([ssoVault[0], ssoVault[3]], lunarExplicitTarget).id,
  "l1",
  "falls back to host app login when vault has no Microsoft login"
)
assert.strictEqual(Model.suggestedItems(ssoVault, lunarExplicitTarget, 4)[0].id, "ms1")
assert.strictEqual(Model.suggestedItems(ssoVault, "Lunarclient", "Sign in to your Microsoft account", 4)[0].id, "ms1")

// parseCreatedAlias, quickActionsFor, and parseTotpFeedLine edge cases.
assert.strictEqual(
  Model.parseCreatedAlias(JSON.stringify({ item: { content: { content: { Alias: { email: "nested.1@passmail.net" } } } } })),
  "nested.1@passmail.net"
)
assert.strictEqual(Model.parseCreatedAlias(JSON.stringify({ ok: false, message: "error for me@example.com" })), "")
assert.strictEqual(Model.parseCreatedAlias(JSON.stringify({ email: "not-a-domain@localhost" })), "")
assert.deepStrictEqual(Model.quickActionsFor("me@example.com", true, "", "otp"), [])
assert.strictEqual(Model.quickActionsFor("me@example.com", true, "générer", "text")[0].action, "gen-password")
assert.strictEqual(Model.quickActionsFor("me@example.com", true, "créer alias", "text")[0].action, "new-alias")
assert.strictEqual(Model.parseTotpFeedLine("[1,2,3]"), null)
const badPeriodFeed = Model.parseTotpFeedLine(JSON.stringify({ ok: true, codes: { "p/1": { code: "123456", period: -5, expires: 1000 } } }))
assert.strictEqual(badPeriodFeed.codes["p/1"].period, 30)

console.log("ok")
