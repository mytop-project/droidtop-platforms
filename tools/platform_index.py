"""Reference client for the schema 2 index (docs/FORMAT.md "The index"; mytop-project/tracker#1032).

Plain Python 3, no dependencies, so Pythia can use it as is and other apps have a tested model to follow. It updates
a local copy of only the collections an app reads, fetching as little as it can:

1. index/v2.json, every time (a few KB);
2. for a collection whose digest is the one stored, nothing more;
3. with no stored copy, the collection's bundle (one request);
4. otherwise its manifest, then only the new or changed files, or the bundle when more than half changed;
5. every download is checked against the hash the index or manifest gives, and a collection is replaced whole only
   once all of it is in hand: a failure leaves the stored copy as it was.

    copy = LocalCopy.load(path)
    report = update(fetch, copy, {"platforms", "systems", "emulators", "bios"})
    copy.save(path)

`fetch(path)` returns the bytes of one repository file, for example from
https://raw.githubusercontent.com/mytop-project/oniidroid-platforms/stable/<path>. Versions this client knows: a
collection `version` other than KNOWN_VERSIONS[collection] (default 1) is skipped and its stored copy kept.
"""

import hashlib
import json

ROOT = "index/v2.json"
SCHEMA = 2
# The collection versions this client parses (docs/FORMAT.md); any other is left alone.
KNOWN_VERSIONS = {"engines": 5, "players": 2}


class IndexError_(Exception):
    """The index or a file did not match what it promised; nothing was replaced."""


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    return json.loads(data.decode("utf-8"))


class LocalCopy:
    """What an app keeps between refreshes: per collection its digest, version, meta and rows by id, in order."""

    def __init__(self, collections=None):
        self.collections = collections or {}

    @classmethod
    def load(cls, path):
        try:
            with open(path, encoding="utf-8") as handle:
                return cls(json.load(handle))
        except FileNotFoundError:
            return cls()

    def save(self, path):
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.collections, handle, ensure_ascii=False)

    def items(self, collection):
        """The rows of [collection] in the published order."""
        stored = self.collections.get(collection) or {}
        return [stored["rows"][row_id]["document"] for row_id in stored.get("order", [])]


def _from_bundle(fetch, name, entry):
    data = fetch(entry["bundle"]["path"])
    if _sha256(data) != entry["bundle"]["sha256"]:
        raise IndexError_(name + ": the bundle does not match its sha256")
    bundle = _json(data)
    id_field = entry.get("idField", "id")
    rows, order = {}, []
    for document in bundle["items"]:
        row_id = document[id_field]
        text = json.dumps(document, indent=1, ensure_ascii=False) + "\n"
        rows[row_id] = {"sha256": _sha256(text.encode("utf-8")), "document": document}
        order.append(row_id)
    return {"digest": entry["digest"], "version": bundle["version"], "meta": bundle["meta"], "order": order,
            "rows": rows}, 1


def _from_manifest(fetch, name, entry, stored):
    data = fetch(entry["manifest"])
    if _sha256(data) != entry["digest"]:
        raise IndexError_(name + ": the manifest does not match the index's digest")
    manifest = _json(data)
    changed = [(row_id, sha) for row_id, sha in manifest["files"]
               if stored["rows"].get(row_id, {}).get("sha256") != sha]
    if len(changed) * 2 > max(len(manifest["files"]), 1):
        return _from_bundle(fetch, name, entry)
    rows = {}
    fetched = 1
    for row_id, sha in manifest["files"]:
        if stored["rows"].get(row_id, {}).get("sha256") == sha:
            rows[row_id] = stored["rows"][row_id]
            continue
        text = fetch(name + "/" + row_id + ".json")
        fetched += 1
        if _sha256(text) != sha:
            raise IndexError_(name + "/" + row_id + ".json does not match the manifest")
        rows[row_id] = {"sha256": sha, "document": _json(text)}
    return {"digest": entry["digest"], "version": manifest["version"], "meta": manifest["meta"],
            "order": [row_id for row_id, _ in manifest["files"]], "rows": rows}, fetched


def update(fetch, copy, wanted, validate=None):
    """Brings [copy] up to date for the collections in [wanted]. Returns {collection: "unchanged" | "skipped" |
    "updated (N requests)"}. [validate], if given, is called with (collection, rows) before a collection is swapped
    in and may raise to refuse it, as an app's own parser does."""
    root = _json(fetch(ROOT))
    if root.get("schemaVersion") != SCHEMA:
        raise IndexError_("index/v2.json has schemaVersion " + repr(root.get("schemaVersion")))
    report = {}
    for name in sorted(wanted):
        entry = root["collections"].get(name)
        if entry is None or entry.get("version") != KNOWN_VERSIONS.get(name, 1):
            report[name] = "skipped"
            continue
        stored = copy.collections.get(name)
        if stored and stored.get("digest") == entry["digest"]:
            report[name] = "unchanged"
            continue
        if stored:
            fresh, requests = _from_manifest(fetch, name, entry, stored)
        else:
            fresh, requests = _from_bundle(fetch, name, entry)
        if validate is not None:
            validate(name, [fresh["rows"][row_id]["document"] for row_id in fresh["order"]])
        copy.collections[name] = fresh
        report[name] = "updated (" + str(requests) + " requests)"
    return report
