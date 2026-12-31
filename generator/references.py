"""Checks that build.py runs on top of each collection's own rules: the shape the apps' parsers need, and the ids one
row names in another collection.

Why each rule is here, in the apps' own words:

- droidtop's engine registry parser (mytop-project/oniidroid e4c648c,
  library-core/src/main/kotlin/dev/droidtop/library/EngineRegistry.kt `parseDetect`) throws on a condition that is
  missing a field, which rejects the whole downloaded registry, and silently drops a whole rule whose condition
  type it does not know, so a misspelt type is an engine that is never detected again.
- Its `parseStrategies` skips a strategy name that is not a `GameLaunchStrategy`
  (game-runner-model/src/main/kotlin/dev/droidtop/library/GameLaunchStrategy.kt), so a misspelt one disappears.
- An unknown `builtin` probe makes its rule fail in droidtop (GameEngineDetector.builtinProbe) and in Enginehost
  (Enginehost-project/enginehost 6fe9bde, app/src/main/kotlin/dev/enginehost/FolderAnalyzer.kt `builtin`).
- `KnownPlayers.forSystem` and `BiosDatabase.forSystem` look rows up by the exact system id, so a player or a BIOS
  set whose id no platform (or engine, for players) has is never offered. Such ids already exist, from the three
  upstream vocabularies build.validate describes; they are listed in unresolved-references.json so the list can
  only shrink: a new one fails, and so does a listed one that resolves or is gone.
- droidtop takes a package's `setup`, `saves` and `install` from the first row of that package that carries one
  (KnownPlayers.setupFor/savesFor, docs/FORMAT.md), so two different objects for one package mean the later one is
  never read. `compatibility`'s `minAndroidApi` and `requires64Bit` describe the app's current release, so they
  must agree across the package's rows too.
- Hardware rows are read by library-core/.../controller/HardwareDatabase.kt; the vocabulary is the one
  hardware/_meta.json documents.
"""

import json
import pathlib
import re

UNRESOLVED_PATH = pathlib.Path(__file__).resolve().parent / "unresolved-references.json"

DETECT_FIELDS = {
    "dirExists": {"path": str},
    "fileExists": {"path": str},
    "anyFileNameContains": {"value": str},
    "anyFileExtension": {"value": str},
    "anyFileExtensionDeep": {"value": str, "maxDepth": int},
    "anyFileNameIn": {"values": list},
    "dirNamePrefixCount": {"prefix": str, "min": int},
    "fileHeadRegex": {"path": str, "regex": str},
    "builtin": {"name": str},
}
BUILTINS = {"godot", "html", "unity", "swf"}
STRATEGIES = {"ENGINEHOST", "KIRIKIROID2", "WINE_PREFIX", "LINUX_CONTAINER"}
ENGINEHOST_FIELDS = {"family", "context", "extras", "versionSelectorFallback"}

DISPLAY_ROLES = {"internal", "addon"}
DISPLAY_POSITIONS = {"top", "bottom"}
GLYPH_FAMILIES = {"xbox", "playstation", "nintendo"}
FACE_BUTTONS = {"bottom", "right", "top", "left"}
BUTTON_KEYCODES = {"BUTTON_A", "BUTTON_B", "BUTTON_X", "BUTTON_Y"}
USB_ID = re.compile(r"^0x[0-9a-fA-F]{4}$")
CONTROLLER_ID = re.compile(r"^[0-9a-f]{4}-[0-9a-f]{4}$")
MD5 = re.compile(r"^[0-9a-f]{32}$")

# What unresolved-references.json may list, and what each list holds.
UNRESOLVED_KINDS = ("players.systemId", "players.compatibility", "bios.systemId")


def is_int(value):
    return type(value) is int


def relative_inside(path):
    """A path relative to a game folder or games root that does not leave it."""
    parts = path.replace("\\", "/").split("/")
    return bool(path) and not path.startswith(("/", "\\")) and ".." not in parts


