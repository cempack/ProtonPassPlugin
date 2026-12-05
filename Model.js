// Pure helpers for the Proton Pass panel. Qt-free so node can unit-test it.

function parseJson(raw) {
  var text = String(raw || "").trim()
  if (text === "") return null
  try {
    return JSON.parse(text)
  } catch (e) {
    return null
  }
}

function asArray(value) {
  if (Array.isArray(value)) return value
  if (value && Array.isArray(value.items)) return value.items
  if (value && Array.isArray(value.vaults)) return value.vaults
  return []
}

function stringField(obj, keys) {
  if (!obj || typeof obj !== "object") return ""
  for (var i = 0; i < keys.length; i++) {
    var value = obj[keys[i]]
    if (value !== undefined && value !== null && typeof value !== "object" && String(value) !== "")
      return String(value)
  }
  return ""
}

function loginPayload(raw) {
  if (!raw || typeof raw !== "object") return null
  var content = raw.content
  if (content && typeof content === "object") {
    if (content.Login && typeof content.Login === "object") return content.Login
    if (content.login && typeof content.login === "object") return content.login
    var nested = content.content
    if (nested && typeof nested === "object") {
      if (nested.Login && typeof nested.Login === "object") return nested.Login
      if (nested.login && typeof nested.login === "object") return nested.login
    }
  }
  if (raw.Login && typeof raw.Login === "object") return raw.Login
  return null
}

function canonicalItemType(value) {
  var type = String(value || "").trim().toLowerCase().replace(/_/g, "-").replace(/\s+/g, "-")
  if (type === "creditcard") return "credit-card"
  if (type === "sshkey" || type === "ssh") return "ssh-key"
  if (type === "credit-card" || type === "ssh-key") return type
  if (type === "login" || type === "note" || type === "alias" || type === "identity" || type === "wifi" || type === "custom")
    return type
  return type
}

function itemTypeFromTag(tag) {
  var key = String(tag || "")
  if (key === "Login" || key === "login") return "login"
  if (key === "Note" || key === "note") return "note"
  if (key === "Alias" || key === "alias") return "alias"
  if (key === "CreditCard" || key === "creditCard") return "credit-card"
  if (key === "Identity" || key === "identity") return "identity"
  if (key === "SshKey" || key === "sshKey") return "ssh-key"
  if (key === "Wifi" || key === "wifi") return "wifi"
  if (key === "Custom" || key === "custom") return "custom"
  return canonicalItemType(key)
}

function taggedContent(content) {
  if (!content || typeof content !== "object") return { tag: "", payload: null }
  var nested = content.content
  if (!nested || typeof nested !== "object" || Array.isArray(nested)) nested = content
  var keys = ["Login", "Note", "Alias", "CreditCard", "Identity", "SshKey", "Wifi", "Custom",
    "login", "note", "alias", "creditCard", "identity", "sshKey", "wifi", "custom"]
  for (var i = 0; i < keys.length; i++) {
    if (Object.prototype.hasOwnProperty.call(nested, keys[i]))
      return { tag: keys[i], payload: nested[keys[i]] }
  }
  return { tag: "", payload: null }
}

function itemTypeFrom(raw) {
  if (!raw || typeof raw !== "object") return "custom"
  var declared = stringField(raw, ["item_type", "itemType", "type"])
  if (declared) return canonicalItemType(declared) || "custom"
  var tagged = taggedContent(raw.content && typeof raw.content === "object" ? raw.content : raw)
  if (tagged.tag) return itemTypeFromTag(tagged.tag)
  if (loginPayload(raw)) return "login"
  if (stringField(raw, ["username"]) || stringField(raw, ["email"])) return "login"
  if (Array.isArray(raw.urls) && raw.urls.length > 0) return "login"
  return "custom"
}

function itemTypeLabel(type) {
  var key = canonicalItemType(type)
  if (key === "note") return "Note"
  if (key === "credit-card") return "Card"
  if (key === "identity") return "Identity"
  if (key === "alias") return "Alias"
  if (key === "ssh-key") return "SSH key"
  if (key === "wifi") return "Wi-Fi"
  if (key === "custom") return "Custom"
  return "Login"
}

function itemTypeGlyph(item) {
  var type = canonicalItemType(item && typeof item === "object" ? item.itemType : item)
  if (type === "note") return "󰎞"
  if (type === "credit-card") return "󰆛"
  if (type === "identity") return "󰀄"
  if (type === "alias") return "󰇮"
  if (type === "ssh-key") return "󰣀"
  if (type === "wifi") return "󰖩"
  if (type === "custom") return "󰘳"
  return "󰌆"
}

function primaryCopyField(item) {
  return canonicalItemType(item && item.itemType) === "login" ? "password" : ""
}

function urlsFrom(payload, raw) {
  var source = payload && Array.isArray(payload.urls) ? payload.urls
    : (raw && Array.isArray(raw.urls) ? raw.urls : [])
  var out = []
  for (var i = 0; i < source.length; i++) {
    if (typeof source[i] !== "string") continue
    var url = source[i].trim()
    if (url) out.push(url)
  }
  return out
}

function hasTotpFrom(payload) {
  if (!payload) return false
  var uri = stringField(payload, ["totp_uri", "totpUri", "totp"])
  return uri !== ""
}

function normalizeItem(raw, vaultName) {
  if (!raw || typeof raw !== "object") return null
  var id = stringField(raw, ["id", "item_id", "itemId"])
  if (!id) return null
  var type = itemTypeFrom(raw)
  var payload = type === "login" ? loginPayload(raw) : null
  var content = raw.content && typeof raw.content === "object" ? raw.content : null
  var aliasPayload = type === "alias" ? taggedContent(content || raw).payload : null
  var title = stringField(raw, ["title"]) || stringField(content, ["title"])
  var username = type === "login"
    ? (stringField(payload, ["username"]) || stringField(raw, ["username"]))
    : ""
  var email = type === "login"
    ? (stringField(payload, ["email"]) || stringField(raw, ["email"]))
    : (type === "alias"
        ? (stringField(raw, ["alias_email", "aliasEmail", "email"])
            || stringField(aliasPayload, ["alias_email", "aliasEmail", "email"])
            || stringField(content, ["alias_email", "aliasEmail", "email"]))
        : "")
  var rawUsed = Number(raw.lastUsedAt || raw.last_used_at || 0)
  var lastUsedAt = isFinite(rawUsed) && rawUsed > 0 ? rawUsed : 0

  return {
    id: id,
    shareId: stringField(raw, ["share_id", "shareId"]),
    vaultId: stringField(raw, ["vault_id", "vaultId"]),
    vaultName: String(vaultName || ""),
    title: title,
    itemType: type || "custom",
    username: username,
    email: email,
    urls: type === "login" ? urlsFrom(payload, raw) : [],
    createTime: stringField(raw, ["create_time", "createTime"]),
    modifyTime: stringField(raw, ["modify_time", "modifyTime"]),
    hasTotp: payload ? hasTotpFrom(payload) : (raw.has_totp === true || raw.hasTotp === true),
    state: stringField(raw, ["state"]) || "Active",
    lastUsedAt: lastUsedAt,
    previewed: raw.previewed === true || raw.complete === true
  }
}

