# Changelog

All notable changes to this project are documented in this file. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the
repository does not cut versioned releases yet, so everything is recorded
under Unreleased.

## [Unreleased]

### Fixed
- Emulators and BIOS sets now reach the system they belong to: droidtop offers a player or a BIOS set only for its exact system id, and 37 player rows and 48 BIOS sets used another frontend's id. Ten Batocera BIOS sets (GameCube, Lynx, Amiga, CDTV, BBC Micro, CD-i, Astrocade, Dragon, Oric, TRS-80) and 19 Daijishō player rows (3DS, WonderSwan, WonderSwan Color, Master System, TurboGrafx-CD, Jaguar, Jaguar CD, Lynx) moved to the platform id; 17 Daijishō rows that repeated an existing DS, PSP, SNES or Wii row were removed. What still has no platform is listed, with the reason, in tracker #1027.
- The Xbox 360 platform no longer lists an empty file extension, which made every extensionless file an Xbox 360 game; the generator now refuses an empty extension.
- The stable Flycast rows (Dreamcast, NAOMI, NAOMI 2, Atomiswave) are labelled "Flycast (Standalone)" and carry the documented minimum Android API 21 (Android 5.0+) from the pinned v2.7 source (`build.gradle.kts` lines 21-22); the pinned README lists Dreamcast, Naomi, Naomi 2 and Atomiswave as supported. NAOMI 2 gains a recommendation. This is a minimum for the release, not a title or device guarantee.
- The droidtop plugin index lists every release with its manifest's `contractVersion` (1 when it declares none), an
  old one included: droidtop says on the row when it cannot run it (Droidtop/tracker#932, owner 2026-11-12).

### Added

- 79 platforms for the systems Batocera runs that ES-DE has no system for: old computers (Sharp MZ line, Acorn Atom, Tomy Tutor, NEC PC-6001 and PC-8001, Commodore 128 and PET), consoles and handhelds (Sega Pico, Casio Loopy, Epoch Game Pocket Computer, Videopac+ G7400), arcade boards (Namco System 10/11/12/22/246, Konami System 573, Sega Chihiro, Hikaru, Lindbergh) and Batocera's MSU and two-player variants. Names and file extensions come from Batocera's own catalog (`generator/from_batocera_systems.py`); they carry no RetroArch core, since nothing in the source names an Android one. Every Batocera BIOS set but GSplus's now reaches a platform.
- Every plugin repository keeps its recipe on `plugin-core`: the line tool reads a droidtop plugin's lines from `plugin-line/` as it reads an Enginehost plugin's from `enginehost/`, and the upstream sync can fast-forward `upstream-sync` and offer a `ci/` branch that moves a line's upstream pin, instead of merging upstream into a working branch.
- `storagePathTemplate` on the eight AetherSX2/NetherSX2 PS2 rows (plain `bootPath` launch), so a PS2 game boots without a content URI when the emulator holds all-files access.
- The catalog: 195 platforms with their RetroArch cores, 463 standalone-emulator presets and 109 BIOS sets, generated from other frontends' own maintained databases (ES-DE, Batocera, Daijishō) rather than hand-written.
- A 71-row engine registry that drives detection and launch routing for both apps, so covering another engine ships as a database update instead of an app rebuild, and droidtop and Enginehost can never classify one folder differently.
- Detection rows for 41 more engine families, from ONScripter, AGS and RealLive to GameMaker, TyranoScript and the NW.js/Electron fallbacks.
- Detection rows for the engines a real library census found unrecognised: LOVE, XNA/FNA/MonoGame, HashLink, Torque, GoldSrc, Source and more.
- A plugins index, so the plugin catalog no longer depends on GitHub's API allowance: devices read one file and fall back to the API only when it is stale.
- A hardware collection recording what a real handheld reports (panel, pad identity, key and axis ranges), starting with the Retroid Pocket 5.
- A display position on hardware rows (`displays[].position`, top or bottom): on the Retroid Pocket 5 the add-on display sits above the built-in one, so droidtop can name the screens "Top screen" and "Bottom screen".

### Changed

- The data is now one file per row with an index naming each file and its checksum, so an app downloads only what it does not already have instead of four monolithic documents.
- The HTML engine row matches any folder with a page at its root and is checked last, so web exports of other engines are classified first.
- NScripter games launch through Enginehost rather than only through Wine.
- The Steam and Epic platforms are marked as store-owned.
- Continuous integration actions are pinned to specific commits and token permissions are stated explicitly.
- Repository links point at the droidtop organization.

### Fixed

- The Retroid Pocket 5's layout toggle had its two values the wrong way round: `persist.sys.gamepad.type` 1 is the system toggle's "xbox" position (confirmed by the owner on the console), 0 the other one.
- The Retroid Pocket 5's layout toggle value 0 is the "Retro" position, a Nintendo layout (confirmed by the owner on the console), so it is now marked verified; the third setting, "Disabled", has no observed value and is only named in the row's note.
- The Retroid Pocket 5's face buttons are printed Nintendo-style (A right, B bottom, X top, Y left) whatever its layout toggle says, so its glyph family is `nintendo`, not `xbox`; each toggle value now also lists the key code every button reports (`keycodes`). droidtop showed Xbox letters with "B confirms" on the "Retro" setting, where the button printed A confirms.
- RetroArch rows no longer pass QUITFOCUS, so a game keeps running when another screen or app takes focus.
- Platform RetroArch cores come from ES-DE's Android systems file, so droidtop's own RetroArch launch names a core RetroArch for Android actually has (Nintendo 64 is mupen64plus_next_gles3, arcade systems mamearcade); 31 platforms changed.
- The Switch legacy emulator install is covered, and a player entry whose label and package pointed at different apps was removed.
- LOVE games can launch through Enginehost; the row still said no runtime was published and blocked the launch before it started.
- Player presets with quoted launch arguments are no longer skipped by the generator, and more ES-DE placeholders are understood, growing the catalog from 361 to 448 presets.
- File-content substitution and array launch arguments are understood, adding 16 more presets and the first two PS Vita players.
- Twenty player presets that had been issued the same id now have unique ids.
- The PC platform is named PC, not IBM PC.
