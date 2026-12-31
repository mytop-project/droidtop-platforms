#!/usr/bin/env python3
"""Generates emulators/ and systems/: which programs run each platform's games on Linux, Windows, macOS and
Android, and how a launcher finds and starts them (mytop-project/tracker#1027).

Two sources, both read, never run:

- ES-DE (gitlab.com/es-de/emulationstation-de, MIT): resources/systems/<os>/es_systems.xml gives every system's
  launch commands on that OS, in order (the first is ES-DE's default), and <os>/es_find_rules.xml says where each
  %EMULATOR_X% program is found. ES-DE's system ids are the platform ids here.
- Batocera (batocera.linux, GPL): the Linux emulators and libretro cores its *.emulator.yml / *.core.yml files
  give each system (batocera_systems.py reads them as Batocera's builder does). Batocera launches through its own
  Python generators, so its entries carry a core or an emulator but no command. A Batocera core whose package
  installs an upstream libretro build under another name (libretro-genesisplusgx.mk installs genesis_plus_gx as
  genesisplusgx) is matched to ES-DE's runner for that upstream core.

emulators/<id>.json: {id, name, find: {<os>: {<ES-DE rule type>: [entries]}}}. The id is ES-DE's find-rule name in
lower case, or Batocera's emulator name where ES-DE has none.

systems/<platform id>.json: {systemId, runners: [{emulator, label, os: {<os>: {command?, core?, default?}},
sources}]}. `command` is ES-DE's command verbatim, in ES-DE's own variables; `core` is the libretro core's name on
that OS; `default` marks ES-DE's first command for the system on that OS; `batocera` names the Batocera emulator
or core ("mame", "libretro/mame") that runs the system on Linux.

Usage: from_runners.py <es-de checkout> <batocera.linux checkout>   (then generator/build.py)
"""
import collections
import json
import os
import pathlib
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batocera_systems  # noqa: E402
import build  # noqa: E402
import from_batocera_systems  # noqa: E402
import tree  # noqa: E402

OSES = ("linux", "windows", "macos", "android")
FIND_TYPES = ("systempath", "staticpath", "winregistrypath", "winregistryvalue", "androidpackage")
EMULATOR_TOKEN = re.compile(r"%EMULATOR_([^%\s]+)%")
CORE_FILE = re.compile(r"[\\/]([A-Za-z0-9_+\-]+?)_libretro(?:_android)?\.(?:so|dll|dylib)\b")
# Batocera's name -> ES-DE's find-rule name, for one program both name differently (by the program each starts).
BATOCERA_EMULATORS = {
    "fsuae": "fs-uae",
    "tic80": "tic-80",
    "vpinball": "visual-pinball",
}
MK_RENAME = re.compile(r"([A-Za-z0-9_+\-]+)_libretro\.so\s+\S*?/usr/lib/libretro/([A-Za-z0-9_+\-]+)_libretro\.so")


def emulator_id(name):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-")


def esde_find_rules(es_root):
    """{emulator id: {os: {rule type: [entries]}}} from ES-DE's four find-rule files."""
    rules = {}
    for os_name in OSES:
        root = ET.parse(es_root / "resources/systems" / os_name / "es_find_rules.xml").getroot()
        for emulator in root.findall("emulator"):
            found = {}
            for rule in emulator.findall("rule"):
                kind = rule.get("type")
                if kind in FIND_TYPES:
                    found.setdefault(kind, []).extend((e.text or "").strip() for e in rule.findall("entry") if (e.text or "").strip())
            if found:
                rules.setdefault(emulator_id(emulator.get("name")), {})[os_name] = found
    return rules


def esde_commands(es_root):
    """{system id: [(os, label, emulator id, core or None, command, is default)]} in ES-DE's order."""
    commands = collections.defaultdict(list)
    for os_name in OSES:
        root = ET.parse(es_root / "resources/systems" / os_name / "es_systems.xml").getroot()
        for system in root.findall("system"):
            first = True
            for command in system.findall("command"):
                text = " ".join((command.text or "").split())
                match = EMULATOR_TOKEN.search(text)
                if not match:
                    continue
                core = CORE_FILE.search(text)
                label = (command.get("label") or "").strip() or match.group(1)
                commands[system.findtext("name")].append(
                    (os_name, label, emulator_id(match.group(1)), core.group(1) if core else None, text, first))
                first = False
    return commands


def batocera_core_names(bat_root):
    """{Batocera core name: upstream libretro name} where a package installs a core under another name."""
    names = {}
    for mk in (bat_root / "package/batocera/emulators/retroarch/libretro").rglob("*.mk"):
        text = mk.read_text(encoding="utf-8", errors="replace").replace("\\\n", " ")
        for upstream, installed in MK_RENAME.findall(text):
            names.setdefault(installed, set()).add(upstream)
    shared = collections.Counter(next(iter(v)) for v in names.values() if len(v) == 1)
    # Two Batocera builds of one upstream core (genesisplusgx and genesisplusgx-expanded) stay apart.
    return {k: next(iter(v)) for k, v in names.items() if len(v) == 1 and shared[next(iter(v))] == 1}


