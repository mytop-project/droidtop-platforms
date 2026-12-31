# Format of a composed database

The shape of the composed documents the apps parse. For what this repository is, see the [README](../README.md).

```json
{
  "version": 2,
  "players": [
    {
      "id": "unique-id",
      "systemId": "es-de system id (e.g. psx, n64)",
      "label": "Display name",
      "pkg": "android.package.name",
      "argumentsTemplate": "am-start arguments with {file.uri}/{file.path} placeholders",
      "storagePathTemplate": "optional: the same launch with {file.path}, used only when the emulator holds all-files access",
      "killPackageProcesses": false,
      "setup": "optional: what the emulator needs beyond the launch, below"
    }
  ]
}
```

Optional `compatibility` records are editorial candidates for the exact player and system row:
```json
{"v": 1, "scope": "platform", "recommended": true, "reason": "Dedicated PSP emulator", "source": "https://www.ppsspp.org/docs/getting-started/introduction/"}
```
Optional `minAndroidApi` and `requires64Bit` describe documented requirements for the current Android release. Leave them out when unknown; package presence alone is not a hardware qualification. They do not guarantee a particular title works, that the app is installed or supported by the device, or that an installation is permitted. A missing record is unreviewed, not incompatible. The frontend must check local installation and actual runner capabilities separately, and leave the user's existing default unchanged. Only cite the upstream project; no game or firmware download links.


`setup` is what droidtop's emulator setup helper reads for this emulator (droidtop
docs/SPEC.md "Emulator setup helper"). droidtop takes the first row of a package
that carries one, so put the same object on every row of that package. `{pkg}` in
a path is the row's `pkg`. Every value must be cited from the emulator's source
or seen on a device; a guessed folder or key would make droidtop write files the
emulator never reads.

```json
"setup": {
  "biosFolder": "absolute folder the emulator reads firmware from, or omit and use biosFolderKey",
  "biosFolderKey": "a key of the config file below whose value is that folder",
  "biosManual": "where the emulator's own menus show that folder, e.g. Settings > Directory > System/BIOS",
  "biosFlat": "optional, true when the emulator reads BIOS files from the top of its folder under any name (the PCSX2 family); droidtop then copies a file under its base name, not the bios-database subfolder",
  "source": "where the folder was read from: the emulator's code (file and line), its documentation, or the device it was seen on. Required with biosFolder or biosFolderKey",
  "config": {
    "file": "absolute path of the emulator's config file",
    "format": "ini | keyvalue",
    "writesOnExit": false,
    "settings": [
      {
        "id": "unique within the row",
        "label": "what the person reads",
        "about": "one sentence",
        "section": "INI section, omitted for keyvalue",
        "key": "the key in the file",
        "options": [ { "value": "as written in the file", "label": "as shown" } ],
        "manual": "where the same option is in the emulator's own menus"
      }
    ]
  }
}
```

A row with only `biosManual` and `source` is the honest fallback for an emulator whose BIOS is picked in its own
screens or kept where no other app can write: droidtop then says where the emulator takes it, with the emulator
one press away, and copies nothing.

droidtop keeps its own BIOS files in a games folder's `bios` folder and copies them into the emulator's folder
named here, before a launch and from the BIOS row (droidtop docs/SPEC.md 7e4 "One source of BIOS files").

Ids are unique within a collection — the file name IS the id. (The split into
one-file-per-row surfaced 20 player ids that had been issued twice by the
generators; the first row of each pair kept its id and the rest gained a `-2`,
`-3` suffix.)

## Save rules: the optional `saves` object

`saves` says where a game's saves are, so droidtop can find them and show them. It is on an engine row
(`engines/<id>.json`) or, like `setup`, on a player row, and droidtop takes the first row of a package that
carries one. It is versioned: `"v": 1`, and an app skips a `saves` whose `v` it does not know. An unknown field
inside a known `v` is refused by the generator. It never changes where a game saves. It only says where. Every
rule needs a `source`: the engine's or emulator's own code, or a shipped game, that it was read from
(`generator/build.py` fails a `saves` without one, and one that uses a token or placeholder droidtop does not
have).

Templates use Ludusavi's vocabulary, as the agent core does: a root token, then a path that may hold `*` and `?`.
The tokens are `<base>` (the game folder), `<home>`, `<winAppData>`, `<winLocalAppData>`,
`<winLocalAppDataLow>`, `<winDocuments>`, `<winPublic>`, `<winProgramData>`, `<winDir>`, `<xdgData>` and
`<xdgConfig>`.

