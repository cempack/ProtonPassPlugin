#!/usr/bin/env python3
"""Write a fake metadata cache for the UI harness (no real vault data)."""

import json
import sys
import time

now = int(time.time() * 1000)


def item(n: int, title: str, **extra) -> dict:
    base = {
        "id": f"item{n}", "shareId": "share1", "vaultId": "v1", "vaultName": "Personal", "title": title,
        "itemType": "login", "username": "", "email": "", "urls": [],
        "createTime": "2026-01-01T00:00:00", "modifyTime": "2026-06-01T00:00:00",
        "hasTotp": False, "state": "Active", "lastUsedAt": now - n * 3_600_000, "previewed": True,
    }
    base.update(extra)
    return base


items = [
    item(1, "GitHub", username="octocat", email="octo@example.com", urls=["https://github.com"], hasTotp=True,
         hasPasskey=True, passkeyCount=1, passkeyDomains=["github.com"]),
    item(2, "Discord", email="main@example.com", urls=["https://discord.com"], hasTotp=True),
    item(3, "Discord", username="alt-handle", urls=["https://discord.com"]),
    item(4, "Discord", email="work@example.com", urls=["https://discord.com"]),
    item(5, "Proton Pass", email="me@proton.me", urls=["https://pass.proton.me"], pinned=True, pinChangedAt=now - 1000),
    item(6, "Microsoft", email="me@outlook.com", urls=["https://login.live.com"], hasPasskey=True, passkeyCount=2,
         passkeyDomains=["login.microsoft.com", "login.live.com"], pinned=True, pinChangedAt=now - 2000),
    item(7, "Amazon Web Services", username="admin", urls=["https://aws.amazon.com"], hasTotp=True),
    item(8, "Home Wi-Fi", itemType="wifi"),
    item(9, "Shop alias", itemType="alias", email="shop.x1@passmail.net"),
    item(10, "Visa", itemType="credit-card"),
    item(11, "A very long title that should elide gracefully in the row", email="long@example.com",
         urls=["https://example.org"], hasPasskey=True, passkeyCount=1, passkeyDomains=["example.org"], hasTotp=True),
    item(12, "Recovery codes", itemType="note"),
]
json.dump(
    {"email": "me@proton.me", "fetchedAt": now, "refreshingAt": 0, "warning": None, "items": items},
    open(sys.argv[1], "w"),
)
