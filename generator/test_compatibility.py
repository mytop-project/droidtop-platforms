import unittest
from build import compatibility_problems


class CompatibilityTest(unittest.TestCase):
    def test_platform_recommendation_only(self):
        valid = dict(v=1, scope="platform", recommended=True, reason="Dedicated emulator", source="https://example.org/docs")
        self.assertEqual(compatibility_problems(valid), [])
        for change in (dict(scope="game"), dict(source="http://example.org"), dict(recommended=False), dict(v=True), dict(gameGuaranteed=True), dict(reason="")):
            self.assertTrue(compatibility_problems(dict(valid, **change)))
