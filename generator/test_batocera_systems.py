"""Batocera's system catalog as batocera_systems.py and from_batocera_systems.py read it.

The resolution rules are Batocera's own (python-src/batocera-es-system/FORMATS.md, "file_extensions resolution").
Run: python3 -m unittest discover -s generator -p 'test_*.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batocera_systems  # noqa: E402
import from_batocera_systems  # noqa: E402


class ResolveTest(unittest.TestCase):
    def test_omitted_inherits_and_a_bare_list_replaces(self):
        self.assertEqual(["zip", "bin"], batocera_systems.resolve(None, ["zip", "bin"]))
        self.assertEqual(["mzf"], batocera_systems.resolve(["mzf"], ["zip", "bin"]))

    def test_a_map_removes_then_adds_in_order(self):
        value = {"remove": ["bin"], "add": ["wav", "zip"]}
        self.assertEqual(["zip", "7z", "wav"], batocera_systems.resolve(value, ["zip", "bin", "7z"]))

    def test_a_map_with_values_starts_from_them_and_may_nest(self):
        value = {"values": {"values": ["a", "b"], "add": ["c"]}, "remove": ["a"]}
        self.assertEqual(["b", "c"], batocera_systems.resolve(value, ["zip"]))

    def test_remove_then_readd_keeps_it(self):
        self.assertEqual(["b", "a"], batocera_systems.resolve({"remove": ["a"], "add": ["a"]}, ["a", "b"]))


class NewPlatformsTest(unittest.TestCase):
    SYSTEMS = {
        "atom": {"name": "Atom", "manufacturer": "Acorn Computers", "hardware": "computer", "theme": "atom", "extensions": ["tap", "zip"]},
        "gaelco": {"name": "Gaelco", "manufacturer": "Sega", "hardware": "arcade", "theme": "gaelco", "extensions": ["zip"]},
        "devilutionx": {"name": "Diablo", "manufacturer": "Ports", "hardware": "port", "theme": "devilutionx", "extensions": ["mpq"]},
        "wswan": {"name": "WonderSwan", "manufacturer": "Bandai", "hardware": "portable", "theme": "wswan", "extensions": ["ws"]},
        "empty": {"name": "Empty", "manufacturer": "Nobody", "hardware": "console", "theme": "empty", "extensions": []},
    }

    def test_only_machines_es_de_lacks_become_platforms(self):
        existing = {"wonderswan": {"id": "wonderswan", "name": "Bandai WonderSwan"}}
        rows = from_batocera_systems.new_platforms(self.SYSTEMS, existing)
        self.assertEqual(["atom", "gaelco"], sorted(rows))
        self.assertEqual({"id": "atom", "name": "Acorn Computers Atom", "extensions": ["tap", "zip"], "retroArchCore": None, "theme": "atom"}, rows["atom"])
        self.assertEqual("Gaelco", rows["gaelco"]["name"])

    def test_a_name_another_platform_has_stops_the_import(self):
        existing = {"acornatom": {"id": "acornatom", "name": "Acorn Computers Atom"}}
        with self.assertRaises(SystemExit):
            from_batocera_systems.new_platforms(self.SYSTEMS, existing)


if __name__ == "__main__":
    unittest.main()