def generate(es_root, bat_root, platform_ids):
    es_root, bat_root = pathlib.Path(es_root), pathlib.Path(bat_root)
    find = esde_find_rules(es_root)
    commands = esde_commands(es_root)
    renames = from_batocera_systems.RENAMES
    core_names = batocera_core_names(bat_root)

    labels = collections.defaultdict(collections.Counter)
    systems = {}
    for system_id, entries in commands.items():
        if system_id not in platform_ids:
            continue
        runners = {}
        for os_name, label, emu, core, command, first in entries:
            runner = runners.setdefault((emu, label), {"emulator": emu, "label": label, "os": {}, "sources": ["es-de"]})
            entry = {"command": command}
            if core:
                entry["core"] = core
            if first:
                entry["default"] = True
            runner["os"].setdefault(os_name, entry)
            if emu != "retroarch":
                labels[emu][label.replace(" (Standalone)", "").strip()] += 1
        systems[system_id] = list(runners.values())

    for (bat_system, providers) in batocera_systems.providers(bat_root / "package").items():
        system_id = renames.get(bat_system, bat_system)
        if system_id not in platform_ids:
            continue
        runners = systems.setdefault(system_id, [])
        for label, _ in providers:
            emulator, _, core = label.partition("/")
            if emulator == "libretro":
                upstream = core_names.get(core, core)
                match = next((r for r in runners if r["emulator"] == "retroarch"
                              and r["os"].get("linux", {}).get("core") == upstream), None)
                if match is None:
                    match = {"emulator": "retroarch", "label": upstream, "os": {"linux": {"core": upstream}}, "sources": []}
                    runners.append(match)
            else:
                emu = BATOCERA_EMULATORS.get(emulator_id(emulator), emulator_id(emulator))
                match = next((r for r in runners if r["emulator"] == emu), None)
                if match is None:
                    # Batocera's one "vice" is ES-DE's per-machine VICE program on that system (vice-x64sc on c64).
                    family = [r for r in runners if r["emulator"].startswith(emu + "-")]
                    match = family[0] if len({r["emulator"] for r in family}) == 1 else None
                if match is None:
                    match = {"emulator": emu, "label": None, "os": {}, "sources": []}
                    runners.append(match)
            match["os"].setdefault("linux", {})["batocera"] = label
            if "batocera" not in match["sources"]:
                match["sources"].append("batocera")

    used = {r["emulator"] for runners in systems.values() for r in runners}
    emulators = {}
    for emu in sorted(used):
        if emu == "retroarch":
            name = "RetroArch"
        elif labels[emu]:
            name = labels[emu].most_common(1)[0][0]
        else:
            name = emu
        emulators[emu] = {"id": emu, "name": name, "find": find.get(emu, {})}
    for runners in systems.values():
        for runner in runners:
            if runner["label"] is None:
                runner["label"] = emulators[runner["emulator"]]["name"]
    return emulators, {k: {"systemId": k, "runners": v} for k, v in sorted(systems.items()) if v}


def write_collection(name, rows, meta):
    directory = pathlib.Path(build.ROOT) / name
    directory.mkdir(exist_ok=True)
    for old in directory.glob("*.json"):
        if not old.name.startswith("_"):
            old.unlink()
    (directory / "_meta.json").write_text(build.dump(meta), encoding="utf-8")
    (directory / "_order.json").write_text(build.dump({"order": sorted(rows)}), encoding="utf-8")
    for row_id, row in rows.items():
        (directory / (row_id + ".json")).write_text(build.dump(row), encoding="utf-8")


def git_head(path):
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def main(es_root, bat_root):
    platform_ids = {row["id"] for row in tree.rows("platforms")}
    emulators, systems = generate(es_root, bat_root, platform_ids)
    es_commit, bat_commit = git_head(es_root), git_head(bat_root)
    write_collection("emulators", emulators, {
        "version": 1,
        "source": "ES-DE es_find_rules.xml, linux/windows/macos/android (MIT) at " + es_commit
                  + "; Batocera emulator names (GPL) at " + bat_commit + " -- regenerate with generator/from_runners.py",
    })
    write_collection("systems", systems, {
        "version": 1,
        "source": "ES-DE es_systems.xml, linux/windows/macos/android (MIT) at " + es_commit
                  + "; Batocera *.emulator.yml and *.core.yml (GPL) at " + bat_commit
                  + " -- regenerate with generator/from_runners.py",
        "commands": "ES-DE's own launch commands and variables (%EMULATOR_X%, %CORE_RETROARCH%, %ROM%, ...), verbatim",
    })
    total = sum(len(s["runners"]) for s in systems.values())
    print(f"emulators/: {len(emulators)}; systems/: {len(systems)} systems, {total} runners; run generator/build.py")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2]))
