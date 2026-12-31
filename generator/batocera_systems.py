"""Reads Batocera's system catalog the way Batocera's own builder does, for from_batocera_systems.py.

Batocera (batocera.linux, GPL) keeps its systems in two places: `es_systems.yml` names each system (name,
manufacturer, hardware, theme), and every emulator package's `*.emulator.yml` / `*.core.yml` says which systems
that emulator or core runs and which file extensions it takes. A system's extensions are the union of every
provider's resolved list, and a system with no provider is left out unless it is `force: true`. The rules below
are the ones python-src/batocera-es-system/FORMATS.md documents ("file_extensions resolution", "Overlays") and
batocera_es_system/registry.py `_resolve_file_extensions` implements:

- emulator -> core -> system; a bare list replaces the parent, an omitted key inherits it, and a map takes
  `values` (or the parent), removes `remove`, then adds `add`, deduplicated in order;
- `<prefix>.<name>.emulator.yml` and `<prefix>.<core>.<emulator>.core.yml` are overlays: their systems merge into
  the base by name and their file_extensions replace (a map with only add/remove applies to the previous list);
- `_shared`, `_global` and `_emulators` carry features only.

Nothing here runs Batocera's code; it reads the YAML files.
"""

import pathlib

FEATURE_ONLY = {"_shared", "_global", "_emulators"}


def resolve(value, parent):
    """One level of FORMATS.md's file_extensions resolution."""
    parent = list(parent or [])
    if value is None:
        return parent
    if isinstance(value, list):
        return [str(v) for v in value]
    base = resolve(value.get("values"), parent) if "values" in value else parent
    remove = {str(v) for v in value.get("remove", []) or []}
    out = [v for v in base if v not in remove]
    for extra in value.get("add", []) or []:
        if str(extra) not in out:
            out.append(str(extra))
    return out


def _system_entries(systems):
    """{name: entry dict} from a `systems` list of bare names or maps."""
    entries = {}
    for item in systems or []:
        if isinstance(item, str):
            entries.setdefault(item, {"name": item})
        elif isinstance(item, dict) and item.get("name"):
            entries.setdefault(str(item["name"]), {}).update(item)
    return entries


def _merge(base, overlay):
    """An overlay onto a base definition: systems merge by name, file_extensions replace, the rest is kept."""
    merged = dict(base)
    if "file_extensions" in overlay:
        value = overlay["file_extensions"]
        if isinstance(value, dict) and "values" not in value:
            merged["file_extensions"] = resolve(value, resolve(base.get("file_extensions"), []))
        else:
            merged["file_extensions"] = value
    if "systems" in overlay:
        systems = _system_entries(base.get("systems"))
        for name, entry in _system_entries(overlay["systems"]).items():
            if name in systems and "file_extensions" in entry and "file_extensions" in systems[name]:
                old = systems[name]["file_extensions"]
                new = entry["file_extensions"]
                if isinstance(new, dict) and "values" not in new:
                    entry = dict(entry, file_extensions=resolve(new, resolve(old, [])))
            systems.setdefault(name, {}).update(entry)
        merged["systems"] = list(systems.values())
    return merged


def _load(path):
    import yaml  # PyYAML, needed only to read a Batocera checkout

    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def providers(root):
    """{system id: [(provider label, resolved extensions)]} over every emulator and core file under [root]."""
    root = pathlib.Path(root)
    emulators, emulator_overlays, cores, core_overlays = {}, [], {}, []
    for path in sorted(root.rglob("*.emulator.yml")):
        parts = path.name[: -len(".emulator.yml")].split(".")
        if parts[-1] in FEATURE_ONLY:
            continue
        if len(parts) == 1:
            emulators[parts[0]] = (path, _load(path))
        else:
            emulator_overlays.append((parts[-1], path))
    for path in sorted(root.rglob("*.core.yml")):
        parts = path.name[: -len(".core.yml")].split(".")
        if len(parts) == 2:
            cores[(parts[0], parts[1])] = (path, _load(path))
        elif len(parts) > 2:
            core_overlays.append(((parts[-2], parts[-1]), path))
    for name, path in emulator_overlays:
        if name in emulators:
            emulators[name] = (emulators[name][0], _merge(emulators[name][1], _load(path)))
    for key, path in core_overlays:
        if key in cores:
            cores[key] = (cores[key][0], _merge(cores[key][1], _load(path)))

    found = {}

    def add(system, label, extensions, entry):
        if entry.get("disabled"):
            return
        found.setdefault(system, []).append((label, extensions))

    for name, (_, data) in emulators.items():
        emulator_ext = resolve(data.get("file_extensions"), [])
        for system, entry in _system_entries(data.get("systems")).items():
            add(system, name, resolve(entry.get("file_extensions"), emulator_ext), entry)
    for (core, emulator), (_, data) in cores.items():
        emulator_ext = resolve(emulators.get(emulator, (None, {}))[1].get("file_extensions"), [])
        core_ext = resolve(data.get("file_extensions"), emulator_ext)
        for system, entry in _system_entries(data.get("systems")).items():
            add(system, emulator + "/" + core, resolve(entry.get("file_extensions"), core_ext), entry)
    return found


def systems(root):
    """Batocera's emitted systems: {id: {name, hardware, theme, extensions, providers}} as es_systems.cfg has them."""
    root = pathlib.Path(root)
    catalog = _load(root / "package/batocera/emulationstation/batocera-es-system/es_systems.yml")
    found = providers(root / "package")
    out = {}
    for system_id, meta in catalog.items():
        if not isinstance(meta, dict):
            continue
        provided = found.get(system_id, [])
        if not provided and not meta.get("force"):
            continue
        extensions = []
        for _, values in provided:
            for value in values:
                value = str(value).lower().lstrip(".")
                if value and value not in extensions:
                    extensions.append(value)
        if not provided:
            extensions = [str(v).lower().lstrip(".") for v in meta.get("file_extensions", []) or []]
        out[system_id] = {
            "name": meta.get("name", system_id),
            "manufacturer": meta.get("manufacturer"),
            "hardware": meta.get("hardware"),
            "theme": meta.get("theme", system_id),
            "extensions": sorted(set(extensions)),
            "providers": sorted({label for label, _ in provided}),
        }
    return out
