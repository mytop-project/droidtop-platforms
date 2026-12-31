"""The schema 2 index and its reference client, against this repository's own generated files.

Run: python3 -m unittest discover -s tools -p 'test_platform_index.py'
"""
import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "generator"))
import build  # noqa: E402
import platform_index  # noqa: E402

WANTED = {"platforms", "bios", "systems", "emulators"}


class Remote:
    """The published files of this checkout, counted per request; edits apply to this copy only."""

    def __init__(self):
        self.files = {}
        self.requests = []
        for path in [build.INDEX_V2] + [str(p.relative_to(build.ROOT)) for d in build.OWNED_DIRS for p in (build.ROOT / d).glob("*.json")]:
            self.files[path] = (build.ROOT / path).read_bytes()
        for name in build.COLLECTIONS:
            for p in (build.ROOT / name).glob("*.json"):
                if not p.name.startswith("_"):
                    self.files[name + "/" + p.name] = p.read_bytes()

    def fetch(self, path):
        self.requests.append(path)
        return self.files[path]

    def edit(self, collection, row_id, change):
        """Changes one row and republishes that collection's manifest, bundle and root entry the way build.py does."""
        root = json.loads(self.files[build.INDEX_V2])
        entry = root["collections"][collection]
        manifest = json.loads(self.files[entry["manifest"]])
        items = []
        for item_id, _ in manifest["files"]:
            path = collection + "/" + item_id + ".json"
            document = json.loads(self.files[path])
            if item_id == row_id:
                change(document)
                self.files[path] = build.dump(document).encode("utf-8")
            items.append((item_id, path, self.files[path].decode("utf-8"), document))
        full = dict(entry, meta=manifest["meta"])
        new_entry, outputs = build.index_v2_entry(collection, full, items)
        for path, text in outputs.items():
            self.files[path] = text.encode("utf-8")
        root["collections"][collection] = new_entry
        self.files[build.INDEX_V2] = build.dump(root).encode("utf-8")


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.remote = Remote()
        self.copy = platform_index.LocalCopy()

    def test_a_cold_start_takes_one_bundle_per_collection_it_reads(self):
        report = platform_index.update(self.remote.fetch, self.copy, WANTED)
        self.assertEqual({n: "updated (1 requests)" for n in WANTED}, report)
        self.assertEqual(1 + len(WANTED), len(self.remote.requests))
        self.assertFalse(any(r.startswith(("players", "bundles/players")) for r in self.remote.requests))
        platforms = self.copy.items("platforms")
        self.assertEqual(json.loads(self.remote.files["platforms/psx.json"]),
                         next(p for p in platforms if p["id"] == "psx"))

    def test_nothing_changed_costs_one_small_request(self):
        platform_index.update(self.remote.fetch, self.copy, WANTED)
        self.remote.requests.clear()
        report = platform_index.update(self.remote.fetch, self.copy, WANTED)
        self.assertEqual({n: "unchanged" for n in WANTED}, report)
        self.assertEqual([platform_index.ROOT], self.remote.requests)
        self.assertLess(len(self.remote.files[platform_index.ROOT]), 8000)

    def test_one_changed_row_fetches_its_manifest_and_that_file(self):
        platform_index.update(self.remote.fetch, self.copy, WANTED)
        self.remote.edit("platforms", "psx", lambda r: r.update(name="Sony PlayStation (edited)"))
        self.remote.requests.clear()
        report = platform_index.update(self.remote.fetch, self.copy, WANTED)
        self.assertEqual("updated (2 requests)", report["platforms"])
        self.assertEqual([platform_index.ROOT, "index/v2/platforms.json", "platforms/psx.json"], self.remote.requests)
        self.assertEqual("Sony PlayStation (edited)", next(p for p in self.copy.items("platforms") if p["id"] == "psx")["name"])

    def test_a_file_that_does_not_match_its_hash_changes_nothing(self):
        platform_index.update(self.remote.fetch, self.copy, WANTED)
        before = json.dumps(self.copy.collections, sort_keys=True)
        self.remote.edit("platforms", "psx", lambda r: r.update(name="New name"))
        self.remote.files["platforms/psx.json"] = b'{"id": "psx", "name": "tampered"}\n'
        with self.assertRaises(platform_index.IndexError_):
            platform_index.update(self.remote.fetch, self.copy, WANTED)
        self.assertEqual(before, json.dumps(self.copy.collections, sort_keys=True))

    def test_an_unknown_collection_version_is_skipped(self):
        root = json.loads(self.remote.files[platform_index.ROOT])
        root["collections"]["bios"]["version"] = 99
        self.remote.files[platform_index.ROOT] = build.dump(root).encode("utf-8")
        self.assertEqual("skipped", platform_index.update(self.remote.fetch, self.copy, {"bios"})["bios"])


class IndexTest(unittest.TestCase):
    def test_schema_1_lists_only_what_old_builds_know(self):
        index = json.loads((build.ROOT / "index.json").read_text(encoding="utf-8"))
        self.assertNotIn("systems", index["collections"])
        self.assertFalse(any(f["collection"] in ("systems", "emulators") for f in index["files"]))

    def test_every_collection_is_in_schema_2(self):
        root = json.loads((build.ROOT / build.INDEX_V2).read_text(encoding="utf-8"))
        self.assertEqual(set(build.COLLECTIONS), set(root["collections"]))


if __name__ == "__main__":
    unittest.main()
