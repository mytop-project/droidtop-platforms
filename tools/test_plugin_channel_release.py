"""Canonical source composition and no-move tag publication contracts."""
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock

import plugin_channel_release as channel
import plugin_line
from test_plugin_line import commit, run

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "plugin_line.py"
SHA = "a" * 40
HOST = "b" * 40
CORE = "c" * 40


class ImmutableChannel(unittest.TestCase):
    def test_immutable_tags_are_distinct_canonical_and_sha_bound(self):
        for lane in channel.CHANNELS:
            self.assertEqual(channel.immutable_tag(lane, SHA), f"plugin-{lane}.{SHA}")
        self.assertEqual(channel.immutable_tag("testing", SHA, "-demo"), f"plugin-testing-demo.{SHA}")
        for invalid in ("develop", "plugin/stable", "main", "plugin-unstable"):
            with self.assertRaises(ValueError): channel.immutable_tag(invalid, SHA)
        for invalid in ("a1", "HEAD", "a" * 41, "A" * 40):
            with self.assertRaises(ValueError): channel.immutable_tag("stable", invalid)
        with self.assertRaises(ValueError): channel.immutable_tag("stable", SHA, "/bad")

    def test_actual_workflow_does_not_use_legacy_release_mutations(self):
        text = (ROOT / ".github/workflows/droidtop-plugin-channel.yml").read_text()
        self.assertNotIn("gh release delete", text)
        self.assertNotIn("--clobber", text)
        self.assertNotIn("--force", text)
        self.assertIn('gh api --method POST', text)
        self.assertIn('"ref=refs/tags/$tag"', text)
        self.assertIn('"sha=$GITHUB_SHA"', text)
        self.assertIn('--verify-tag', text)
        self.assertIn('test "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/$GITHUB_REF_NAME" --jq .object.sha)" = "$GITHUB_SHA"', text)
        self.assertIn('needs: [verify, sign]', text)
        self.assertIn('test "$SIGNED" = true', text)
        self.assertIn('ENGINEHOST_TOOLING:', text)
        build, rest = text.split('  build:\n', 1)[1].split('  sign:\n', 1)
        sign, pub = rest.split('  publish:\n', 1)
        self.assertNotIn('secrets.PLUGIN_SIGNING_KEY', build)
        self.assertNotIn('secrets.PLUGIN_SIGNING_KEY', pub)
        self.assertIn('secrets.PLUGIN_SIGNING_KEY', sign)
        self.assertEqual(text.count('contents: write'), 1)

    def test_bundle_metadata_requires_native_signature_and_exact_source(self):
        proof = {"channel": "stable", "commit": SHA, "hostCommit": HOST, "developCommit": CORE,
                 "composition": {"line": "stable", "pluginCore": CORE, "upstream": None, "upstreamVersion": "1.0"}}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp); bundle = d / "demo.droidplugin.tar.xz"
            with tarfile.open(bundle, "w:xz") as tar:
                for name, data in (("manifest.json", b'{"id":"droidtop.demo","version":"1.0"}'), ("manifest.jws", b"synthetic-test-only")):
                    member = tarfile.TarInfo(name); member.size = len(data); tar.addfile(member, io.BytesIO(data))
            signature = mock.Mock()
            result = channel.signed_metadata(d, proof, "stable", SHA, verify_signature=signature)
            signature.assert_called_once()
            self.assertEqual(result["tag"], f"plugin-stable.{SHA}")
            self.assertFalse(result["prerelease"])
            for bad_channel, bad_sha in (("testing", SHA), ("stable", CORE)):
                with self.assertRaises(ValueError): channel.signed_metadata(d, proof, bad_channel, bad_sha, verify_signature=signature)
            signature.side_effect = ValueError("native signature refused")
            with self.assertRaises(ValueError): channel.signed_metadata(d, proof, "stable", SHA, verify_signature=signature)


class ExactComposition(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd(); self.tmp = tempfile.TemporaryDirectory(); os.chdir(self.tmp.name)
        run("init", "-q"); run("config", "user.name", "test"); run("config", "user.email", "test@example.invalid")

    def tearDown(self):
        os.chdir(self.cwd); self.tmp.cleanup()

    def test_exact_composed_line_only(self):
        upstream = commit({"upstream.txt": "upstream\n"}, "upstream")
        pin = {"upstream": {"repo": "example/repo", "ref": "v1.0", "commit": upstream}, "version": "1.0", "sharedPatches": False}
        core = commit({"plugin-line/lines/stable/line.json": json.dumps(pin), "wrapper.txt": "owned\n"}, "develop")
        run("update-ref", "refs/remotes/origin/develop", core)
        tree, _ = plugin_line.compose_tree(core, upstream, "1.0", "stable")
        line = run("commit-tree", tree, "-p", core, "-p", upstream, "-m", "composed").strip()
        proof = channel.verify_source("stable", line, TOOL, "origin/develop", HOST)
        self.assertEqual(proof["composition"]["pluginCore"], core)
        self.assertEqual(proof["composition"]["upstream"], upstream)
        self.assertEqual(proof["developCommit"], core)
        with self.assertRaises(ValueError): channel.verify_source("testing", line, TOOL, "origin/develop", HOST)
        # Preserve the pin but add an unowned line-only tree edit. The native
        # compose check must fail; a manifest/pin alone never qualifies source.
        run("read-tree", tree)
        blob = run("hash-object", "-w", "--stdin", input=b"unexpected edit").strip()
        run("update-index", "--add", "--cacheinfo", f"100644,{blob},unexpected.txt")
        changed = run("write-tree").strip()
        tampered = run("commit-tree", changed, "-p", line, "-m", "tampered").strip()
        with self.assertRaises(subprocess.CalledProcessError): channel.verify_source("stable", tampered, TOOL, "origin/develop", HOST)


if __name__ == "__main__":
    unittest.main()