An engine row:

```json
"saves": {
  "v": 1,
  "beside": ["game/saves"],
  "data": {"windows": "<winAppData>/RenPy", "linux": "<home>/.renpy", "mac": "<home>/Library/RenPy"},
  "user": ["{save_directory}"],
  "hostUser": ["{save_directory|game_folder}"],
  "facts": {"save_directory": "renpy.save_directory"},
  "source": "renpy.py path_to_saves; renpy/savelocation.py init"
}
```

- `beside`: paths in the game folder, for an engine that saves beside the game. A trailing `/` means the whole
  folder.
- `data`: the engine's per-user system location on each OS. Under Enginehost this is the engine family's save root
  (`<volume>/Enginehost/saves` unless the person moved it), the folder `ENGINEHOST_SAVE_PATH` and its kin point at.
  Omit it for an engine with no such location.
- `user`: the game's own paths below `data` (a template may use `{fact}`; an entry whose fact is unknown is
  skipped, never guessed). `hostUser` replaces `user` under Enginehost, where it differs (a game folder name in
  place of a name the engine would have read; a folder Enginehost names for the game).
- `facts`: named readers droidtop has, which read one value from the game's own files:
  `renpy.save_directory` (`config.save_directory` in `options.rpy`), `godot.name` and `godot.custom_dir`
  (`project.godot`), `love.identity` (`t.identity` in `conf.lua`, in the folder or in a `.love` file). Built in:
  `{game_folder}` is the game folder's name made safe as one folder name, the name Enginehost gives a game it names a
  folder for. `{a|b}` is the first of the two that is known.

A player row:

```json
"saves": {
  "v": 1,
  "folders": ["/storage/emulated/0/RetroArch/saves", "/storage/emulated/0/Android/data/{pkg}/files/saves"],
  "folderKey": "savefile_directory",
  "config": {"file": "/storage/emulated/0/Android/data/{pkg}/files/retroarch.cfg", "format": "keyvalue"},
  "patterns": ["<emuSaves>/{rom_stem}.srm", "{rom_dir}/{rom_stem}.srm"],
  "states": ["<emuStates>/{rom_stem}.state*"],
  "statesFolders": ["/storage/emulated/0/RetroArch/states"],
  "statesFolderKey": "savestate_directory",
  "source": "RetroArch platform_unix.c, configuration.c, runloop.c"
}
```

- `<emuSaves>` is every folder in `folders`, and the value of `folderKey` in `config` when the file sets one
  (`default` or empty means the cited default). `<emuStates>` is the same for `statesFolders`. `{pkg}` is the row's
  package. A pattern may also start with `{rom_dir}/`, the folder the game file is in.
- `patterns`: the game's saves. Placeholders: `{rom_stem}` (file name without extension), `{rom_name}` (with it),
  `{rom_dir}`.
- `states`: save states. They are tied to one emulator version, so droidtop looks for them but does not count them
  as the game's saves unless the person turns that on.
- `cards`: memory cards shared by every game on the emulator. They are a set of their own, never part of a
  game's `patterns`.
- `systems`: `{"<systemId>": {"patterns": [...], "states": [...], "cards": [...]}}`, replacing the emulator-wide
  lists for that system, for an emulator that saves by a different rule per system.

## Install sources: the optional `install` object, and `runners` on engine rows

droidtop offers to install, or points at where to get, an app a game needs. This is where it reads that from. Nothing
here changes how a game launches.

A player row's `install`, stored once per package like `setup` (put the same object on every row of that package):

```json
"install": {
  "v": 1,
  "sources": [
    {"kind": "play", "id": "me.magnum.melonds", "official": true},
    {"kind": "fdroid", "id": "ru.playsoftware.j2meloader", "official": true},
    {"kind": "github", "repo": "rafaelvcaetano/melonDS-android", "channel": "nightly", "official": true},
    {"kind": "github", "repo": "mytop-project/enginehost", "asset": "^enginehost-latest\\.apk$", "abis": ["arm64-v8a"]},
    {"kind": "page", "url": "https://easyrpg.org/downloads/player/", "official": true}
  ],
  "needs": ["optional names of what else it needs"],
  "source": "where every line above was read from"
}
```