def detect_problems(engine):
    """An engine row's `detect` rules, as droidtop's and Enginehost's parsers read them."""
    detect = engine.get("detect", [])
    if not isinstance(detect, list):
        return ["detect must be a list of rules"]
    problems = []
    for number, rule in enumerate(detect, 1):
        label = "detect rule " + str(number)
        if not isinstance(rule, dict) or set(rule) != {"all"} or not isinstance(rule["all"], list):
            problems.append(label + " must be {\"all\": [conditions]}")
            continue
        if not rule["all"]:
            problems.append(label + " has no conditions, so no app evaluates it")
        for condition in rule["all"]:
            kind = condition.get("type") if isinstance(condition, dict) else None
            if kind not in DETECT_FIELDS:
                problems.append(label + " has the unknown condition type " + repr(kind) + ", which drops the whole rule")
                continue
            fields = DETECT_FIELDS[kind]
            where = label + " " + kind
            problems.extend(where + " has the unknown field " + k for k in condition if k != "type" and k not in fields)
            for key, expected in fields.items():
                value = condition.get(key)
                ok = is_int(value) if expected is int else isinstance(value, expected)
                if not ok:
                    problems.append(where + " needs " + key + " (" + expected.__name__ + ")")
                elif expected is str and not value.strip():
                    problems.append(where + " " + key + " is empty")
                elif expected is int and value < 1:
                    problems.append(where + " " + key + " must be 1 or more")
            if isinstance(condition.get("path"), str) and condition["path"].strip() and not relative_inside(condition["path"]):
                problems.append(where + " path " + condition["path"] + " must stay inside the game folder")
            if kind == "anyFileNameIn" and isinstance(condition.get("values"), list):
                if not condition["values"] or not all(isinstance(v, str) and v.strip() for v in condition["values"]):
                    problems.append(where + " values must be a non-empty list of names")
            if kind == "fileHeadRegex" and isinstance(condition.get("regex"), str):
                try:
                    re.compile(condition["regex"])
                except re.error as error:
                    problems.append(where + " regex does not compile: " + str(error))
            if kind == "builtin" and isinstance(condition.get("name"), str) and condition["name"] not in BUILTINS:
                problems.append(where + " " + condition["name"] + " is not a probe either app has " + str(sorted(BUILTINS)))
    return problems


def engine_problems(engine):
    """Strategies, the Enginehost target, and the rules that tie them together."""
    problems = detect_problems(engine)
    strategies = engine.get("strategies", [])
    if isinstance(strategies, list):
        unknown = [s for s in strategies if s not in STRATEGIES]
        if unknown:
            problems.append("strategies " + str(unknown) + " are not launch strategies droidtop has " + str(sorted(STRATEGIES)))
        if len(set(map(str, strategies))) != len(strategies):
            problems.append("strategies names one twice")
    host = engine.get("enginehost")
    if host is not None:
        if not isinstance(host, dict):
            problems.append("enginehost must be an object or null")
            host = None
        else:
            problems.extend("enginehost has the unknown field " + k for k in host if k not in ENGINEHOST_FIELDS)
            if not isinstance(host.get("family"), str) or not host["family"].strip():
                problems.append("enginehost needs a family")
            if host.get("context") is not None and not isinstance(host["context"], str):
                problems.append("enginehost context must be text or null")
            extras = host.get("extras", {})
            if not isinstance(extras, dict) or not all(isinstance(v, str) for v in extras.values()):
                problems.append("enginehost extras must map names to text")
            if "versionSelectorFallback" in host and not isinstance(host["versionSelectorFallback"], str):
                problems.append("enginehost versionSelectorFallback must be text")
    if isinstance(strategies, list) and "ENGINEHOST" in strategies and host is None:
        problems.append("strategies offers ENGINEHOST but enginehost names no family to open")
    runners = engine.get("runners")
    if isinstance(runners, dict) and runners.get("enginehost") is not None and host is None:
        problems.append("runners.enginehost names a core but enginehost names no family it runs")
    return problems


def platform_problems(platform):
    extensions = platform.get("extensions", [])
    if not isinstance(extensions, list) or not all(isinstance(e, str) for e in extensions):
        return ["extensions must be a list of text"]
    problems = []
    for extension in extensions:
        if not extension.strip():
            problems.append("an empty extension matches every file that has none, so it is never a file type")
            continue
        if extension != extension.lower() or extension.startswith("."):
            problems.append("extension " + repr(extension) + " must be lower case with no leading dot (apps lower-case the file's)")
    if len(set(extensions)) != len(extensions):
        problems.append("extensions lists one twice")
    return problems


RUNNER_OSES = ("linux", "windows", "macos", "android")
FIND_RULE_TYPES = {"systempath", "staticpath", "winregistrypath", "winregistryvalue", "androidpackage"}
RUNNER_SOURCES = {"es-de", "batocera"}
RUNNER_OS_FIELDS = {"command": str, "core": str, "default": bool, "batocera": str}


def emulator_problems(emulator):
    """An emulators/ row: a name and ES-DE's find rules per OS (generator/from_runners.py)."""
    problems = []
    if not isinstance(emulator.get("name"), str) or not emulator["name"].strip():
        problems.append("name is required")
    find = emulator.get("find")
    if not isinstance(find, dict):
        return problems + ["find must map an OS to its rules"]
    for os_name, rules in find.items():
        if os_name not in RUNNER_OSES:
            problems.append("find names the unknown OS " + repr(os_name))
            continue
        if not isinstance(rules, dict) or not rules:
            problems.append("find." + os_name + " must hold at least one rule")
            continue
        for kind, entries in rules.items():
            if kind not in FIND_RULE_TYPES:
                problems.append("find." + os_name + " has the unknown rule type " + repr(kind))
            elif not isinstance(entries, list) or not entries or not all(isinstance(e, str) and e for e in entries):
                problems.append("find." + os_name + "." + kind + " must be a non-empty list of entries")
    return problems


