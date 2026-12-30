import json
from pathlib import Path
import unittest
from build import compatibility_problems

PLAYERS = Path(__file__).resolve().parent.parent / "players"
MELONDS_SOURCE = (
    "https://github.com/rafaelvcaetano/melonDS-android/blob/"
    "5ec3648d68382dea9c17d6fbf02544e5c2c0afed/buildSrc/src/main/kotlin/AppConfig.kt#L4"
)
FLYCAST_SOURCE = (
    "https://github.com/flyinghead/flycast/blob/"
    "5aa091fde632fb332c8d8c34e280d62dc951954c/shell/android-studio/flycast/build.gradle.kts#L20-L22"
)
MELONDS_ROWS = {
    "esde-nds-melonds": "nds",
    "daijishou-ndsi-me-magnum-melonds": "ndsi",
}


class CompatibilityTest(unittest.TestCase):
    def test_platform_recommendation_only(self):
        valid = dict(v=1, scope="platform", recommended=True, reason="Dedicated emulator", source="https://example.org/docs")
        self.assertEqual(compatibility_problems(valid), [])
        self.assertEqual(compatibility_problems(dict(valid, minAndroidApi=29, requires64Bit=True)), [])
        for change in (dict(scope="game"), dict(source="http://example.org"), dict(recommended=False), dict(v=True), dict(gameGuaranteed=True), dict(reason=""), dict(minAndroidApi=True), dict(minAndroidApi=0), dict(requires64Bit=False)):
            self.assertTrue(compatibility_problems(dict(valid, **change)))

    def test_redream_dreamcast_only_official_recommendation(self):
        primary = json.loads((PLAYERS / "esde-dreamcast-redream.json").read_text())
        alternate = json.loads((PLAYERS / "dreamcast-io-recompiled-redream-io-recompiled-redream.json").read_text())
        unrelated = json.loads((PLAYERS / "atomiswave-io-recompiled-redream-io-recompiled-redream.json").read_text())
        self.assertEqual(primary["systemId"], "dreamcast")
        self.assertEqual(primary["pkg"], "io.recompiled.redream")
        self.assertEqual(alternate["pkg"], primary["pkg"])
        for row in (primary, alternate):
            self.assertEqual(row["install"]["sources"], [
                {"kind": "play", "id": "io.recompiled.redream", "official": True}])
            self.assertIn("https://redream.io/", row["install"]["source"])
        self.assertNotIn("compatibility", alternate)
        self.assertNotIn("compatibility", unrelated)
        evidence = primary["compatibility"]
        self.assertEqual(compatibility_problems(evidence), [])
        self.assertEqual(evidence["minAndroidApi"], 21)
        self.assertNotIn("requires64Bit", evidence)
        self.assertEqual(evidence["source"], "https://redream.io/help")
        self.assertIn("OpenGL ES 3.1", evidence["reason"])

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

    def test_melonds_stable_minimum_android(self):
        for row_id, system_id in MELONDS_ROWS.items():
            with self.subTest(row=row_id):
                row = json.loads((PLAYERS / (row_id + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(row["id"], row_id)
                self.assertEqual(row["systemId"], system_id)
                self.assertEqual(row["pkg"], "me.magnum.melonds")
                compat = row["compatibility"]
                self.assertEqual(compatibility_problems(compat), [])
                self.assertEqual(compat["v"], 1)
                self.assertEqual(compat["scope"], "platform")
                self.assertIs(compat["recommended"], True)
                self.assertEqual(compat["minAndroidApi"], 24)
                self.assertNotIn("requires64Bit", compat)
                self.assertEqual(compat["source"], MELONDS_SOURCE)
                self.assertEqual(
                    set(compat),
                    {"v", "scope", "recommended", "reason", "minAndroidApi", "source"},
                )

    def test_flycast_stable_minimum_android(self):
        # Pinned Flycast v2.7 (5aa091f) README: "Dreamcast, Naomi, Naomi 2, Atomiswave" are supported;
        # shell/android-studio/flycast/build.gradle.kts lines 21-22: applicationId com.flycast.emulator, minSdk=21.
        rows = {
            "dreamcast-com-flycast-emulator-com-flycast-emulator": "dreamcast",
            "naomi-com-flycast-emulator-com-flycast-emulator": "naomi",
            "atomiswave-com-flycast-emulator-com-flycast-emulator": "atomiswave",
            "esde-naomi2-flycast": "naomi2",
        }
        for row_id, system_id in rows.items():
            with self.subTest(row=row_id):
                row = json.loads((PLAYERS / (row_id + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(row["id"], row_id)
                self.assertEqual(row["systemId"], system_id)
                self.assertEqual(row["pkg"], "com.flycast.emulator")
                self.assertEqual(row["label"], "Flycast (Standalone)")
                compat = row["compatibility"]
                self.assertEqual(compatibility_problems(compat), [])
                self.assertEqual(compat["v"], 1)
                self.assertEqual(compat["scope"], "platform")
                self.assertIs(compat["recommended"], True)
                self.assertEqual(compat["minAndroidApi"], 21)
                self.assertNotIn("requires64Bit", compat)
                self.assertEqual(compat["source"], FLYCAST_SOURCE)
                self.assertIn("Android 5.0+", compat["reason"])
                self.assertEqual(
                    set(compat),
                    {"v", "scope", "recommended", "reason", "minAndroidApi", "source"},
                )