function displayHost(url) {
  var s = String(url || "").trim()
  if (s === "") return ""
  s = s.replace(/^[a-z][a-z0-9+.-]*:\/\//i, "").replace(/^[^/@?#]*@/, "").replace(/^www\./i, "")
  var cut = s.search(/[/:?#]/)
  if (cut >= 0) s = s.slice(0, cut)
  return s
}

function isPublicHostname(host) {
  var h = String(host || "").trim().toLowerCase()
  if (h.length < 3 || h.length > 253) return false
  if (!/^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$/.test(h)) return false
  if (h === "localhost" || h.slice(-10) === ".localhost") return false
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(h)) return false
  return true
}

function hostFromTitle(title) {
  var t = String(title || "").trim().toLowerCase().replace(/^www\./, "")
  if (isPublicHostname(t)) return t
  var compact = t.replace(/[^a-z0-9-]/g, "")
  if (compact !== "" && isPublicHostname(compact + ".com")) return compact + ".com"
  return ""
}

function isTwoPartCcTld(parts) {
  return parts.length >= 2
    && parts[parts.length - 1].length === 2
    && !!SECOND_LEVEL_TLDS[parts[parts.length - 2]]
}

function parentHostname(host) {
  var parts = String(host || "").toLowerCase().split(".")
  if (isTwoPartCcTld(parts)) {
    if (parts.length < 4) return ""
    return parts.slice(-3).join(".")
  }
  if (parts.length < 3) return ""
  return parts.slice(-2).join(".")
}

function faviconHosts(item) {
  var hosts = []
  var seen = {}
  function add(host) {
    var name = String(host || "").toLowerCase()
    if (!isPublicHostname(name) || seen[name]) return
    seen[name] = true
    hosts.push(name)
  }
  var urls = item && item.urls ? item.urls : []
  for (var i = 0; i < urls.length; i++) add(displayHost(urls[i]))
  add(hostFromTitle(item && item.title))
  return hosts
}

function faviconUrlForHost(host) {
  return "https://www.google.com/s2/favicons?domain=" + encodeURIComponent(host) + "&sz=64"
}

function faviconUrls(item) {
  var hosts = faviconHosts(item)
  var out = []
  var seen = {}
  function push(url) {
    if (!url || seen[url]) return
    seen[url] = true
    out.push(url)
  }
  for (var i = 0; i < hosts.length; i++) {
    var host = hosts[i]
    push("https://" + host + "/favicon.ico")
    push(faviconUrlForHost(host))
    var parent = parentHostname(host)
    if (parent && isPublicHostname(parent)) push(faviconUrlForHost(parent))
  }
  return out
}

function nextFaviconIndex(count, index, failed) {
  var n = parseInt(count, 10)
  var i = parseInt(index, 10)
  if (!isFinite(n) || n < 1) return 0
  if (!isFinite(i) || i < 0) i = 0
  if (failed !== true) return i
  if (i + 1 < n) return i + 1
  return i
}

function itemSubtitle(item) {
  if (!item) return ""
  var type = canonicalItemType(item.itemType)
  var title = String(item.title || "").trim().toLowerCase()
  if (type && type !== "login") {
    if (type === "alias") {
      var aliasAddr = String(item.email || "").trim()
      if (aliasAddr !== "" && aliasAddr.toLowerCase() !== title) return aliasAddr
    }
    var label = itemTypeLabel(type)
    var vault = String(item.vaultName || "").trim()
    if (vault && vault.toLowerCase() !== title) return label + " · " + vault
    return label
  }
  var urls = item.urls || []
  var parts = [item.username, item.email, displayHost(urls.length > 0 ? urls[0] : ""), item.vaultName]
  var seen = {}
  var out = []
  for (var i = 0; i < parts.length; i++) {
    var part = String(parts[i] || "").trim()
    if (part === "") continue
    var key = part.toLowerCase()
    if (seen[key] || key === title) continue
    seen[key] = true
    out.push(part)
  }
  if (out.length === 0) return String(item.vaultName || "")
  return out.join(" · ")
}

function passUri(item, field) {
  if (!item) return ""
  var shareId = String(item.shareId || "")
  var id = String(item.id || "")
  if (!shareId || !id) return ""
  var suffix = field ? "/" + String(field) : ""
  return "pass://" + shareId + "/" + id + suffix
}

function foldText(value) {
  var s = String(value || "").toLowerCase()
  if (typeof s.normalize === "function")
    s = s.normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  return s
}

function haystackFor(item) {
  if (!item || typeof item !== "object") return ""
  var parts = [item.title, item.username, item.email, item.vaultName, itemTypeLabel(item.itemType), canonicalItemType(item.itemType)]
  var urls = item.urls || []
  for (var i = 0; i < urls.length; i++) parts.push(urls[i], hostnameToken(urls[i]))
  return foldText(parts.join(" "))
}

var SECOND_LEVEL_TLDS = {
  "co": true, "com": true, "org": true, "net": true, "gov": true, "gouv": true,
  "edu": true, "ac": true, "ne": true, "or": true, "go": true, "gr": true,
  "lg": true, "mil": true, "sch": true, "nhs": true, "gob": true
}

function hostnameToken(url) {
  var s = String(url || "").trim().toLowerCase()
  s = s.replace(/^[a-z][a-z0-9+.-]*:\/\//i, "").replace(/^[^/@?#]*@/, "").replace(/^www\./, "")
  var cut = s.search(/[/:?#]/)
  if (cut >= 0) s = s.slice(0, cut)
  if (s === "" || /^\d{1,3}(\.\d{1,3}){3}$/.test(s)) return ""
  var parts = s.split(".")
  if (parts.length >= 3 && isTwoPartCcTld(parts))
    return parts[parts.length - 3]
  if (parts.length >= 2) return parts[parts.length - 2]
  return s
}

// Every whitespace-separated term must match; results are ranked so exact title
// hits beat prefix/word hits, which beat host hits, which beat username/vault
// hits. Ties keep the input order.
function searchItems(items, query) {
  var list = items || []
  var foldedQuery = foldText(query).trim()
  var terms = foldedQuery.split(/\s+/).filter(function (t) { return t !== "" })
  if (terms.length === 0) return list.slice()
  var scored = []
  for (var i = 0; i < list.length; i++) {
    var score = searchScore(list[i], terms, foldedQuery)
    if (score > 0) scored.push({ item: list[i], score: score, index: i })
  }
  scored.sort(function (a, b) { return b.score - a.score || a.index - b.index })
  return scored.map(function (entry) { return entry.item })
}

function searchScore(item, terms, foldedQuery) {
  if (!item || typeof item !== "object") return 0
  var title = foldText(item.title).trim()
  var hosts = foldText((item.urls || []).map(hostnameToken).join(" "))
  var haystack = haystackFor(item)
  var total = 0
  for (var i = 0; i < terms.length; i++) {
    var term = terms[i]
    if (haystack.indexOf(term) < 0) return 0
    if (title === term) total += 50
    else if (title.indexOf(term) === 0) total += 40
    else if (new RegExp("(?:^|[^a-z0-9])" + escapeRegex(term)).test(title)) total += 25
    else if (title.indexOf(term) >= 0) total += 15
    else if (hosts.indexOf(term) >= 0) total += 10
    else total += 3
  }
  if (foldedQuery && title === foldedQuery && terms.length > 1) total += 20
  return total
}

var SUGGEST_NOISE_WORDS = {
  "app": true, "client": true, "desktop": true, "default": true, "window": true,
  "login": true, "signin": true, "sign": true, "account": true, "auth": true,
  "com": true, "org": true, "net": true, "io": true, "dev": true, "www": true,
  "the": true, "and": true, "for": true, "new": true, "tab": true
}

function escapeRegex(text) {
  return String(text || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

function normalizedAppTokens(appId) {
  var raw = foldText(appId).trim()
  if (!raw) return []
  var parts = raw.split(/[^a-z0-9]+/)
  var out = []
  var seen = {}
  for (var i = 0; i < parts.length; i++) {
    var tok = parts[i].trim()
    if (tok.length < 3 || SUGGEST_NOISE_WORDS[tok] || seen[tok]) continue
    seen[tok] = true
    out.push(tok)
  }
  return out
}

function hasWordMatch(haystack, needle) {
  var h = foldText(haystack)
  var n = foldText(needle).trim()
  if (n.length < 2) return false
  return new RegExp("(?:^|[^a-z0-9])" + escapeRegex(n) + "(?:$|[^a-z0-9])").test(h)
}

var GENERIC_HOST_CLASSES = {
  "electron": true, "python": true, "python3": true, "java": true,
  "zenity": true, "kdialog": true, "polkit": true, "xdg": true, "portal": true
}

var SSO_AUTH_CONTEXT_RE = /(?:^|[^a-z0-9])(?:sign[\s-]?in|log[\s-]?in|oauth|sso|authorize|authenticate|authentication|continue with|use your|connex(?:ion)?|se connecter|connecter|identif(?:iant|ier|ication)|account|compte|passkey|2fa|verification|verify)(?:$|[^a-z0-9])/

var SSO_DOMAIN_RULES = [
  { re: /(?:^|[^a-z0-9])(?:login\.microsoftonline\.com|login\.live\.com|account\.live\.com|account\.microsoft\.com|microsoftonline)(?:$|[^a-z0-9])/, name: "Microsoft" },
  { re: /(?:^|[^a-z0-9])accounts\.google\.com(?:$|[^a-z0-9])/, name: "Google" },
  { re: /(?:^|[^a-z0-9])appleid\.apple\.com(?:$|[^a-z0-9])/, name: "Apple" },
  { re: /(?:^|[^a-z0-9])account\.proton\.me(?:$|[^a-z0-9])/, name: "Proton" },
  { re: /(?:^|[^a-z0-9])id\.twitch\.tv(?:$|[^a-z0-9])/, name: "Twitch" },
  { re: /(?:^|[^a-z0-9])auth\.riotgames\.com(?:$|[^a-z0-9])/, name: "Riot" },
  { re: /(?:^|[^a-z0-9])steamcommunity\.com\/openid(?:$|[^a-z0-9])/, name: "Steam" },
  { re: /(?:^|[^a-z0-9])[a-z0-9-]+\.okta\.com(?:$|[^a-z0-9])/, name: "Okta" },
  { re: /(?:^|[^a-z0-9])[a-z0-9-]+\.auth0\.com(?:$|[^a-z0-9])/, name: "Auth0" }
]

var SSO_PROVIDER_RULES = [
  { re: /(?:^|[^a-z0-9])epic[\s-]?games(?:$|[^a-z0-9])/, name: "Epic Games" },
  { re: /(?:^|[^a-z0-9])(?:microsoft|live\.com|outlook|hotmail)(?:$|[^a-z0-9])/, name: "Microsoft" },
  { re: /(?:^|[^a-z0-9])xbox(?:$|[^a-z0-9])/, name: "Xbox" },
  { re: /(?:^|[^a-z0-9])google(?:$|[^a-z0-9])/, name: "Google" },
  { re: /(?:^|[^a-z0-9])apple(?:$|[^a-z0-9])/, name: "Apple" },
  { re: /(?:^|[^a-z0-9])github(?:$|[^a-z0-9])/, name: "GitHub" },
  { re: /(?:^|[^a-z0-9])gitlab(?:$|[^a-z0-9])/, name: "GitLab" },
  { re: /(?:^|[^a-z0-9])discord(?:$|[^a-z0-9])/, name: "Discord" },
  { re: /(?:^|[^a-z0-9])steam(?:$|[^a-z0-9])/, name: "Steam" },
  { re: /(?:^|[^a-z0-9])proton(?:$|[^a-z0-9])/, name: "Proton" },
  { re: /(?:^|[^a-z0-9])okta(?:$|[^a-z0-9])/, name: "Okta" },
  { re: /(?:^|[^a-z0-9])auth0(?:$|[^a-z0-9])/, name: "Auth0" },
  { re: /(?:^|[^a-z0-9])twitch(?:$|[^a-z0-9])/, name: "Twitch" },
  { re: /(?:^|[^a-z0-9])riot(?:\s+games)?(?:$|[^a-z0-9])/, name: "Riot" },
  { re: /(?:^|[^a-z0-9])cloudflare(?:$|[^a-z0-9])/, name: "Cloudflare" }
]

var SSO_PROVIDER_HOST_ALIASES = {
  "microsoft": ["microsoft", "live", "outlook", "hotmail", "microsoftonline", "office"],
  "apple": ["apple", "icloud"],
  "epic games": ["epicgames", "epic"],
  "riot": ["riotgames", "riot"],
  "proton": ["proton", "protonmail"],
  "google": ["google", "gmail"],
  "xbox": ["xbox", "live", "microsoft"]
}

function detectSsoProvider(targetOrTitle, explicitProvider) {
  var direct = String(explicitProvider || "").trim()
  if (direct !== "") return direct
  var title = ""
  if (targetOrTitle && typeof targetOrTitle === "object") {
    var field = String(targetOrTitle.ssoProvider || "").trim()
    if (field !== "") return field
    title = String(targetOrTitle.windowTitle || targetOrTitle.title || "").trim()
  } else {
    title = String(targetOrTitle || "").trim()
  }
  if (title === "") return ""
  var folded = foldText(title)
  for (var d = 0; d < SSO_DOMAIN_RULES.length; d++) {
    if (SSO_DOMAIN_RULES[d].re.test(folded)) return SSO_DOMAIN_RULES[d].name
  }
  if (SSO_AUTH_CONTEXT_RE.test(folded)) {
    for (var p = 0; p < SSO_PROVIDER_RULES.length; p++) {
      if (SSO_PROVIDER_RULES[p].re.test(folded)) return SSO_PROVIDER_RULES[p].name
    }
    if (folded.indexOf("sign in to your account") >= 0 || folded.indexOf("se connecter a votre compte") >= 0)
      return "Microsoft"
  }
  return ""
}

function dedupeItemList(primary, secondary) {
  var out = []
  var seen = {}
  function pushList(list) {
    for (var i = 0; i < list.length; i++) {
      var item = list[i]
      if (!item) continue
      var key = itemKey(item)
      if (key !== "/") {
        if (seen[key]) continue
        seen[key] = true
      } else if (out.indexOf(item) >= 0) {
        continue
      }
      out.push(item)
    }
  }
  pushList(primary || [])
  pushList(secondary || [])
  return out
}

function scoreItemsForTokens(list, tokens, hostAliases, fieldKind) {
  var fk = String(fieldKind || "").toLowerCase()
  var wantsTotp = fk === "otp"
  var wantsEmail = fk === "email"
  var meaningfulTokens = tokens.filter(function (t) { return t.length >= 3 && !GENERIC_HOST_CLASSES[t] })
  if (meaningfulTokens.length === 0) return []
  var appPhrase = meaningfulTokens.length > 1 ? meaningfulTokens.join(" ") : ""
  var aliasSet = {}
  for (var a = 0; a < hostAliases.length; a++) aliasSet[hostAliases[a]] = true

  var scored = []
  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    if (!item || typeof item !== "object") continue
    var type = canonicalItemType(item.itemType)
    var isEligibleAlias = wantsEmail && type === "alias" && String(item.email || "").trim() !== ""
    if (type !== "login" && !(wantsTotp && item.hasTotp === true) && !isEligibleAlias) continue

    var score = 0
    var matchedTokens = 0
    var itemTitle = foldText(item.title).trim()
    var urls = item.urls || []
    if (appPhrase && itemTitle === appPhrase) {
      score = 105
      matchedTokens = meaningfulTokens.length
    }
    for (var t = 0; t < meaningfulTokens.length; t++) {
      var tok = meaningfulTokens[t]
      var tokScore = 0
      if (itemTitle === tok) tokScore = Math.max(tokScore, 100)
      else if (itemTitle.length >= 3 && hasWordMatch(itemTitle, tok)) tokScore = Math.max(tokScore, 85)
      for (var u = 0; u < urls.length; u++) {
        var hostTok = hostnameToken(urls[u])
        if (hostTok && hostTok.length >= 3 && hostTok === tok) tokScore = Math.max(tokScore, 95)
      }
      if (tokScore > 0) {
        matchedTokens += 1
        score = Math.max(score, tokScore)
      }
    }
    if (hostAliases.length > 0 && score < 95) {
      for (var h = 0; h < urls.length; h++) {
        var aliasHost = hostnameToken(urls[h])
        if (aliasHost && aliasSet[aliasHost]) score = Math.max(score, 90)
      }
      for (var k = 0; k < hostAliases.length; k++) {
        var aliasWord = hostAliases[k]
        if (aliasWord.length >= 4 && hasWordMatch(itemTitle, aliasWord)) score = Math.max(score, 85)
      }
    }
    if (score < 85) continue
    if (matchedTokens > 1 && score < 105) score += Math.min(15, (matchedTokens - 1) * 5)
    if (type === "login") score += 3
    if (wantsTotp && item.hasTotp === true) score += 10
    scored.push({ item: item, score: score, used: usageTime(item), index: i })
  }
  scored.sort(function (a, b) { return b.score - a.score || b.used - a.used || a.index - b.index })
  return scored.map(function (entry) { return entry.item })
}

// All high-confidence matches for an app (used to know when an app has multiple accounts).
// Accepts either (items, targetObj, fieldKind?) or legacy (items, appClass, title, fieldKind, ssoProvider?).
function matchItemsForApp(items, appClassOrTarget, titleOrFieldKind, fieldKind, ssoProvider) {
  var list = items || []
  var appClass = ""
  var title = ""
  var fk = ""
  var sso = ""
  if (appClassOrTarget && typeof appClassOrTarget === "object") {
    appClass = String(appClassOrTarget.appClass || appClassOrTarget.class || appClassOrTarget.appId || "")
    title = String(appClassOrTarget.windowTitle || appClassOrTarget.title || "")
    fk = titleOrFieldKind !== undefined && titleOrFieldKind !== null
      ? String(titleOrFieldKind)
      : (appClassOrTarget.field ? String(appClassOrTarget.field.kind || "") : "")
    sso = detectSsoProvider(appClassOrTarget)
  } else {
    appClass = String(appClassOrTarget || "")
    title = String(titleOrFieldKind || "")
    fk = String(fieldKind || "")
    sso = detectSsoProvider(title, ssoProvider)
  }

  var ssoMatches = []
  if (sso !== "") {
    var ssoTokens = normalizedAppTokens(sso)
    var aliases = SSO_PROVIDER_HOST_ALIASES[foldText(sso)] || []
    ssoMatches = scoreItemsForTokens(list, ssoTokens, aliases, fk)
  }

  var appTokens = normalizedAppTokens(appClass)
  var isGenericHost = appTokens.length === 0 || appTokens.every(function (t) { return !!GENERIC_HOST_CLASSES[t] })
  var tokens = isGenericHost ? normalizedAppTokens(title) : appTokens
  var appMatches = tokens.length > 0 ? scoreItemsForTokens(list, tokens, [], fk) : []

  if (ssoMatches.length > 0) return dedupeItemList(ssoMatches, appMatches)
  return appMatches
}

// High-confidence single match for the floating autofill pill.
function matchItemForApp(items, appClassOrTarget, titleOrFieldKind, fieldKind, ssoProvider) {
  var matches = matchItemsForApp(items, appClassOrTarget, titleOrFieldKind, fieldKind, ssoProvider)
  return matches.length > 0 ? matches[0] : null
}

// Accepts either (items, targetObj, limit?) or legacy (items, appId, title, limit?, ssoProvider?).
function suggestedItems(items, appIdOrTarget, titleOrLimit, limit, ssoProvider) {
  var appId = ""
  var title = ""
  var capArg = limit
  var sso = ""
  if (appIdOrTarget && typeof appIdOrTarget === "object") {
    appId = String(appIdOrTarget.appClass || appIdOrTarget.class || appIdOrTarget.appId || "")
    title = String(appIdOrTarget.windowTitle || appIdOrTarget.title || "")
    capArg = titleOrLimit
    sso = detectSsoProvider(appIdOrTarget)
  } else {
    appId = String(appIdOrTarget || "")
    title = String(titleOrLimit || "")
    sso = detectSsoProvider(title, ssoProvider)
  }

  var list = items || []
  var ssoMatches = []
  if (sso !== "") {
    var ssoTokens = normalizedAppTokens(sso)
    var aliases = SSO_PROVIDER_HOST_ALIASES[foldText(sso)] || []
    ssoMatches = scoreItemsForTokens(list, ssoTokens, aliases, "")
  }

  var appTokens = normalizedAppTokens(appId).filter(function (t) { return !GENERIC_HOST_CLASSES[t] })
  var hint = foldText(appId + " " + title).trim()
  var appOut = []
  if (hint) {
    var appPhrase = appTokens.length > 1 ? appTokens.join(" ") : ""
    var scored = []
    for (var i = 0; i < list.length; i++) {
      var item = list[i]
      if (!item || typeof item !== "object") continue
      var score = 0
      var matchedTokens = 0
      var titleText = foldText(item.title).trim()
      var urls = item.urls || []

      if (appPhrase && titleText === appPhrase) {
        score = 105
        matchedTokens = appTokens.length
      }

      // Exact app token vs URL host or item title (highest confidence).
      for (var t = 0; t < appTokens.length; t++) {
        var tok = appTokens[t]
        var tokScore = 0
        if (titleText === tok) tokScore = Math.max(tokScore, 100)
        else if (titleText.length >= 3 && hasWordMatch(titleText, tok)) tokScore = Math.max(tokScore, 85)
        for (var u = 0; u < urls.length; u++) {
          var hostTok = hostnameToken(urls[u])
          if (hostTok && hostTok.length >= 3 && hostTok === tok) tokScore = Math.max(tokScore, 95)
        }
        if (tokScore > 0) {
          matchedTokens += 1
          score = Math.max(score, tokScore)
        }
      }
      if (matchedTokens > 1 && score < 105) score += Math.min(15, (matchedTokens - 1) * 5)

      // Whole-word match of item title in window title/appId (ignore <3-char titles to avoid accidental hits).
      if (titleText.length >= 3 && !SUGGEST_NOISE_WORDS[titleText] && !GENERIC_HOST_CLASSES[titleText] && hasWordMatch(hint, titleText)) {
        score = Math.max(score, 75)
      }

      // Whole-word match of item URL host token in window title/appId.
      for (var v = 0; v < urls.length; v++) {
        var h = hostnameToken(urls[v])
        if (h && h.length >= 3 && !SUGGEST_NOISE_WORDS[h] && !GENERIC_HOST_CLASSES[h] && hasWordMatch(hint, h)) {
          score = Math.max(score, 70)
        }
      }

      if (score > 0) {
        // Slight preference for logins over notes/other types when suggesting for an app.
        if (canonicalItemType(item.itemType) === "login") score += 5
        scored.push({ item: item, score: score, used: usageTime(item), index: i })
      }
    }

    scored.sort(function (a, b) { return b.score - a.score || b.used - a.used || a.index - b.index })
    appOut = scored.map(function (entry) { return entry.item })
  }

  var out = ssoMatches.length > 0 ? dedupeItemList(ssoMatches, appOut) : appOut
  var cap = parseInt(capArg, 10)
  if (!isFinite(cap) || cap < 0) return out
  return out.slice(0, cap)
}

function usageTime(item) {
  if (!item) return 0
  var used = Number(item.lastUsedAt || 0)
  if (isFinite(used) && used > 0) return used
  var modified = Date.parse(String(item.modifyTime || ""))
  if (isFinite(modified)) return modified
  var created = Date.parse(String(item.createTime || ""))
  if (isFinite(created)) return created
  return 0
}

function recentlyUsed(items, limit) {
  var list = (items || []).slice()
  list.sort(function (a, b) {
    var diff = usageTime(b) - usageTime(a)
    if (diff !== 0) return diff
    return String(a.title || "").localeCompare(String(b.title || ""))
  })
  var cap = parseInt(limit, 10)
  if (!isFinite(cap) || cap < 1) return list
  return list.slice(0, cap)
}

function withoutItems(items, skip) {
  var seen = {}
  var ignored = skip || []
  for (var i = 0; i < ignored.length; i++) {
    var key = itemKey(ignored[i])
    if (key !== "/") seen[key] = true
  }
  var list = items || []
  var out = []
  for (var j = 0; j < list.length; j++) {
    var key = itemKey(list[j])
    if (key === "/" || seen[key]) continue
    out.push(list[j])
  }
  return out
}

function cleanCliText(text) {
  return String(text || "")
    .replace(/\u001b\[[0-9;]*[A-Za-z]/g, "")
    .replace(/\[(?:\d{1,3};)*\d{1,3}m/g, "")
    .replace(/\s+/g, " ")
    .trim()
}

function displayError(stderr) {
  var value = cleanCliText(stderr)
  if (value === "") return ""
  if (value.indexOf(".rs:") >= 0 || value.indexOf("pass-cli/src/") >= 0)
    return ""
  return value.length > 140 ? value.substring(0, 137) + "…" : value
}

function classifyError(stderr, exitCode) {
  var text = cleanCliText(stderr).toLowerCase()
  if (Number(exitCode) === 127 || text.indexOf("command not found") >= 0 || text.indexOf("no such file") >= 0)
    return "missing"
  if (
    text.indexOf("sqlcipher_page_cipher") >= 0
    || text.indexOf("hmac check failed") >= 0
    || text.indexOf("sqlite3codec: error decrypting") >= 0
    || text.indexOf("failed to open encrypted database") >= 0
    || text.indexOf("file is not a database") >= 0
    || text.indexOf("encryption key may not match") >= 0
    || text.indexOf("encryption key mismatch") >= 0
    || (
      text.indexOf("database") >= 0
      && (text.indexOf("decrypt") >= 0 || text.indexOf("decryption") >= 0)
      && (text.indexOf("key") >= 0 || text.indexOf("sqlite") >= 0 || text.indexOf("codec") >= 0)
    )
    || (
      text.indexOf("database key") >= 0
      && (
        text.indexOf("incorrect") >= 0
        || text.indexOf("invalid") >= 0
        || text.indexOf("mismatch") >= 0
        || text.indexOf("wrong") >= 0
      )
    )
  )
    return "migration-required"
  if (
    text.indexOf("session is locked") >= 0
    || text.indexOf("session lock") >= 0
    || text.indexOf("unlock the session") >= 0
    || text.indexOf("pass-cli session unlock") >= 0
  )
    return "locked"
  if (
    text.indexOf("no session") >= 0
    || text.indexOf("not logged in") >= 0
    || text.indexOf("unauthenticated") >= 0
    || text.indexOf("please login") >= 0
    || text.indexOf("login first") >= 0
    || text.indexOf("login required") >= 0
    || text.indexOf("must login") >= 0
    || text.indexOf("run pass-cli login") >= 0
    || text.indexOf("pass-cli login") >= 0
    || text.indexOf("local encryption key not found") >= 0
    || text.indexOf("forcing logout") >= 0
  )
    return "unauthenticated"
  return "error"
}

function fetchWarningMessage(count, names) {
  var failedCount = Number(count)
  if (!isFinite(failedCount) || failedCount < 0) failedCount = 0
  failedCount = Math.floor(failedCount)
  var noun = failedCount === 1 ? "vault" : "vaults"
  var suffix = names && names.length > 0 ? ": " + names.join(", ") : ""
  return "Could not refresh " + failedCount + " " + noun + suffix + "."
}

function parseFetchWarning(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null
  if (String(value.kind || "") !== "partial-vault-failure") return null
  var names = Array.isArray(value.failedVaultNames) ? value.failedVaultNames : []
  var shareIds = Array.isArray(value.failedShareIds) ? value.failedShareIds : []
  var safeNames = []
  var safeShareIds = []
  for (var i = 0; i < names.length && safeNames.length < 32; i++) {
    var name = cleanCliText(names[i]).substring(0, 64)
    if (name !== "") safeNames.push(name)
  }
  for (var j = 0; j < shareIds.length && safeShareIds.length < 32; j++) {
    var shareId = cleanCliText(shareIds[j]).substring(0, 128)
    if (shareId !== "") safeShareIds.push(shareId)
  }
  var count = Number(value.failedVaultCount)
  if (!isFinite(count) || count < 0) count = safeNames.length
  count = Math.floor(count)
  return {
    kind: "partial-vault-failure",
    failedVaultCount: count,
    failedVaultNames: safeNames,
    failedShareIds: safeShareIds,
    message: fetchWarningMessage(count, safeNames)
  }
}

function emptyFetchResult(status, message, warning) {
  return {
    ok: false,
    status: String(status || "error"),
    message: String(message || ""),
    email: "",
    items: [],
    warning: warning || null
  }
}

function parseFetchResult(raw) {
  var parsed = parseJson(raw)
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
    return emptyFetchResult("error", "Could not load Proton Pass")
  if (parsed.ok === false) {
    var status = String(parsed.status || classifyError(parsed.stderr || parsed.message || "", parsed.exitCode))
    return emptyFetchResult(status, parsed.message || parsed.stderr || "", parseFetchWarning(parsed.warning))
  }
  var rows = asArray(parsed)
  var items = []
  for (var i = 0; i < rows.length; i++) {
    var row = rows[i]
    var vaultName = stringField(row, ["vault_name", "vaultName"]) 
    var item = normalizeItem(row, vaultName)
    if (item) items.push(item)
  }
  return {
    ok: true,
    status: String(parsed.status || "ready") === "partial" ? "partial" : "ready",
    message: String(parsed.message || ""),
    email: stringField(parsed, ["email", "username"]),
    items: items,
    warning: parseFetchWarning(parsed.warning)
  }
}

function scalarText(value) {
  if (value === undefined || value === null) return ""
  if (typeof value === "boolean" || typeof value === "number") return String(value)
  if (typeof value === "string") return value
  if (Array.isArray(value)) return ""
  if (typeof value === "object") {
    var keys = Object.keys(value)
    if (keys.length === 1) {
      var inner = value[keys[0]]
      if (inner === null || inner === undefined || Array.isArray(inner) || inner === "") return keys[0]
    }
  }
  return ""
}

function makeInspectorField(id, label, kind, value, field) {
  var text = value === undefined || value === null ? "" : String(value)
  var fieldKind = kind || "text"
  return {
    id: String(id || ""),
    label: String(label || id || ""),
    kind: fieldKind,
    value: fieldKind === "totp" ? "" : text,
    field: String(field || ""),
    revealable: fieldKind === "secret"
  }
}

function pushInspectorField(fields, id, label, kind, value, field) {
  var text = value === undefined || value === null ? "" : String(value)
  if (kind !== "totp" && String(text).trim() === "") return
  fields.push(makeInspectorField(id, label, kind, text, field))
}

function extraFieldName(entry) {
  return stringField(entry, ["name", "field_name", "fieldName"])
}

function extraFieldValue(entry) {
  if (!entry || typeof entry !== "object") return ""
  if (entry.value !== undefined && entry.value !== null && typeof entry.value !== "object")
    return String(entry.value)
  var content = entry.content
  if (!content || typeof content !== "object") return ""
  if (content.Text !== undefined && content.Text !== null) return String(content.Text)
  if (content.Hidden !== undefined && content.Hidden !== null) return String(content.Hidden)
  if (content.Totp !== undefined && content.Totp !== null) return String(content.Totp)
  if (content.Timestamp !== undefined && content.Timestamp !== null) return String(content.Timestamp)
  if (content.text !== undefined && content.text !== null) return String(content.text)
  if (content.hidden !== undefined && content.hidden !== null) return String(content.hidden)
  return ""
}

function extraFieldKind(name, content) {
  if (content && typeof content === "object") {
    if (Object.prototype.hasOwnProperty.call(content, "Totp") || Object.prototype.hasOwnProperty.call(content, "totp"))
      return "totp"
    if (Object.prototype.hasOwnProperty.call(content, "Hidden") || Object.prototype.hasOwnProperty.call(content, "hidden"))
      return "secret"
  }
  var key = String(name || "").toLowerCase()
  if (key.indexOf("pass") >= 0 || key.indexOf("pin") >= 0 || key.indexOf("secret") >= 0 || key.indexOf("token") >= 0 || key.indexOf("cvv") >= 0)
    return "secret"
  return "text"
}

function extraFieldsToInspector(entries, fieldPrefix) {
  var fields = []
  var list = Array.isArray(entries) ? entries : []
  for (var i = 0; i < list.length; i++) {
    var entry = list[i]
    var name = extraFieldName(entry)
    if (!name) continue
    var qualified = fieldPrefix ? fieldPrefix + "." + name : name
    var kind = extraFieldKind(name, entry.content)
    if (kind === "totp") pushInspectorField(fields, qualified, name, "totp", "", qualified)
    else pushInspectorField(fields, qualified, name, kind, extraFieldValue(entry), qualified)
  }
  return fields
}

function customSectionBlocks(sections) {
  var out = []
  var list = Array.isArray(sections) ? sections : []
  for (var i = 0; i < list.length; i++) {
    var section = list[i]
    if (!section || typeof section !== "object") continue
    var title = stringField(section, ["section_name", "sectionName", "title"]) || "Section"
    var fields = extraFieldsToInspector(section.section_fields || section.fields || [], title)
    if (fields.length) out.push({ title: title, fields: fields })
  }
  return out
}

function fieldsFromSpec(payload, spec) {
  var fields = []
  if (!payload || typeof payload !== "object") return fields
  for (var i = 0; i < spec.length; i++) {
    var row = spec[i]
    var key = row[0]
    var label = row[1]
    var kind = row[2] || "text"
    var copyField = row.length > 3 ? row[3] : key
    pushInspectorField(fields, key, label, kind, scalarText(payload[key]), copyField)
  }
  return fields
}

function addInspectorSection(sections, title, fields) {
  if (fields && fields.length) sections.push({ title: title, fields: fields })
}

function attachmentFields(source) {
  var list = []
  if (source && Array.isArray(source.attachments)) list = source.attachments
  var fields = []
  for (var i = 0; i < list.length; i++) {
    var name = stringField(list[i], ["name", "filename", "file_name", "title"])
    if (!name) continue
    fields.push(makeInspectorField("attachment-" + i, "File", "text", name, ""))
  }
  return fields
}

function inspectorHasTotp(sections) {
  for (var i = 0; i < sections.length; i++) {
    var fields = sections[i].fields || []
    for (var j = 0; j < fields.length; j++) {
      if (fields[j].kind === "totp") return true
    }
  }
  return false
}

function parseItemInspector(raw) {
  var parsed = parseJson(raw)
  if (!parsed || typeof parsed !== "object") return null
  var item = parsed.item && typeof parsed.item === "object" ? parsed.item : parsed
  var content = item.content && typeof item.content === "object" ? item.content : {}
  var tagged = taggedContent(content)
  var type = itemTypeFrom(item)
  if (tagged.tag) type = itemTypeFromTag(tagged.tag)
  var payload = tagged.payload && typeof tagged.payload === "object" ? tagged.payload : {}
  var title = stringField(item, ["title"]) || stringField(content, ["title"])
  var sections = []

  if (type === "login") {
    var loginFields = []
    pushInspectorField(loginFields, "username", "Username", "text", stringField(payload, ["username"]), "username")
    pushInspectorField(loginFields, "email", "Email", "text", stringField(payload, ["email"]), "email")
    pushInspectorField(loginFields, "password", "Password", "secret", stringField(payload, ["password"]), "password")
    var urls = urlsFrom(payload, item)
    for (var u = 0; u < urls.length; u++)
      pushInspectorField(loginFields, "url-" + u, u === 0 ? "Website" : "Website " + (u + 1), "text", urls[u], "")
    if (hasTotpFrom(payload))
      pushInspectorField(loginFields, "totp", "Code", "totp", "", "totp")
    addInspectorSection(sections, "Login", loginFields)
  } else if (type === "note") {
    addInspectorSection(sections, "Note", fieldsFromSpec({ note: stringField(content, ["note"]) }, [["note", "Note", "note", "note"]]))
  } else if (type === "credit-card") {
    addInspectorSection(sections, "Card", fieldsFromSpec(payload, [
      ["cardholder_name", "Cardholder", "text"],
      ["number", "Number", "secret"],
      ["expiration_date", "Expiration", "text"],
      ["verification_number", "CVC", "secret"],
      ["pin", "PIN", "secret"]
    ]))
  } else if (type === "wifi") {
    addInspectorSection(sections, "Wi-Fi", fieldsFromSpec(payload, [
      ["ssid", "SSID", "text"],
      ["security", "Security", "text"],
      ["password", "Password", "secret"]
    ]))
    sections = sections.concat(customSectionBlocks(payload.sections))
  } else if (type === "ssh-key") {
    addInspectorSection(sections, "SSH key", fieldsFromSpec(payload, [
      ["public_key", "Public key", "note", "public_key"],
      ["private_key", "Private key", "secret", "private_key"]
    ]))
    sections = sections.concat(customSectionBlocks(payload.sections))
  } else if (type === "identity") {
    var personal = fieldsFromSpec(payload, [
      ["full_name", "Full name", "text"],
      ["first_name", "First name", "text"],
      ["middle_name", "Middle name", "text"],
      ["last_name", "Last name", "text"],
      ["email", "Email", "text"],
      ["phone_number", "Phone", "text"],
      ["birthdate", "Birthdate", "text"],
      ["gender", "Gender", "text"]
    ]).concat(extraFieldsToInspector(payload.extra_personal_details || []))
    var address = fieldsFromSpec(payload, [
      ["organization", "Organization", "text"],
      ["street_address", "Street", "text"],
      ["zip_or_postal_code", "Postal code", "text"],
      ["city", "City", "text"],
      ["state_or_province", "State", "text"],
      ["country_or_region", "Country", "text"],
      ["floor", "Floor", "text"],
      ["county", "County", "text"]
    ]).concat(extraFieldsToInspector(payload.extra_address_details || []))
    var contact = fieldsFromSpec(payload, [
      ["social_security_number", "SSN", "secret"],
      ["passport_number", "Passport", "secret"],
      ["license_number", "License", "secret"],
      ["website", "Website", "text"],
      ["x_handle", "X", "text"],
      ["second_phone_number", "Second phone", "text"],
      ["linkedin", "LinkedIn", "text"],
      ["reddit", "Reddit", "text"],
      ["facebook", "Facebook", "text"],
      ["yahoo", "Yahoo", "text"],
      ["instagram", "Instagram", "text"]
    ]).concat(extraFieldsToInspector(payload.extra_contact_details || []))
    var work = fieldsFromSpec(payload, [
      ["company", "Company", "text"],
      ["job_title", "Job title", "text"],
      ["personal_website", "Website", "text"],
      ["work_phone_number", "Work phone", "text"],
      ["work_email", "Work email", "text"]
    ]).concat(extraFieldsToInspector(payload.extra_work_details || []))
    addInspectorSection(sections, "Personal", personal)
    addInspectorSection(sections, "Address", address)
    addInspectorSection(sections, "Contact", contact)
    addInspectorSection(sections, "Work", work)
    sections = sections.concat(customSectionBlocks(payload.extra_sections))
  } else if (type === "alias") {
    var aliasEmail = stringField(payload, ["email", "alias_email"]) || stringField(item, ["alias_email", "email"])
    addInspectorSection(sections, "Alias", fieldsFromSpec({ email: aliasEmail }, [["email", "Email", "text", "email"]]))
  } else if (type === "custom") {
    sections = sections.concat(customSectionBlocks(payload.sections))
  }

  var note = stringField(content, ["note"])
  if (note && type !== "note")
    addInspectorSection(sections, "Note", [makeInspectorField("note", "Note", "note", note, "note")])
  var extras = extraFieldsToInspector(content.extra_fields || item.extra_fields || [])
  addInspectorSection(sections, "Extra fields", extras)
  addInspectorSection(sections, "Attachments", attachmentFields(parsed).length ? attachmentFields(parsed) : attachmentFields(item))

  return {
    title: title,
    itemType: type || "custom",
    hasTotp: inspectorHasTotp(sections),
    sections: sections
  }
}

function parseTotpCodes(raw) {
  var parsed = parseJson(raw)
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {}
  var out = {}
  var keys = Object.keys(parsed)
  for (var i = 0; i < keys.length; i++) {
    var key = keys[i]
    var value = parsed[key]
    if (value === undefined || value === null || String(value) === "") continue
    out[key] = String(value)
  }
  return out
}

function totpSecondsRemaining(nowMs, period) {
  var p = Number(period)
  if (!isFinite(p) || p <= 0) p = 30
  var sec = Math.floor(Number(nowMs) / 1000)
  if (!isFinite(sec)) sec = 0
  var rem = p - (sec % p)
  return rem === 0 ? p : rem
}

function itemKey(item) {
  if (!item) return ""
  return String(item.shareId || "") + "/" + String(item.id || "")
}

function mergeItemLists(previous, incoming) {
  var prev = {}
  var old = previous || []
  for (var i = 0; i < old.length; i++) {
    var key = itemKey(old[i])
    if (key !== "/") prev[key] = old[i]
  }
  var list = incoming || []
  var out = []
  for (var j = 0; j < list.length; j++) {
    var item = list[j]
    var cached = prev[itemKey(item)]
    out.push(cached ? mergeCached(item, cached) : item)
  }
  return out
}

function mergePartialItemLists(previous, incoming, failedShareIds) {
  var refreshed = mergeItemLists(previous, incoming)
  var failed = {}
  var ids = failedShareIds || []
  for (var i = 0; i < ids.length; i++) {
    var shareId = String(ids[i] || "")
    if (shareId !== "") failed[shareId] = true
  }
  if (Object.keys(failed).length === 0) return refreshed
  var seen = {}
  for (var j = 0; j < refreshed.length; j++) seen[itemKey(refreshed[j])] = true
  var old = previous || []
  for (var k = 0; k < old.length; k++) {
    var item = old[k]
    var key = itemKey(item)
    if (item && failed[String(item.shareId || "")] && !seen[key]) {
      refreshed.push(item)
      seen[key] = true
    }
  }
  return refreshed
}

function serializeItem(item) {
  if (!item || typeof item !== "object") return null
  return {
    id: String(item.id || ""),
    shareId: String(item.shareId || ""),
    vaultId: String(item.vaultId || ""),
    vaultName: String(item.vaultName || ""),
    title: String(item.title || ""),
    itemType: canonicalItemType(item.itemType || "login") || "login",
    username: String(item.username || ""),
    email: String(item.email || ""),
    urls: Array.isArray(item.urls) ? item.urls.slice() : [],
    createTime: String(item.createTime || ""),
    modifyTime: String(item.modifyTime || ""),
    hasTotp: item.hasTotp === true,
    state: String(item.state || "Active"),
    lastUsedAt: Number(item.lastUsedAt || 0) || 0,
    previewed: item.previewed === true
  }
}

function serializeCache(email, fetchedAt, items, refreshingAt, warning) {
  var out = []
  var list = items || []
  for (var i = 0; i < list.length; i++) {
    var row = serializeItem(list[i])
    if (row && row.id) out.push(row)
  }
  var at = Number(fetchedAt)
  if (!isFinite(at)) at = 0
  var refreshing = Number(refreshingAt)
  if (!isFinite(refreshing)) refreshing = 0
  return {
    email: String(email || ""),
    fetchedAt: at,
    refreshingAt: refreshing,
    warning: parseFetchWarning(warning),
    items: out
  }
}

function parseCache(raw) {
  var parsed = parseJson(raw)
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
    return { ok: false, email: "", fetchedAt: 0, refreshingAt: 0, warning: null, items: [] }
  var rows = asArray(parsed)
  var items = []
  for (var i = 0; i < rows.length; i++) {
    var row = rows[i]
    var item = normalizeItem(row, stringField(row, ["vaultName", "vault_name"]))
    if (item) items.push(item)
  }
  var fetchedAt = Number(parsed.fetchedAt || 0)
  if (!isFinite(fetchedAt) || fetchedAt < 0) fetchedAt = 0
  var refreshingAt = Number(parsed.refreshingAt || 0)
  if (!isFinite(refreshingAt) || refreshingAt < 0) refreshingAt = 0
  return {
    ok: fetchedAt > 0 || items.length > 0,
    email: stringField(parsed, ["email"]),
    fetchedAt: fetchedAt,
    refreshingAt: refreshingAt,
    warning: parseFetchWarning(parsed.warning),
    items: items
  }
}

function vaultsFromItems(items) {
  var seen = {}
  var out = []
  var list = items || []
  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    if (!item) continue
    var shareId = String(item.shareId || "")
    if (!shareId || seen[shareId]) continue
    seen[shareId] = true
    out.push({ shareId: shareId, name: String(item.vaultName || shareId) })
  }
  return out
}

function isSessionBlockingStatus(status) {
  var kind = String(status || "")
  return kind === "locked" || kind === "unauthenticated" || kind === "migration-required"
}

function createLoginUrls(data) {
  var urls = []
  if (!data || typeof data !== "object") return urls
  if (Array.isArray(data.urls)) {
    for (var i = 0; i < data.urls.length; i++) {
      var candidate = String(data.urls[i] || "").trim()
      if (candidate !== "") urls.push(candidate)
    }
  } else if (data.url) {
    var url = String(data.url || "").trim()
    if (url !== "") urls.push(url)
  }
  return urls
}

function clipboardClearDelayMs(seconds) {
  var value = parseInt(String(seconds), 10)
  if (!isFinite(value) || value < 0) value = 0
  if (value > 300) value = 300
  return value * 1000
}

function buildCreateLoginRequest(fields) {
  var args = ["item", "create", "login"]
  var data = fields && typeof fields === "object" ? fields : {}
  if (data.shareId) {
    args.push("--share-id=" + String(data.shareId))
  } else if (data.vaultName) {
    args.push("--vault-name", String(data.vaultName))
  }
  args.push("--from-template", "-")
  var password = data.password === undefined || data.password === null ? "" : String(data.password)
  var needsPasswordGeneration = data.generatePassword === true || password === ""
  if (needsPasswordGeneration) {
    return {
      args: args,
      stdin: "",
      needsPasswordGeneration: true
    }
  }
  return {
    args: args,
    stdin: JSON.stringify({
      title: String(data.title || ""),
      username: String(data.username || ""),
      email: String(data.email || ""),
      password: password,
      urls: createLoginUrls(data)
    }) + "\n",
    needsPasswordGeneration: false
  }
}

// ── Item merging ──────────────────────────────────────────────────────────────

// Shallow copy of an item with some fields replaced.
function withChanges(item, patch) {
  if (!item || typeof item !== "object") return item
  var next = {}
  var keys = Object.keys(item)
  for (var i = 0; i < keys.length; i++) next[keys[i]] = item[keys[i]]
  var changes = patch || {}
  var changed = Object.keys(changes)
  for (var j = 0; j < changed.length; j++) next[changed[j]] = changes[changed[j]]
  return next
}

// A fresh item from pass-cli wins, except for local usage time and, when the
// listing came back without login details, the details we already knew.
function mergeCached(fresh, cached) {
  var patch = {}
  var used = Math.max(Number(fresh.lastUsedAt || 0) || 0, Number(cached.lastUsedAt || 0) || 0)
  if (used > 0) patch.lastUsedAt = used
  if (fresh.previewed !== true && cached.previewed === true) {
    patch.username = fresh.username || cached.username || ""
    patch.email = fresh.email || cached.email || ""
    patch.urls = fresh.urls && fresh.urls.length > 0 ? fresh.urls : (cached.urls || [])
    patch.hasTotp = fresh.hasTotp === true || cached.hasTotp === true
    patch.previewed = true
  }
  return withChanges(fresh, patch)
}

// ── Filters ───────────────────────────────────────────────────────────────────

var FILTER_ORDER = ["all", "totp", "login", "alias", "note", "credit-card", "identity", "ssh-key", "wifi", "custom"]

function filterLabel(key) {
  if (key === "all") return "All"
  if (key === "totp") return "2FA"
  if (key === "login") return "Logins"
  if (key === "alias") return "Aliases"
  if (key === "note") return "Notes"
  if (key === "credit-card") return "Cards"
  if (key === "identity") return "Identities"
  if (key === "ssh-key") return "SSH"
  if (key === "wifi") return "Wi-Fi"
  return "Other"
}

function filterGlyph(key) {
  if (key === "all") return "󰒺"
  if (key === "totp") return "󰦯"
  return itemTypeGlyph(key)
}

function matchesFilter(item, filter) {
  if (!item) return false
  var key = String(filter || "all")
  if (key === "all") return true
  if (key === "totp") return item.hasTotp === true
  return canonicalItemType(item.itemType) === key
}

function matchesVault(item, shareId) {
  return !shareId || String(item && item.shareId || "") === String(shareId)
}

function filterItems(items, filter, shareId) {
  var list = items || []
  var out = []
  for (var i = 0; i < list.length; i++) {
    if (matchesVault(list[i], shareId) && matchesFilter(list[i], filter)) out.push(list[i])
  }
  return out
}

// Chips for the filter bar: "All" and every filter that has at least one item.
function filterChips(items, shareId) {
  var counts = {}
  var list = items || []
  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    if (!matchesVault(item, shareId)) continue
    counts.all = (counts.all || 0) + 1
    if (item.hasTotp === true) counts.totp = (counts.totp || 0) + 1
    var type = canonicalItemType(item.itemType) || "custom"
    counts[type] = (counts[type] || 0) + 1
  }
  var chips = []
  for (var j = 0; j < FILTER_ORDER.length; j++) {
    var key = FILTER_ORDER[j]
    if (key !== "all" && !counts[key]) continue
    chips.push({ key: key, label: filterLabel(key), glyph: filterGlyph(key), count: counts[key] || 0 })
  }
  return chips
}

function nextFilter(chips, current, step) {
  var list = chips || []
  if (list.length === 0) return "all"
  var index = 0
  for (var i = 0; i < list.length; i++) if (list[i].key === current) index = i
  index = (index + step + list.length) % list.length
  return list[index].key
}

// ── List rows ─────────────────────────────────────────────────────────────────

// Flat rows for the list view: section headers and items. `items` lists the row
// index of every item so the keyboard cursor can skip headers.
function buildListRows(sections) {
  var rows = []
  var itemRows = []
  var seen = {}
  var list = sections || []
  for (var i = 0; i < list.length; i++) {
    var section = list[i]
    var entries = []
    var sectionItems = section.items || []
    for (var j = 0; j < sectionItems.length; j++) {
      var key = itemKey(sectionItems[j])
      if (key === "/" || seen[key]) continue
      seen[key] = true
      entries.push(sectionItems[j])
    }
    if (entries.length === 0) continue
    if (section.title) rows.push({ kind: "header", title: section.title, count: entries.length, key: "h:" + section.title })
    for (var k = 0; k < entries.length; k++) {
      itemRows.push(rows.length)
      rows.push({ kind: "item", item: entries[k], key: itemKey(entries[k]), cursor: itemRows.length - 1 })
    }
  }
  return { rows: rows, items: itemRows }
}

// ── Live 2FA ──────────────────────────────────────────────────────────────────

function totpShareIds(items) {
  var seen = {}
  var out = []
  var list = items || []
  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    var shareId = item && item.hasTotp === true ? String(item.shareId || "") : ""
    if (shareId && !seen[shareId]) {
      seen[shareId] = true
      out.push(shareId)
    }
  }
  return out
}

function parseTotpFeedLine(line) {
  var parsed = parseJson(line)
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null
  if (parsed.ok !== true) return { ok: false, status: String(parsed.status || "error"), codes: {} }
  var codes = {}
  var raw = parsed.codes && typeof parsed.codes === "object" && !Array.isArray(parsed.codes) ? parsed.codes : {}
  var keys = Object.keys(raw)
  for (var i = 0; i < keys.length; i++) {
    var entry = raw[keys[i]]
    if (!entry || typeof entry !== "object" || !/^\d{6,8}$/.test(String(entry.code || ""))) continue
    var period = Number(entry.period)
    if (!isFinite(period) || period <= 0 || period > 300) period = 30
    var expires = Number(entry.expires)
    if (!isFinite(expires) || expires <= 0) expires = 0
    codes[keys[i]] = {
      code: String(entry.code),
      period: period,
      expires: expires
    }
  }
  return { ok: true, status: "ready", codes: codes }
}

// The live code for an item at `nowMs`, or null when there is none or it expired.
function liveCode(codes, item, nowMs) {
  var entry = codes ? codes[itemKey(item)] : null
  if (!entry) return null
  var remaining = entry.expires - Math.floor(Number(nowMs) / 1000)
  if (remaining <= 0 || remaining > entry.period) return null
  return { code: entry.code, remaining: remaining, fraction: remaining / entry.period }
}

function formatCode(code) {
  var text = String(code || "")
  if (text.length === 6) return text.slice(0, 3) + " " + text.slice(3)
  if (text.length === 8) return text.slice(0, 4) + " " + text.slice(4)
  return text
}

// ── Generator ─────────────────────────────────────────────────────────────────

var PASSPHRASE_SEPARATORS = ["hyphens", "spaces", "periods", "commas", "underscores", "numbers", "numbers-and-symbols"]

function clampInt(value, min, max, fallback) {
  var n = parseInt(value, 10)
  if (!isFinite(n)) n = fallback
  return Math.max(min, Math.min(max, n))
}

function generatorOptions(options) {
  var o = options || {}
  var mode = o.mode === "passphrase" ? "passphrase" : "random"
  return {
    mode: mode,
    length: clampInt(o.length, 8, 64, 20),
    uppercase: o.uppercase !== false,
    numbers: o.numbers !== false,
    symbols: o.symbols !== false,
    words: clampInt(o.words, 3, 10, 5),
    separator: PASSPHRASE_SEPARATORS.indexOf(o.separator) >= 0 ? o.separator : "hyphens",
    capitalise: o.capitalise !== false
  }
}

function generatorArgs(options) {
  var o = generatorOptions(options)
  if (o.mode === "passphrase") {
    return ["password", "generate", "passphrase",
      "--count", String(o.words),
      "--separator", o.separator,
      "--capitalise", String(o.capitalise),
      "--numbers", String(o.numbers),
      "--output", "json"]
  }
  return ["password", "generate", "random",
    "--length", String(o.length),
    "--uppercase", String(o.uppercase),
    "--numbers", String(o.numbers),
    "--symbols", String(o.symbols),
    "--output", "json"]
}

function parseGeneratedPassword(raw) {
  var parsed = parseJson(raw)
  if (parsed && typeof parsed === "object" && typeof parsed.password === "string") return parsed.password
  var text = String(raw || "").replace(/\r?\n$/, "")
  return text.indexOf("\n") < 0 && text.charAt(0) !== "{" ? text : ""
}

// Entropy of the generator settings (not of a specific password), in bits.
function generatorStrength(options) {
  var o = generatorOptions(options)
  var bits
  if (o.mode === "passphrase") {
    bits = o.words * Math.log(7776) / Math.LN2
    if (o.numbers) bits += o.words * Math.log(10) / Math.LN2 * 0.5
    if (o.capitalise) bits += 1
  } else {
    var pool = 26 + (o.uppercase ? 26 : 0) + (o.numbers ? 10 : 0) + (o.symbols ? 30 : 0)
    bits = o.length * Math.log(pool) / Math.LN2
  }
  bits = Math.round(bits)
  var level = bits >= 100 ? 4 : bits >= 75 ? 3 : bits >= 55 ? 2 : bits >= 40 ? 1 : 0
  var labels = ["Weak", "Fair", "Good", "Strong", "Excellent"]
  return { bits: bits, level: level, label: labels[level], fraction: Math.min(1, bits / 120) }
}

// ── Misc ──────────────────────────────────────────────────────────────────────

function fieldLabel(field) {
  var key = String(field || "")
  if (key === "password") return "Password"
  if (key === "username") return "Username"
  if (key === "email") return "Email"
  if (key === "totp") return "2FA code"
  if (key === "") return "Value"
  return key.charAt(0).toUpperCase() + key.slice(1)
}

// http(s) URL to hand to xdg-open, or "" when the value is not a web address.
function openableUrl(value) {
  var text = String(value || "").trim()
  if (text === "" || /\s/.test(text)) return ""
  if (!/^[a-z][a-z0-9+.-]*:/i.test(text)) text = "https://" + text
  return /^https?:\/\/[^\/\s]+/i.test(text) ? text : ""
}

function primaryUrl(item) {
  var urls = item && item.urls ? item.urls : []
  for (var i = 0; i < urls.length; i++) {
    var url = openableUrl(urls[i])
    if (url !== "") return url
  }
  return ""
}

// One quiet secondary value for list rows so titles stay scannable.
function itemBriefSubtitle(item, multiVault) {
  if (!item) return ""
  var type = canonicalItemType(item.itemType)
  var title = String(item.title || "").trim().toLowerCase()
  if (type && type !== "login") {
    if (type === "alias") {
      var aliasAddr = String(item.email || "").trim()
      if (aliasAddr !== "" && aliasAddr.toLowerCase() !== title) return aliasAddr
    }
    var label = itemTypeLabel(type)
    var vault = multiVault ? String(item.vaultName || "").trim() : ""
    if (vault && vault.toLowerCase() !== title) return label + " · " + vault
    return label
  }
  var urls = item.urls || []
  var candidates = [item.username, item.email, displayHost(urls.length > 0 ? urls[0] : "")]
  for (var i = 0; i < candidates.length; i++) {
    var value = String(candidates[i] || "").trim()
    if (value !== "" && value.toLowerCase() !== title) return value
  }
  return multiVault ? String(item.vaultName || "").trim() : ""
}

// ── System-wide autofill context ─────────────────────────────────────────────

var BROWSER_CLASS_PATTERNS = [
  /^brave(-origin|-browser)?$/i,
  /^chromium(-browser)?$/i,
  /^google-chrome(-beta|-unstable|-canary)?$/i,
  /^firefox(-esr|-developer-edition|-nightly)?$/i,
  /^librewolf$/i,
  /^zen(-browser|-alpha|-twilight)?$/i,
  /^vivaldi(-stable|-snapshot)?$/i,
  /^microsoft-edge(-beta|-dev|-canary)?$/i,
  /^helium(-browser)?$/i,
  /^opera$/i,
  /^floorp$/i,
  /^waterfox$/i,
  /^epiphany$/i,
  /^org\.gnome\.epiphany$/i,
  /^qutebrowser$/i,
  /^tor[- ]?browser$/i,
  /^mullvad[- ]?browser$/i,
  /^ungoogled-chromium$/i,
  /^thorium(-browser)?$/i,
  /^(chrome|brave|chromium|vivaldi|msedge|helium)-.*-default$/i
]

function normalizeTag(tag) {
  return String(tag || "").trim().toLowerCase().replace(/\*$/, "")
}

function parseExcludedApps(raw) {
  return String(raw || "")
    .split(/[,\n]+/)
    .map(function (entry) { return entry.trim().toLowerCase() })
    .filter(function (entry) { return entry !== "" })
}

function isBrowserWindow(win, extraExcluded) {
  if (!win || typeof win !== "object") return false
  var tags = Array.isArray(win.tags) ? win.tags : []
  for (var i = 0; i < tags.length; i++) {
    var t = normalizeTag(tags[i])
    if (t === "chromium-based-browser" || t === "firefox-based-browser") return true
  }
  var classes = [
    String(win.appClass || win.class || "").trim(),
    String(win.initialClass || "").trim()
  ].filter(function (c) { return c !== "" })
  var extras = Array.isArray(extraExcluded) ? extraExcluded : parseExcludedApps(extraExcluded)
  for (var j = 0; j < classes.length; j++) {
    var cls = classes[j]
    var lower = cls.toLowerCase()
    if (extras.indexOf(lower) >= 0) return true
    for (var k = 0; k < BROWSER_CLASS_PATTERNS.length; k++) {
      if (BROWSER_CLASS_PATTERNS[k].test(cls)) return true
    }
  }
  return false
}

function isTerminalWindow(win) {
  if (!win || typeof win !== "object") return false
  var tags = Array.isArray(win.tags) ? win.tags : []
  for (var i = 0; i < tags.length; i++) {
    if (normalizeTag(tags[i]) === "terminal") return true
  }
  var cls = String(win.appClass || win.class || "").trim().toLowerCase()
  return /^(alacritty|ghostty|com\.mitchellh\.ghostty|kitty|foot|footclient|wezterm|org\.wezfurlong\.wezterm|org\.omarchy\.agent|org\.omarchy\.terminal|konsole|gnome-terminal|tilix|terminator|urxvt|xterm|st)$/.test(cls)
}

var REVERSE_DNS_GENERIC_SEGMENTS = {
  "client": true, "desktop": true, "app": true, "default": true, "window": true,
  "bin": true, "gui": true, "com": true, "org": true, "io": true, "net": true,
  "dev": true, "me": true, "fr": true, "uk": true, "de": true, "eu": true,
  "im": true, "md": true
}

function reverseDnsAppSegment(cls) {
  var raw = String(cls || "").trim()
  if (raw === "") return ""
  if (raw.indexOf(".") < 0) return raw
  var parts = raw.split(".").filter(function (p) { return p.trim() !== "" })
  if (parts.length === 0) return ""
  for (var i = parts.length - 1; i >= 0; i--) {
    var lower = parts[i].trim().toLowerCase()
    if (!REVERSE_DNS_GENERIC_SEGMENTS[lower]) return parts[i].trim()
  }
  return parts[parts.length - 1].trim()
}

function targetAppLabel(win) {
  if (!win || typeof win !== "object") return ""
  var sso = detectSsoProvider(win)
  if (sso !== "") return sso
  if (isTerminalWindow(win)) return "Terminal"
  var cls = String(win.appClass || win.class || win.initialClass || "").trim()
  if (cls !== "") {
    var name = reverseDnsAppSegment(cls).replace(/[-_]+/g, " ").trim()
    if (name !== "") return name.charAt(0).toUpperCase() + name.slice(1)
  }
  var title = String(win.title || "").trim()
  return title.length > 28 ? title.slice(0, 27) + "…" : title
}

function fieldKindLabel(kind) {
  var k = String(kind || "").toLowerCase()
  if (k === "password") return "Password field"
  if (k === "email") return "Email field"
  if (k === "login-text") return "Login"
  if (k === "otp") return "2FA field"
  if (k === "terminal") return "Terminal"
  if (k === "text") return "Text field"
  return ""
}

// Pick the primary Enter action for an item given the active target context.
// Returns { mode: "password"|"login"|"totp"|"username"|"email"|"field"|"open", label: string, field?: string }.
function primaryAutofillAction(item, target) {
  if (!item) return { mode: "open", label: "open" }
  var type = canonicalItemType(item.itemType)
  var hasPassword = primaryCopyField(item) !== ""
  var hasEmail = String(item.email || "").trim() !== ""
  var hasUser = String(item.username || item.email || "").trim() !== ""
  var fieldKind = target && target.field ? String(target.field.kind || "") : ""
  var isTerm = !!(target && target.isTerminal)

  if (type === "alias" && hasEmail)
    return { mode: "email", label: "fill alias" }
  if (type === "credit-card")
    return { mode: "field", field: "number", label: "fill card" }
  if (type === "wifi")
    return { mode: "field", field: "password", label: "fill Wi-Fi" }
  if (type === "ssh-key")
    return { mode: "field", field: "public_key", label: "fill key" }
  if (type === "note")
    return { mode: "field", field: "note", label: "fill note" }
  if (type === "identity")
    return { mode: "field", field: "email", label: "fill email" }
  if (fieldKind === "otp" && item.hasTotp === true)
    return { mode: "totp", label: "fill 2FA" }
  if ((fieldKind === "email" || fieldKind === "login-text") && hasUser)
    return hasPassword && !isTerm
      ? { mode: "login", label: "fill login" }
      : { mode: "email", label: "fill email" }
  if (hasPassword)
    return { mode: "password", label: "fill" }
  if (item.hasTotp === true)
    return { mode: "totp", label: "fill 2FA" }
  if (hasUser)
    return { mode: "username", label: "fill user" }
  return { mode: "open", label: "open" }
}

// Read this plugin's bar entry settings from ~/.config/omarchy/shell.json.
function pluginSettingsFromShellConfig(raw) {
  var cfg = parseJson(raw)
  if (!cfg || !cfg.bar || !cfg.bar.layout) return {}
  var sections = ["left", "centerBegin", "center", "centerEnd", "tray", "right"]
  for (var s = 0; s < sections.length; s++) {
    var entries = cfg.bar.layout[sections[s]]
    if (!Array.isArray(entries)) continue
    for (var i = 0; i < entries.length; i++) {
      var entry = entries[i]
      if (entry && (entry.id === "io.github.cempack.proton-pass" || entry.id === "elliot.proton-pass"))
        return entry
    }
  }
  return {}
}

// ── Hide-my-email aliases & Quick Actions ────────────────────────────────────

function aliasPrefixFor(hint) {
  var raw = String(hint || "").trim().toLowerCase()
  // Prefer the app-identifying segment of reverse-DNS classes (e.g. com.stremio.Stremio -> stremio, com.spotify.Client -> spotify).
  if (/^[a-z0-9_-]+(\.[a-z0-9_-]+)+$/.test(raw)) {
    raw = reverseDnsAppSegment(raw).toLowerCase()
  }
  var clean = foldText(raw)
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 28)
    .replace(/-+$/g, "")
  if (clean.length < 2) return "omarchy"
  return clean
}

function buildCreateAliasArgs(prefix, shareId) {
  var safePrefix = aliasPrefixFor(prefix)
  var args = ["item", "alias", "create", "--prefix", safePrefix]
  var sid = String(shareId || "").trim()
  if (sid !== "") args.push("--share-id=" + sid)
  args.push("--output", "json")
  return args
}

function parseCreatedAlias(raw) {
  var parsed = parseJson(raw)
  if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
    if (parsed.ok === false) return ""
    var inner = parsed.item && typeof parsed.item === "object" ? parsed.item
      : (parsed.alias && typeof parsed.alias === "object" ? parsed.alias
        : (parsed.data && typeof parsed.data === "object" ? parsed.data : parsed))
    var innerContent = inner.content && typeof inner.content === "object" ? inner.content : null
    var tagged = innerContent ? taggedContent(innerContent).payload : null
    var addr = stringField(inner, ["alias_email", "aliasEmail", "email"])
      || stringField(tagged, ["alias_email", "aliasEmail", "email"])
      || stringField(innerContent, ["alias_email", "aliasEmail", "email"])
      || stringField(parsed, ["alias_email", "aliasEmail", "email"])
    var trimmed = addr.trim()
    if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) return trimmed
    return ""
  }
  var text = cleanCliText(raw)
  var match = text.match(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/)
  return match ? match[0] : ""
}

function quickActionsFor(accountEmail, canAutofill, query, fieldKind) {
  var email = String(accountEmail || "").trim()
  var verb = canAutofill ? "fill" : "copy"
  var fk = String(fieldKind || "").toLowerCase()
  var all = []
  if (email !== "") {
    all.push({
      id: "action:my-email",
      action: "my-email",
      title: "My email",
      subtitle: email,
      glyph: "󰇮",
      hint: "↵ " + verb,
      keywords: foldText("my email mail address mon adresse courriel " + email)
    })
  }
  all.push({
    id: "action:new-alias",
    action: "new-alias",
    title: "New hide-my-email alias",
    subtitle: "Create in Proton Pass & " + verb,
    glyph: "󰗹",
    hint: "↵ create",
    keywords: foldText("new alias hide my email disposable mask anonym creer masquer adresse courriel")
  })
  all.push({
    id: "action:gen-password",
    action: "gen-password",
    title: "Generate password",
    subtitle: "20-character strong random",
    glyph: "󰟵",
    hint: "↵ " + verb,
    keywords: foldText("generate password random mot de passe strong generer aleatoire")
  })

  var q = foldText(query).trim()
  if (q === "") {
    // Keep default list calm: put Email/Alias first on email fields, Generate on password fields, none on 2FA fields.
    if (fk === "otp") return []
    if (fk === "email") return all.filter(function (a) { return a.action !== "gen-password" })
    if (fk === "password") return all.filter(function (a) { return a.action === "gen-password" })
    return all
  }
  var terms = q.split(/\s+/).filter(function (t) { return t !== "" })
  return all.filter(function (a) {
    for (var i = 0; i < terms.length; i++) {
      if (a.keywords.indexOf(terms[i]) < 0) return false
    }
    return true
  })
}

