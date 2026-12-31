#!/usr/bin/env python3
"""Adds a platform for every system Batocera runs that ES-DE has no system for, from Batocera's own catalog
(batocera.linux, GPL, the same project bios/ already comes from).

ES-DE's es_systems.xml stays the source of the platforms it has: an existing platform is never changed, and a
Batocera system that is the same machine as one (RENAMES, judged by Batocera's name against the platform's) is
left to it. Every other Batocera system whose `hardware` is a console, computer, portable or arcade board becomes
platforms/<batocera id>.json, so the BIOS sets from_batocera.py files under that id reach it:

- `name`: Batocera's name, with its maker in front when the name leaves the maker out ("Atom" by Acorn Computers
  is "Acorn Computers Atom"), as ES-DE names systems (display_name has the exceptions);
- `extensions`: the union of every Batocera emulator's and core's resolved file_extensions for the system, as
  Batocera's builder computes its es_systems.cfg <extension> (batocera_systems.py has the rules);
- `retroArchCore`: none. The field is the ANDROID core RetroArch loads (from_esde_systems.py), and Batocera's
  providers are its Linux builds, so nothing here says which Android core exists;
- `theme`: Batocera's theme for the system (its id unless es_systems.yml names one).

Left out: Batocera's `port` systems (one game's source port each; games with their own engine go through engines/),
its `system` and `library` folders (screenshots, recordings, applications, Moonlight), and windows_installers (a
folder for installers, not a machine).

Usage: from_batocera_systems.py <batocera.linux checkout>   (then generator/build.py)
The checkout needs package/**/*.emulator.yml, package/**/*.core.yml and
package/batocera/emulationstation/batocera-es-system/es_systems.yml.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batocera_systems  # noqa: E402
import build  # noqa: E402
import from_batocera  # noqa: E402
import tree  # noqa: E402

HARDWARE = {"console", "computer", "portable", "arcade"}
SKIP = {"windows_installers"}

# Batocera system id -> the platform here for the same machine (Batocera's name -> the platform's ES-DE name).
RENAMES = {
    "3ds": "n3ds",                 # "3DS" -> "Nintendo 3DS"
    "c20": "vic20",                # "Commodore VIC-20" -> "Commodore VIC-20"
    "cplus4": "plus4",             # "Commodore Plus4" -> "Commodore Plus/4"
    "jaguar": "atarijaguar",       # "Jaguar" -> "Atari Jaguar"
    "jaguarcd": "atarijaguarcd",   # "Jaguar CD" -> "Atari Jaguar CD"
    "sg1000": "sg-1000",           # "SG-1000" -> "Sega SG-1000"
    "thomson": "moto",             # "Thomson - MO/TO (Theodore)" -> "Thomson MO/TO Series"
    "wswan": "wonderswan",         # "WonderSwan" -> "Bandai WonderSwan"
    "wswanc": "wonderswancolor",   # "WonderSwan Color" -> "Bandai WonderSwan Color"
}
# The BIOS importer's renames are the same judgement for the same ids (from_batocera.ID_MAP has the reasons).
RENAMES.update({k: v for k, v in from_batocera.ID_MAP.items() if k != v})


# Batocera's manufacturer is not a maker's name for these (a category, or the person behind a homebrew machine).
NO_MAKER_PREFIX = {"Arcade", "Fantasy", "Ports", "Various"}
NO_MAKER_PREFIX_IDS = {"bennugd", "commanderx16", "gametank"}


def display_name(system_id, system):
    """Batocera's name, with a single maker in front when the name leaves the maker out (consoles, computers and
    portables only: an arcade board's name is kept as Batocera has it)."""
    name = str(system["name"]).strip()
    maker = str(system.get("manufacturer") or "").strip()
    if (not maker or system.get("hardware") == "arcade" or system_id in NO_MAKER_PREFIX_IDS
            or maker in NO_MAKER_PREFIX or "/" in maker or "&" in maker):
        return name
    words = {build.name_key(w) for w in maker.split()} - {""}
    if any(w in build.name_key(name) for w in words):
        return name
    return maker + " " + name


def new_platforms(systems, existing):
    """The platform rows to add: {id: row}."""
    taken = {build.name_key(i) for i in existing}
    taken |= {build.name_key(r.get("name", "")) for r in existing.values()}
    rows = {}
    for system_id, system in sorted(systems.items()):
        if system_id in existing or system_id in RENAMES or system_id in SKIP:
            continue
        if system.get("hardware") not in HARDWARE or not system["extensions"]:
            continue
        name = display_name(system_id, system)
        if build.name_key(name) in taken:
            raise SystemExit(f"{system_id}: the name {name!r} is already a platform's; add it to RENAMES or fix it")
        taken.add(build.name_key(name))
        rows[system_id] = {
            "id": system_id,
            "name": name,
            "extensions": system["extensions"],
            "retroArchCore": None,
            "theme": system["theme"],
        }
    return rows


def main(checkout):
    systems = batocera_systems.systems(checkout)
    missing = [target for target in RENAMES.values() if target not in {r["id"] for r in tree.rows("platforms")}]
    if missing:
        raise SystemExit("RENAMES points at platforms that do not exist: " + ", ".join(missing))
    existing = {row["id"]: row for row in tree.rows("platforms")}
    rows = new_platforms(systems, existing)
    for row in rows.values():
        tree.write("platforms", row)
    print(f"{len(systems)} Batocera systems; {len(rows)} platforms added; run generator/build.py")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
