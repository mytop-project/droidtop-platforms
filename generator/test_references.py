"""Schema and cross-reference checks (generator/references.py), run through build.py's real path: a small synthetic
tree is read with read_collection and validated, and each test breaks one thing in it.

Run: python3 -m unittest discover -s generator -p 'test_*.py'
"""
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import references  # noqa: E402

INSTALL = {"v": 1, "sources": [{"kind": "play", "id": "org.example.emu", "official": True}], "source": "https://example.org/"}
COMPATIBILITY = {"v": 1, "scope": "platform", "recommended": True, "reason": "Dedicated emulator", "source": "https://example.org/docs", "minAndroidApi": 24}

FIXTURE = {
    "platforms": [
        {"id": "snes", "name": "Nintendo SNES", "aliases": ["Super Nintendo Entertainment System"], "extensions": ["sfc", "smc"], "retroArchCore": "snes9x", "theme": "snes"},
        {"id": "gb", "name": "Nintendo Game Boy", "extensions": ["gb"], "retroArchCore": "gambatte", "theme": "gb"},
    ],
    "players": [
        {"id": "snes-emu", "systemId": "snes", "label": "Emu", "pkg": "org.example.emu", "argumentsTemplate": "", "killPackageProcesses": False, "install": INSTALL, "compatibility": COMPATIBILITY},
        {"id": "gb-emu", "systemId": "gb", "label": "Emu", "pkg": "org.example.emu", "argumentsTemplate": "", "killPackageProcesses": False, "install": INSTALL},
        {"id": "renpy-runner", "systemId": "renpy", "label": "Runner", "pkg": "org.example.runner", "argumentsTemplate": "", "killPackageProcesses": False},
        {"id": "old-shortname", "systemId": "sfc", "label": "Emu", "pkg": "org.example.emu", "argumentsTemplate": "", "killPackageProcesses": False},
    ],
    "engines": [
        {
            "id": "renpy",
            "detect": [{"all": [{"type": "dirExists", "path": "renpy"}, {"type": "anyFileExtensionDeep", "value": "rpa", "maxDepth": 2}]}],
            "strategies": ["ENGINEHOST", "WINE_PREFIX"],
            "enginehost": {"family": "renpy", "context": "standard"},
        },
        {
            "id": "godot",
            "detect": [{"all": [{"type": "builtin", "name": "godot"}]}, {"all": [{"type": "fileHeadRegex", "path": "project.godot", "regex": "^config_version"}]}],
            "strategies": ["WINE_PREFIX"],
            "enginehost": None,
        },
    ],
    "bios": [
        {"systemId": "snes", "name": "SNES", "files": [{"file": "bios/sufami.bin", "md5": ["0123456789abcdef0123456789abcdef"]}]},
        {"systemId": "sufami", "name": "SuFami", "files": []},
    ],
    "hardware": [
        {
            "id": "handheld",
            "name": "Handheld",
            "match": {"model": "Handheld 1"},
            "displays": [{"role": "internal", "width": 1080, "height": 1920, "position": "top"}, {"role": "addon", "position": "bottom"}],
            "gamepad": {"vendorId": "0x2022", "productId": "0x3001", "glyphFamily": "nintendo"},
            "layoutToggle": {
                "property": "persist.example.layout",
                "values": {"0": {"keysSwapped": True, "confirmOn": "right", "keycodes": {"bottom": "BUTTON_B", "right": "BUTTON_A", "top": "BUTTON_X", "left": "BUTTON_Y"}}},
            },
        },
    ],
    "controllers": [{"id": "2022-3001"}],
    "emulators": [{"id": "snes9x", "name": "Snes9x", "find": {"linux": {"systempath": ["snes9x-gtk"]}}}],
    "systems": [{"systemId": "snes", "runners": [{"emulator": "snes9x", "label": "Snes9x (Standalone)", "os": {"linux": {"command": "%EMULATOR_SNES9X% %ROM%", "default": True}}, "sources": ["es-de"]}]}],
}
UNRESOLVED = {"players.systemId": ["sfc"], "players.compatibility": [], "bios.systemId": ["sufami"]}


