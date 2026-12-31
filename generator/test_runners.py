"""The cross-platform map: emulators/ and systems/ (generator/from_runners.py, references.py).

Run: python3 -m unittest discover -s generator -p 'test_*.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import from_runners  # noqa: E402
import references  # noqa: E402

RUNNER = {
    "emulator": "duckstation",
    "label": "DuckStation (Standalone)",
    "os": {"linux": {"command": "%EMULATOR_DUCKSTATION% -batch %ROM%", "default": True, "batocera": "duckstation"}},
    "sources": ["es-de", "batocera"],
}


class ParsingTest(unittest.TestCase):
    def test_emulator_ids_are_es_de_names_in_lower_case(self):
        self.assertEqual("play", from_runners.emulator_id("PLAY!"))
        self.assertEqual("rosalies-mupen-gui", from_runners.emulator_id("ROSALIES-MUPEN-GUI"))

    def test_the_core_is_read_from_every_os_file_name(self):
        for text in ("-L %CORE_RETROARCH%/mupen64plus_next_libretro.so %ROM%",
                     "-L %CORE_RETROARCH%\\mupen64plus_next_libretro.dll %ROM%",
                     "-L %CORE_RETROARCH%/mupen64plus_next_libretro.dylib %ROM%"):
            self.assertEqual("mupen64plus_next", from_runners.CORE_FILE.search(text).group(1))
        android = "%EXTRA_LIBRETRO%=%INTERNALDATA%/%ANDROIDPACKAGE%/cores/mupen64plus_next_gles3_libretro_android.so"
        self.assertEqual("mupen64plus_next_gles3", from_runners.CORE_FILE.search(android).group(1))

    def test_a_batocera_package_rename_is_read_from_its_makefile(self):
        text = "$(INSTALL) -D $(@D)/genesis_plus_gx_libretro.so $(TARGET_DIR)/usr/lib/libretro/genesisplusgx_libretro.so"
        self.assertEqual([("genesis_plus_gx", "genesisplusgx")], from_runners.MK_RENAME.findall(text))


class ValidationTest(unittest.TestCase):
    def test_a_good_row_passes(self):
        self.assertEqual([], references.system_runner_problems({"runners": [RUNNER]}, {"duckstation"}))
        emulator = {"id": "duckstation", "name": "DuckStation", "find": {"linux": {"systempath": ["duckstation-qt"]}}}
        self.assertEqual([], references.emulator_problems(emulator))

    def test_an_unknown_emulator_os_or_source_is_refused(self):
        bad = dict(RUNNER, emulator="nope", sources=["somewhere"], os={"beos": {"command": "x"}})
        problems = references.system_runner_problems({"runners": [bad]}, {"duckstation"})
        self.assertEqual(3, len(problems), problems)

    def test_an_os_entry_must_say_how_it_starts(self):
        bad = dict(RUNNER, os={"linux": {"default": True}})
        self.assertTrue(references.system_runner_problems({"runners": [bad]}, {"duckstation"}))

    def test_a_command_needs_es_de_and_a_provider_needs_batocera(self):
        bad = dict(RUNNER, sources=["batocera"])
        self.assertTrue(any("lacks es-de" in p for p in references.system_runner_problems({"runners": [bad]}, {"duckstation"})))
        bad = dict(RUNNER, sources=["es-de"])
        self.assertTrue(any("lacks batocera" in p for p in references.system_runner_problems({"runners": [bad]}, {"duckstation"})))

    def test_find_rules_use_es_de_rule_types(self):
        bad = {"id": "x", "name": "X", "find": {"linux": {"guess": ["x"]}, "windows": {}}}
        self.assertEqual(2, len(references.emulator_problems(bad)))


if __name__ == "__main__":
    unittest.main()
