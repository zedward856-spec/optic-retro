#!/usr/bin/env python3
"""make-games-json.py OUT.json — the "Get games" catalogue, from Homebrew Hub (hh3.gbdev.io).

Homebrew Hub hosts free homebrew with the authors' consent (it takes requests from copyright
holders). Only entries tagged as games with a playable ROM file are kept. The app downloads the
ROM and its screenshot straight from Homebrew Hub; this file only lists them.
"""
import json, sys, time, urllib.parse, urllib.request

API = "https://hh3.gbdev.io/api/search"
STATIC = "https://hh3.gbdev.io/static"
PLATFORMS = {"GB": "gb", "GBC": "gbc", "GBA": "gba", "NES": "nes"}
EXT = {"gb": (".gb",), "gbc": (".gbc", ".cgb", ".gb"), "gba": (".gba",), "nes": (".nes",)}


def get(params):
    url = API + "?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "optic-retro-catalogue"}), timeout=30) as r:
                return json.load(r)
        except Exception:
            time.sleep(2 + attempt * 3)
    raise SystemExit(f"failed: {url}")


out = {"source": "Homebrew Hub (hh3.gbdev.io)", "made": time.strftime("%Y-%m-%d"), "systems": {}}
for plat, sid in PLATFORMS.items():
    games, page = [], 1
    while True:
        d = get({"platform": plat, "page": page})
        for e in d.get("entries", []):
            if e.get("typetag") != "game":
                continue
            files = [f for f in e.get("files", []) if f.get("playable") and f["filename"].lower().endswith(EXT[sid])]
            if not files:
                continue
            f = next((f for f in files if f.get("default")), files[0])
            base = f"{STATIC}/{e['basepath']}/entries/{urllib.parse.quote(e['slug'])}/"
            shots = e.get("screenshots") or []
            dev = e.get("developer")
            if isinstance(dev, dict):
                dev = [dev]
            if isinstance(dev, list):
                dev = ", ".join(x.get("name", "") if isinstance(x, dict) else str(x) for x in dev)
            games.append({"id": e["slug"], "title": (e.get("title") or e["slug"]).strip(), "by": str(dev or "")[:60],
                          "license": e.get("license") or "", "file": f["filename"].split("/")[-1],
                          "url": base + urllib.parse.quote(f["filename"]),
                          "cover": base + urllib.parse.quote(shots[0]) if shots else ""})
        if page >= d.get("page_total", 1):
            break
        page += 1
    games.sort(key=lambda g: g["title"].lower())
    out["systems"][sid] = games
    print(sid, len(games), file=sys.stderr)
json.dump(out, open(sys.argv[1], "w"), ensure_ascii=False, separators=(",", ":"))