class References(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        for name, rows in FIXTURE.items():
            id_field = build.COLLECTIONS[name]["idField"]
            directory = self.root / name
            directory.mkdir()
            for row in rows:
                (directory / (row[id_field] + ".json")).write_text(build.dump(row), encoding="utf-8")
            (directory / "_order.json").write_text(build.dump({"order": [r[id_field] for r in rows]}), encoding="utf-8")
        self.unresolved = {k: set(v) for k, v in UNRESOLVED.items()}
        patcher = mock.patch.object(build, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def edit(self, name, item_id, change):
        path = self.root / name / (item_id + ".json")
        row = json.loads(path.read_text(encoding="utf-8"))
        change(row)
        path.write_text(build.dump(row), encoding="utf-8")

    def problems(self):
        collections = {name: build.read_collection(name) for name in build.COLLECTIONS}
        try:
            build.validate(collections, self.unresolved)
        except SystemExit as stop:
            return str(stop).splitlines()
        return []

    def assertRefused(self, *fragments):
        problems = self.problems()
        for fragment in fragments:
            self.assertTrue(any(fragment in p for p in problems), fragment + " not in " + repr(problems))
        return problems

    def test_the_fixture_is_valid(self):
        self.assertEqual([], self.problems())

    # Dangling ids

    def test_a_player_naming_a_system_nobody_has_is_refused(self):
        self.edit("players", "gb-emu", lambda r: r.update(systemId="gameboy"))
        self.assertRefused("players/gb-emu.json: systemId gameboy is no platform's or engine's id")

    def test_a_player_may_name_an_engine(self):
        self.assertEqual([], [p for p in self.problems() if "renpy-runner" in p])

    def test_a_bios_set_naming_no_platform_is_refused(self):
        self.unresolved["bios.systemId"] = set()
        self.assertRefused("bios/sufami.json: BIOS set sufami is no platform's id")

    def test_a_listed_id_that_now_resolves_must_leave_the_list(self):
        self.edit("players", "old-shortname", lambda r: r.update(systemId="snes"))
        self.assertRefused("unresolved-references.json: players.systemId sfc resolves now or is no longer used")

    def test_a_recommendation_for_an_unresolved_system_is_refused_even_when_the_system_is_listed(self):
        self.edit("players", "old-shortname", lambda r: r.update(compatibility=COMPATIBILITY))
        problems = self.assertRefused("compatibility recommends this row for sfc")
        self.assertFalse(any("systemId sfc" in p for p in problems))

    # Contradictory aliases

    def test_an_alias_that_is_an_engine_id_is_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(aliases=["Ren'Py"]))
        self.assertRefused("platforms/gb.json: the alias \"Ren'Py\" is also a name of engine renpy")

    def test_an_alias_that_repeats_the_platforms_own_name_is_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(aliases=["Nintendo GameBoy"]))
        self.assertRefused("platforms/gb.json: the alias 'Nintendo GameBoy' repeats this platform's own")

    def test_an_alias_listed_twice_is_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(aliases=["DMG", "dmg"]))
        self.assertRefused("platforms/gb.json: the alias 'dmg' repeats")

    def test_an_alias_shared_with_another_platform_is_still_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(aliases=["Super Nintendo Entertainment System"]))
        self.assertRefused("is also a name of snes")

    # Package rows that contradict each other

    def test_two_install_objects_for_one_package_are_refused(self):
        self.edit("players", "gb-emu", lambda r: r["install"]["sources"][0].pop("official"))
        self.assertRefused("players/gb-emu.json: install differs from players/snes-emu.json")

    def test_two_android_minimums_for_one_package_are_refused(self):
        self.edit("players", "gb-emu", lambda r: r.update(compatibility=dict(COMPATIBILITY, minAndroidApi=21)))
        self.assertRefused("players/gb-emu.json: compatibility requirements differs")

    def test_different_reasons_for_one_package_are_fine(self):
        self.edit("players", "gb-emu", lambda r: r.update(compatibility=dict(COMPATIBILITY, reason="Game Boy core")))
        self.assertEqual([], self.problems())

    # Engine detection schema

    def test_an_unknown_condition_type_is_refused(self):
        self.edit("engines", "renpy", lambda r: r["detect"][0]["all"].append({"type": "dirExist", "path": "game"}))
        self.assertRefused("engines/renpy.json: detect rule 1 has the unknown condition type 'dirExist'")

    def test_a_condition_missing_a_field_is_refused(self):
        self.edit("engines", "renpy", lambda r: r["detect"][0]["all"][1].pop("maxDepth"))
        self.assertRefused("detect rule 1 anyFileExtensionDeep needs maxDepth (int)")

    def test_a_misspelt_field_is_refused(self):
        self.edit("engines", "renpy", lambda r: r["detect"][0]["all"][0].update(pth="x"))
        self.assertRefused("dirExists has the unknown field pth")

    def test_a_rule_that_is_not_all_is_refused(self):
        self.edit("engines", "godot", lambda r: r["detect"].append({"any": []}))
        self.assertRefused("detect rule 3 must be {\"all\": [conditions]}")

    def test_an_empty_rule_is_refused(self):
        self.edit("engines", "godot", lambda r: r["detect"].append({"all": []}))
        self.assertRefused("detect rule 3 has no conditions")

    def test_a_path_leaving_the_game_folder_is_refused(self):
        self.edit("engines", "renpy", lambda r: r["detect"][0]["all"][0].update(path="../renpy"))
        self.assertRefused("path ../renpy must stay inside the game folder")

    def test_a_regex_that_does_not_compile_is_refused(self):
        self.edit("engines", "godot", lambda r: r["detect"][1]["all"][0].update(regex="(config"))
        self.assertRefused("regex does not compile")

    def test_an_unknown_builtin_probe_is_refused(self):
        self.edit("engines", "godot", lambda r: r["detect"][0]["all"][0].update(name="gdscript"))
        self.assertRefused("builtin gdscript is not a probe either app has")

    def test_a_depth_of_zero_is_refused(self):
        self.edit("engines", "renpy", lambda r: r["detect"][0]["all"][1].update(maxDepth=0))
        self.assertRefused("maxDepth must be 1 or more")

    def test_an_unknown_strategy_is_refused(self):
        self.edit("engines", "godot", lambda r: r.update(strategies=["WINE"]))
        self.assertRefused("strategies ['WINE'] are not launch strategies droidtop has")

    def test_enginehost_strategy_without_a_family_is_refused(self):
        self.edit("engines", "godot", lambda r: r.update(strategies=["ENGINEHOST"]))
        self.assertRefused("strategies offers ENGINEHOST but enginehost names no family")

    def test_a_runner_core_without_a_family_is_refused(self):
        self.assertIn("runners.enginehost names a core", " ".join(references.engine_problems(
            {"detect": [], "strategies": [], "enginehost": None, "runners": {"v": 1, "enginehost": {"core": {"repo": "x/y"}}, "source": "s"}})))

    # Firmware, platforms, hardware, controllers

    def test_a_bad_md5_is_refused(self):
        self.edit("bios", "snes", lambda r: r["files"][0].update(md5="0123"))
        self.assertRefused("bios/snes.json: file bios/sufami.bin md5 must be 32 lower-case hex digits")

    def test_a_bios_file_listed_twice_is_refused(self):
        self.edit("bios", "snes", lambda r: r["files"].append(dict(r["files"][0])))
        self.assertRefused("file bios/sufami.bin is listed twice")

    def test_a_bios_file_outside_the_games_root_is_refused(self):
        self.edit("bios", "snes", lambda r: r["files"][0].update(file="/system/bios.bin"))
        self.assertRefused("must be relative to the games root")

    def test_an_extension_with_a_dot_or_capitals_is_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(extensions=[".gb", "GBC", "gb"]))
        problems = self.assertRefused("extension '.gb' must be lower case", "extension 'GBC' must be lower case")
        self.assertEqual(2, len([p for p in problems if "platforms/gb.json" in p]))

    def test_an_empty_extension_is_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(extensions=["gb", ""]))
        self.assertRefused("an empty extension matches every file that has none")

    def test_a_system_map_for_no_platform_or_naming_no_emulator_is_refused(self):
        self.edit("systems", "snes", lambda r: r["runners"][0].update(emulator="bsnes"))
        self.assertRefused("names the emulator 'bsnes', which emulators/ lacks")

    def test_the_fixture_system_map_passes(self):
        self.assertEqual([], [p for p in self.problems() if p.startswith(("systems/", "emulators/"))])

    def test_an_extension_listed_twice_is_refused(self):
        self.edit("platforms", "gb", lambda r: r.update(extensions=["gb", "gb"]))
        self.assertRefused("extensions lists one twice")

    def test_hardware_without_a_model_is_refused(self):
        self.edit("hardware", "handheld", lambda r: r["match"].pop("model"))
        self.assertRefused("match.model is required")

    def test_an_internal_panel_without_a_size_is_refused(self):
        self.edit("hardware", "handheld", lambda r: r["displays"][0].pop("width"))
        self.assertRefused("an internal display needs its width and height")

    def test_a_pad_id_that_is_not_hex_is_refused(self):
        self.edit("hardware", "handheld", lambda r: r["gamepad"].update(vendorId="2022"))
        self.assertRefused("gamepad vendorId must be 0x and four hex digits")

    def test_an_unknown_glyph_family_is_refused(self):
        self.edit("hardware", "handheld", lambda r: r["gamepad"].update(glyphFamily="sega"))
        self.assertRefused("gamepad glyphFamily must be one of")

    def test_keys_swapped_contradicting_keycodes_is_refused(self):
        self.edit("hardware", "handheld", lambda r: r["layoutToggle"]["values"]["0"].update(keysSwapped=False))
        self.assertRefused("keysSwapped contradicts keycodes")

    def test_keycodes_naming_a_button_twice_are_refused(self):
        self.edit("hardware", "handheld", lambda r: r["layoutToggle"]["values"]["0"]["keycodes"].update(left="BUTTON_A"))
        self.assertRefused("keycodes must give each of bottom, right, top, left")

    def test_a_controller_file_not_named_by_its_usb_ids_is_refused(self):
        (self.root / "controllers" / "2022-3001.json").write_text(build.dump({"id": "Retroid"}), encoding="utf-8")
        (self.root / "controllers" / "2022-3001.json").rename(self.root / "controllers" / "Retroid.json")
        (self.root / "controllers" / "_order.json").write_text(build.dump({"order": ["Retroid"]}), encoding="utf-8")
        self.assertRefused("controllers/Retroid.json: a controller file is named <vendorId>-<productId>")


class Tree(unittest.TestCase):
    """The real tree passes, and the reviewed list holds only what the tree still needs."""

    def test_the_tree_and_its_unresolved_list_agree(self):
        collections = {name: build.read_collection(name) for name in build.COLLECTIONS}
        build.validate(collections)

    def test_the_unresolved_list_is_sorted_and_names_only_known_lists(self):
        document = json.loads(references.UNRESOLVED_PATH.read_text(encoding="utf-8"))
        for kind in references.UNRESOLVED_KINDS:
            self.assertEqual(sorted(set(document[kind])), document[kind], kind)
        self.assertEqual(build.dump(document), references.UNRESOLVED_PATH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
