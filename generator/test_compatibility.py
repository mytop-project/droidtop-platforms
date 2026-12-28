import json
from pathlib import Path
import unittest
from build import compatibility_problems


class CompatibilityTest(unittest.TestCase):
    def test_platform_recommendation_only(self):
        valid = dict(v=1, scope="platform", recommended=True, reason="Dedicated emulator", source="https://example.org/docs")
        self.assertEqual(compatibility_problems(valid), [])
        self.assertEqual(compatibility_problems(dict(valid, minAndroidApi=29, requires64Bit=True)), [])
        for change in (dict(scope="game"), dict(source="http://example.org"), dict(recommended=False), dict(v=True), dict(gameGuaranteed=True), dict(reason=""), dict(minAndroidApi=True), dict(minAndroidApi=0), dict(requires64Bit=False)):
            self.assertTrue(compatibility_problems(dict(valid, **change)))

    def test_ppsspp_free_and_gold_platform_evidence_is_consistent(self):
        root = Path(__file__).resolve().parent.parent
        free = json.loads((root / "players/psp-org-ppsspp-ppsspp-ppsspp.json").read_text())
        gold = json.loads((root / "players/psp-org-ppsspp-ppssppgold-ppsspp-gold.json").read_text())
        alias = json.loads((root / "players/esde-psp-ppsspp.json").read_text())
        self.assertEqual("psp", free["systemId"])
        self.assertEqual("psp", gold["systemId"])
        self.assertNotEqual(free["pkg"], gold["pkg"])
        self.assertEqual(gold["pkg"], alias["pkg"])
        self.assertIn("Gold", gold["label"])
        self.assertIn("Gold", alias["label"])
        self.assertNotIn("Gold", free["label"])
        for row in (free, gold):
            evidence = row["compatibility"]
            self.assertEqual([], compatibility_problems(evidence))
            self.assertEqual("https://www.ppsspp.org/docs/reference/whygold/", evidence["source"])
            self.assertNotIn("minAndroidApi", evidence)
            self.assertNotIn("requires64Bit", evidence)
        self.assertEqual("play", gold["install"]["sources"][0]["kind"])
        self.assertEqual(gold["pkg"], gold["install"]["sources"][0]["id"])

    def test_official_dolphin_android_release_requirements(self):
        root = Path(__file__).resolve().parent.parent
        for filename, system in (("esde-gc-dolphin.json", "gc"), ("esde-wii-dolphin.json", "wii")):
            with self.subTest(system=system):
                row = json.loads((root / "players" / filename).read_text())
                self.assertEqual("org.dolphinemu.dolphinemu", row["pkg"])
                self.assertEqual(system, row["systemId"])
                evidence = row["compatibility"]
                self.assertEqual([], compatibility_problems(evidence))
                self.assertEqual(24, evidence["minAndroidApi"])
                self.assertIs(True, evidence["requires64Bit"])
                self.assertEqual("https://dolphin-emu.org/docs/faq/", evidence["source"])
