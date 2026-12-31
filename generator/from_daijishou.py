#!/usr/bin/env python3
"""Regenerate the Daijishou-derived player entries from Daijishou's own
public sources:

  1. The Start-Arguments wiki page (the current seed's original source):
     https://raw.githubusercontent.com/wiki/TapiocaFox/Daijishou/Start-Arguments.md
  2. The community platform database (referenced by droidtop's own
     folder-name alias table): https://github.com/Jetup13/DaijishouExp -
     per-platform JSON files carrying player definitions.

Usage: from_daijishou.py <workdir>   (then generator/build.py)

Fetches (or reuses a checkout in <workdir>), parses, and merges the same
way from_esde.py does: the rows already in players/ win on id, new ones are
additive, deduped by (systemId, pkg, argumentsTemplate), and written as players/<id>.json. RetroArch
core entries are excluded (droidtop's DefaultPlayers covers libretro).

Platform-name mapping: only Daijishou shortnames that exactly match an
ES-DE system id are emitted; the rest are reported for manual aliasing,
never guessed.
"""
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tree  # noqa: E402

workdir = Path(sys.argv[1])
workdir.mkdir(parents=True, exist_ok=True)

WIKI_URL = "https://raw.githubusercontent.com/wiki/TapiocaFox/Daijishou/Start-Arguments.md"
wiki_md = workdir / "Start-Arguments.md"
if not wiki_md.is_file():
    urllib.request.urlretrieve(WIKI_URL, wiki_md)

exp_dir = workdir / "DaijishouExp"
if not exp_dir.is_dir():
    subprocess.run(["git", "clone", "--depth=1", "https://github.com/Jetup13/DaijishouExp", str(exp_dir)], check=True)

players = []
report = []

# Daijishou shortname -> the platform id here for the same system. The machine is named by the shortname's heading on
# Daijishou's Start-Arguments wiki page (WIKI_URL) against the platform's ES-DE name in platforms/<id>.json; jaguarcd's
# rows are labelled "jaguarcd - IrataJaguar", the Jaguar CD side of the IrataJaguar emulator. The row id keeps the
# shortname, so an id never changes; only systemId does. ndsi, pspminis, snesmsu1 and wiiware are software for the
# platform they map to (ES-DE lists .dsi under nds), and every row Daijishou gives them repeats one already on that
# platform, so the shape dedupe below drops them. Shortnames with no platform here (ebook, videos, moonlight, vc4000)
# keep their own id and stay listed in unresolved-references.json.
SHORTNAME_TO_PLATFORM = {
    "3ds": "n3ds",                 # Nintendo 3DS
    "jaguar": "atarijaguar",       # Atari Jaguar
    "jaguarcd": "atarijaguarcd",   # Atari Jaguar CD
    "lynx": "atarilynx",           # Atari Lynx
    "master": "mastersystem",      # Sega Master System
    "tgcd": "tg-cd",               # TurboGrafx CD
    "ws": "wonderswan",            # WonderSwan
    "wsc": "wonderswancolor",      # WonderSwan Color
    "ndsi": "nds",                 # Nintendo DSi
    "pspminis": "psp",             # PlayStation Portable Minis
    "snesmsu1": "snes",            # Super Nintendo Entertainment System MSU1
    "wiiware": "wii",              # Nintendo WiiWare
}

def add(system_id, label, pkg, template, kill=False):
    if "retroarch" in pkg:
        return
    players.append({
        "id": f"daijishou-{system_id}-{re.sub('[^a-z0-9]+', '-', pkg.lower())}",
        "systemId": SHORTNAME_TO_PLATFORM.get(system_id, system_id),
        "label": label,
        "pkg": pkg,
        "argumentsTemplate": template
            .replace("{file.uri}", "{file.uri}")
            .replace("{file.path}", "{file.path}"),
        "killPackageProcesses": kill,
    })

# --- platform database JSONs (real structure: root.platform.shortname +
# root.playerList[].amStartArguments, newline-separated am args using
# {file.path}/{file.uri}/{tags.*} placeholders) ---
SUPPORTED_PLACEHOLDER = re.compile(r"\{(?!file\.(?:path|uri)\})[^}]+\}")
for platform_file in sorted(exp_dir.glob("platforms/*.json")):
    try:
        data = json.loads(platform_file.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        continue
    shortname = (data.get("platform") or {}).get("shortname")
    if not shortname:
        report.append(("no-shortname", platform_file.name))
        continue
    for player in (data.get("playerList") or []):
        raw = (player.get("amStartArguments") or "").replace(chr(10), " ")
        args = " ".join(raw.split())
        name = player.get("name") or player.get("uniqueId") or ""
        pkg_match = re.search(r"-n\s+([A-Za-z0-9_.]+)/", args)
        if not args or not pkg_match:
            continue
        if SUPPORTED_PLACEHOLDER.search(args):
            report.append(("unsupported-placeholder", shortname, name))
            continue
        add(shortname, name, pkg_match.group(1), args, bool(player.get("killPackageProcesses")))

existing = tree.rows("players")
seen_ids = {p["id"] for p in existing}
seen_shape = {(p["systemId"], p["pkg"], p["argumentsTemplate"]) for p in existing}
added = [
    p for p in players
    if p["id"] not in seen_ids and (p["systemId"], p["pkg"], p["argumentsTemplate"]) not in seen_shape
]
for player in added:
    tree.write("players", player)
print(f"daijishou parsed: {len(players)}, new after merge: {len(added)}, total: {len(existing) + len(added)}; run generator/build.py", file=sys.stderr)
for r in report[:10]:
    print("  note:", *r, file=sys.stderr)