- `kind` is `play`, `fdroid`, `izzyondroid` (a package id, which must be the row's own `pkg`: a different build of an
  app is a different row), `github` or `gitlab` (`repo`; GitHub is `owner/name`, a GitLab group path may be deeper),
  or `page` (an https URL, the project's own download page).
- `asset` (github/gitlab) is a regular expression over a release's file names, there only where file names were read
  from a release or the project's instructions. Without one droidtop opens the releases page and the person picks.
  `abis` (some of `arm64-v8a`, `armeabi-v7a`, `x86_64`, `x86`) is allowed only with an `asset`, and only where the
  project says which ABIs the file serves.
- `official` is true only where the project's own page says that is where it is distributed. `channel` is `stable`
  (the default) or `nightly`.
- `source` is required and names the README, store text or release the sources were read from. **A source nobody
  could confirm stays out, and so does an `install` with no confirmed source.** The generator refuses an object with
  no sources, no citation, an unknown kind or field, or a pattern that is not a regular expression.

An engine row's `runners` says which apps run its games and what they need:

```json
"runners": {
  "v": 1,
  "enginehost": {
    "core": {"repo": "Droidtop/enginehost-renpy-plugin"},
    "install": { "...": "Enginehost's own install object, as above" }
  },
  "source": "Enginehost-project/enginehost docs/contract.md 'Current core repositories'"
}
```

`core.repo` must be a repository `plugins/origins.json` registers, so a core that does not exist cannot be named. The
row says which core Enginehost needs for the engine; Enginehost itself decides the version and installs it. A signed
core origin name is not the application download locator: preserve the signed registered origin when the
repository redirects, while Enginehost's own APK install source names the current canonical Enginehost-project/enginehost. Other apps
that run an engine's games (EasyRPG Player, Ruffle, J2ME-Loader, Winlator, ...) stay player rows whose `systemId` is the
engine, with their own `install`. JoiPlay is deliberately absent: it offers no launch surface droidtop can drive.

### Emulators that get no `setup.config`, and why (read 2026-10-29, mytop-project/tracker#754)

A config row needs one absolute file droidtop can name. These emulators' config file is in a folder the person
chooses, so no path would be cited rather than guessed, and they carry no `setup.config` until droidtop can be told
the folder:

- **PPSSPP** (hrydgard/ppsspp cf17b0a): `ppsspp.ini` is `<memstick>/PSP/SYSTEM/` (`Core/Util/PathUtil.cpp#L115-L116`,
  `Core/Config.cpp#L1677`), and on Android the memstick folder is the one the person picked (`memstick_dir.txt`,
  `UI/NativeApp.cpp#L644-L703`; with scoped storage there is no default, `#L654-L660`).
- **Flycast** (flyinghead/flycast 1b63c8a): `emu.cfg` is in the config folder chosen on first start
  (`core/cfg/cfg.cpp#L36`, which refuses to open until the Android onboarding has set one).
- **Azahar / Lime3DS** (azahar-emu/azahar 01623d2): the user folder holding `config/config.ini` is the one the person
  picked (`DirectoryInitialization.kt#L91-L94`).
- **Vita3K** (Vita3K/Vita3K 62727b5): `config.yml` (`vita3k/config/src/config.cpp#L250-L252`) is YAML, which
  `setup.config` does not support (`ini` or `keyvalue`).

Dolphin is the exception only because its default folder is fixed; a person who chose its legacy folder is not served
(see its row's `source`).

## The cross-platform map: `emulators/` and `systems/`

Which programs run each platform's games on Linux, Windows, macOS and Android, and how a launcher finds and starts
them, so droidtop, Pythia and later apps read one map (mytop-project/tracker#1027). Both collections are generated by
`generator/from_runners.py` from ES-DE (MIT) and Batocera (GPL); the commits read are in each `_meta.json`. They are
in `index.json` only, with no composed document.

`emulators/<id>.json`, one program:

```json
{
  "id": "duckstation",
  "name": "DuckStation",
  "find": {
    "linux": {"systempath": ["duckstation-qt", "org.duckstation.DuckStation"], "staticpath": ["~/Applications/DuckStation*.AppImage"]},
    "windows": {"systempath": ["duckstation-qt-x64-ReleaseLTCG.exe"], "staticpath": ["%ESPATH%\\Emulators\\duckstation\\duckstation-qt-x64-ReleaseLTCG.exe"]},
    "android": {"androidpackage": ["com.github.stenzek.duckstation/.EmulationActivity"]}
  }
}
```

- `id` is ES-DE's find-rule name in lower case (`%EMULATOR_DUCKSTATION%` is `duckstation`), or Batocera's emulator
  name where ES-DE has none. `retroarch` is RetroArch; its cores are named on the system rows.
- `find` holds ES-DE's `es_find_rules.xml` entries per OS, by ES-DE's rule types: `systempath` (a name on the
  search path), `staticpath` (a path, `~` and `*` as ES-DE reads them, `%ESPATH%` the frontend's own folder),
  `winregistrypath` / `winregistryvalue` (Windows registry keys), `androidpackage` (`package/activity`). An OS with
  no rules is left out; a Batocera-only program has none.

`systems/<platform id>.json`, one platform:

```json
{
  "systemId": "psx",
  "runners": [
    {
      "emulator": "retroarch",
      "label": "SwanStation",
      "os": {
        "linux": {"command": "%EMULATOR_RETROARCH% -L %CORE_RETROARCH%/swanstation_libretro.so %ROM%", "core": "swanstation", "batocera": "libretro/swanstation"},
        "android": {"command": "...", "core": "swanstation"}
      },
      "sources": ["es-de", "batocera"]
    }
  ]
}
```

- `runners` are in ES-DE's order, then Batocera's additions. `emulator` is an `emulators/` id; `label` is ES-DE's
  label for the command (or the emulator's name or core name where only Batocera lists it).
- `os` has an entry for each OS a source lists, and no other. `command` is ES-DE's launch command for that OS,
  verbatim, in ES-DE's own variables (`%EMULATOR_X%`, `%CORE_RETROARCH%`, `%ROM%`, `%BASENAME%`, `%GAMEDIR%`, the
  Android `%EXTRA_*%` and `%ACTION%` forms...), which ES-DE documents in its user guide's "Custom systems" section.
  `core` is the libretro core's name on that OS (Android names can differ: `mupen64plus_next_gles3`). `default` is
  true on ES-DE's first command for the system on that OS. `batocera` names the Batocera emulator or core that runs
  the system on Linux; Batocera launches through its own generators, so an entry with only `batocera` has no
  command.
- `sources` names where the runner comes from: `es-de`, `batocera` or both.

The generator refuses a runner whose emulator `emulators/` lacks, an OS outside the four, an OS entry with neither a
command, a core nor a Batocera provider, a command without `es-de` or a provider without `batocera` in `sources`, and
a `systemId` that is no platform's id. On Android, droidtop still launches from `players/`; `systems/` is the map other
apps read.

## The index

`index/v2.json` is what an app fetches first (mytop-project/tracker#1032). It is a few KB and names every
collection:

```json
{
  "schemaVersion": 2,
  "generatedAt": "2026-12-31T16:17:00Z",
  "collections": {
    "platforms": {
      "key": "platforms", "form": "array", "version": 1, "count": 274,
      "digest": "<sha256 of index/v2/platforms.json>",
      "manifest": "index/v2/platforms.json",
      "bundle": {"path": "bundles/platforms.json", "sha256": "<sha256>", "bytes": 59371}
    }
  }
}
```

- `index/v2/<collection>.json`, the manifest: `{collection, version, meta, files: [[id, sha256], ...]}` in the
  collection's order. A row's file is `<collection>/<id>.json`, and its SHA-256 is of that file's bytes.
- `bundles/<collection>.json`: `{collection, version, meta, items: [...]}`, every row in order, for a first download
  in one request. Every tree file is exactly `json.dumps(row, indent=1, ensure_ascii=False) + "\n"` (build.py refuses
  anything else), so a client that takes a row from a bundle can hash that text and compare it with the manifest.
- `form`, `idField`, `key`, `version` and `meta` mean what they mean in schema 1; `meta` is in the manifest and the
  bundle, not the root.

How an app updates, for the collections it reads and no others:

1. Fetch `index/v2.json`.
2. A collection whose `digest` is the one it stored needs nothing more.
3. With no stored copy, fetch the bundle and check its `sha256`.
4. Otherwise fetch the manifest (its SHA-256 must be `digest`), fetch the new or changed rows (each checked against
   the manifest), and drop removed ids. When more than half changed, fetch the bundle instead.
5. Validate the rebuilt collection with the app's own parser, then replace the stored copy whole. Any mismatch or
   failure keeps the stored copy.

A collection the app does not know is ignored; a `version` it does not parse is skipped and its stored copy kept.
`tools/platform_index.py` implements this and is tested against this repository's generated files.

`index.json` (schema 1) stays for app builds that already read it: it lists the files of engines, platforms,
players, bios, hardware and controllers only, and no later collection is added to it.