def system_runner_problems(system, emulator_ids):
    """A systems/ row: every runner names a known emulator, OSes the map knows, and how it starts there."""
    runners = system.get("runners")
    if not isinstance(runners, list) or not runners:
        return ["runners must be a non-empty list"]
    problems = []
    for number, runner in enumerate(runners, 1):
        where = "runner " + str(number)
        if not isinstance(runner, dict):
            problems.append(where + " must be an object")
            continue
        unknown = set(runner) - {"emulator", "label", "os", "sources"}
        problems.extend(where + " has the unknown field " + k for k in sorted(unknown))
        if runner.get("emulator") not in emulator_ids:
            problems.append(where + " names the emulator " + repr(runner.get("emulator")) + ", which emulators/ lacks")
        if not isinstance(runner.get("label"), str) or not runner["label"].strip():
            problems.append(where + " needs a label")
        sources = runner.get("sources")
        if not isinstance(sources, list) or not sources or not set(sources) <= RUNNER_SOURCES:
            problems.append(where + " sources must name some of " + str(sorted(RUNNER_SOURCES)))
        oses = runner.get("os")
        if not isinstance(oses, dict) or not oses:
            problems.append(where + " must run on at least one OS")
            continue
        for os_name, entry in oses.items():
            if os_name not in RUNNER_OSES:
                problems.append(where + " names the unknown OS " + repr(os_name))
                continue
            if not isinstance(entry, dict):
                problems.append(where + " " + os_name + " must be an object")
                continue
            for key, value in entry.items():
                expected = RUNNER_OS_FIELDS.get(key)
                if expected is None:
                    problems.append(where + " " + os_name + " has the unknown field " + key)
                elif not isinstance(value, expected) or (expected is str and not value.strip()):
                    problems.append(where + " " + os_name + " " + key + " must be " + expected.__name__)
            if not ({"command", "core", "batocera"} & set(entry)):
                problems.append(where + " " + os_name + " says neither a command, a core nor a Batocera provider")
            if "batocera" in entry and "batocera" not in (sources or []):
                problems.append(where + " " + os_name + " names a Batocera provider but sources lacks batocera")
            if "command" in entry and "es-de" not in (sources or []):
                problems.append(where + " " + os_name + " has a command but sources lacks es-de")
    return problems


def bios_problems(system):
    files = system.get("files")
    if not isinstance(files, list):
        return ["files must be a list"]
    problems = []
    seen = set()
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
            problems.append("a files entry needs a file")
            continue
        name = entry["file"]
        if not relative_inside(name):
            problems.append("file " + name + " must be relative to the games root and stay inside it")
        if name in seen:
            problems.append("file " + name + " is listed twice")
        seen.add(name)
        md5 = entry.get("md5")
        sums = md5 if isinstance(md5, list) else [md5] if md5 is not None else []
        if not all(isinstance(s, str) and MD5.match(s) for s in sums):
            problems.append("file " + name + " md5 must be 32 lower-case hex digits, or a list of them")
    return problems


def hardware_problems(device):
    problems = []
    match = device.get("match")
    if not isinstance(match, dict) or not isinstance(match.get("model"), str) or not match["model"].strip():
        problems.append("match.model is required: without it droidtop never matches the device")
    elif "manufacturer" in match and not isinstance(match["manufacturer"], str):
        problems.append("match.manufacturer must be text")
    for display in device.get("displays", []) if isinstance(device.get("displays", []), list) else [None]:
        if not isinstance(display, dict):
            problems.append("displays must be a list of panels")
            continue
        if display.get("role") not in DISPLAY_ROLES:
            problems.append("display role must be one of " + str(sorted(DISPLAY_ROLES)))
        if "position" in display and display["position"] not in DISPLAY_POSITIONS:
            problems.append("display position must be one of " + str(sorted(DISPLAY_POSITIONS)))
        for key in ("width", "height"):
            if key in display and not (is_int(display[key]) and display[key] > 0):
                problems.append("display " + key + " must be a positive number of pixels")
        if display.get("role") == "internal" and not ("width" in display and "height" in display):
            problems.append("an internal display needs its width and height: droidtop matches built-in panels by size")
    pad = device.get("gamepad")
    if pad is not None:
        if not isinstance(pad, dict):
            problems.append("gamepad must be an object")
        else:
            for key in ("vendorId", "productId"):
                if key in pad and not (isinstance(pad[key], str) and USB_ID.match(pad[key])):
                    problems.append("gamepad " + key + " must be 0x and four hex digits")
            if "glyphFamily" in pad and pad["glyphFamily"] not in GLYPH_FAMILIES:
                problems.append("gamepad glyphFamily must be one of " + str(sorted(GLYPH_FAMILIES)))
    toggle = device.get("layoutToggle")
    if toggle is not None:
        if not isinstance(toggle, dict) or not isinstance(toggle.get("property"), str) or not isinstance(toggle.get("values"), dict) or not toggle["values"]:
            problems.append("layoutToggle needs a property and its values")
        else:
            for value, layout in toggle["values"].items():
                where = "layoutToggle value " + repr(value)
                if not isinstance(layout, dict):
                    problems.append(where + " must be an object")
                    continue
                if layout.get("confirmOn") not in ("bottom", "right"):
                    problems.append(where + " confirmOn must be bottom or right")
                keycodes = layout.get("keycodes")
                if keycodes is None:
                    if not isinstance(layout.get("keysSwapped"), bool):
                        problems.append(where + " needs keycodes or keysSwapped")
                elif not isinstance(keycodes, dict) or set(keycodes) != FACE_BUTTONS or sorted(keycodes.values()) != sorted(BUTTON_KEYCODES):
                    problems.append(where + " keycodes must give each of bottom, right, top, left one of BUTTON_A/B/X/Y")
                elif "keysSwapped" in layout and layout["keysSwapped"] != (keycodes["right"] == "BUTTON_A"):
                    problems.append(where + " keysSwapped contradicts keycodes (true exactly when right reports BUTTON_A)")
    return problems


def controller_problems(controller_id):
    if not CONTROLLER_ID.match(controller_id):
        return ["a controller file is named <vendorId>-<productId>, four lower-case hex digits each (controllers/README.md)"]
    return []


def package_problems(players):
    """Rows of one package must agree on what droidtop reads from the package's first row."""
    problems = []
    first = {}
    for _, path, _, player in players:
        pkg = player.get("pkg")
        compatibility = player.get("compatibility")
        requirements = None
        if isinstance(compatibility, dict):
            requirements = {k: compatibility.get(k) for k in ("minAndroidApi", "requires64Bit")}
        for field, value in (("setup", player.get("setup")), ("saves", player.get("saves")), ("install", player.get("install")), ("compatibility requirements", requirements)):
            if value is None:
                continue
            key = (pkg, field)
            if key not in first:
                first[key] = (path, value)
            elif first[key][1] != value:
                problems.append(
                    path + ": " + field + " differs from " + first[key][0] + ", the first row of " + str(pkg)
                    + " that carries one; droidtop reads only that row, so put the same object on every row of the package"
                )
    return problems


def load_unresolved(path=UNRESOLVED_PATH):
    document = json.loads(path.read_text(encoding="utf-8"))
    unknown = [k for k in document if k not in UNRESOLVED_KINDS and k != "comment"]
    if unknown:
        raise SystemExit(path.name + " has unknown lists " + str(unknown))
    return {kind: set(document.get(kind, [])) for kind in UNRESOLVED_KINDS}


def reference_problems(collections, unresolved):
    """Ids one row names in another collection, against the reviewed list of the ones known not to resolve."""
    platforms = {item_id for item_id, _, _, _ in collections["platforms"][1]}
    engines = {item_id for item_id, _, _, _ in collections["engines"][1]}
    problems = []
    found = {kind: set() for kind in UNRESOLVED_KINDS}

    def unresolved_ref(kind, ref, path, message):
        found[kind].add(ref)
        if ref not in unresolved[kind]:
            problems.append(path + ": " + message + " (only a reviewed entry in unresolved-references.json may do that)")

    for item_id, path, _, player in collections["players"][1]:
        system = player.get("systemId")
        if not system or system in platforms or system in engines:
            continue
        unresolved_ref("players.systemId", system, path, "systemId " + system + " is no platform's or engine's id, so no app offers this row")
        if "compatibility" in player:
            unresolved_ref("players.compatibility", item_id, path, "compatibility recommends this row for " + system + ", which no platform or engine is")
    for item_id, path, _, _ in collections["bios"][1]:
        if item_id not in platforms:
            unresolved_ref("bios.systemId", item_id, path, "BIOS set " + item_id + " is no platform's id, so no app looks it up")
    for kind in UNRESOLVED_KINDS:
        for stale in sorted(unresolved[kind] - found[kind]):
            problems.append("unresolved-references.json: " + kind + " " + stale + " resolves now or is no longer used; remove it")
    return problems
