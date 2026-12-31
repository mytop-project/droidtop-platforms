"""Tests for library_specs.py: each builds a tiny library in a scratch git repository with two tagged revisions,
and where needed a tiny program that uses it."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import library_specs as ls  # noqa: E402

API_V1 = """public final class dev/x/ui/Item {
\tpublic fun <init> (Ljava/lang/String;)V
\tpublic final fun getTitle ()Ljava/lang/String;
\tpublic final fun render ()V
}

public abstract interface class dev/x/ui/Source {
\tpublic abstract fun load ()Ljava/util/List;
}

public final class dev/x/ui/NoticesKt {
\tpublic static final fun spokenName (Ljava/lang/String;)Ljava/lang/String;
\tpublic static final fun unused ()V
}

public final class dev/x/ui/Other {
\tpublic final fun gone ()V
}
"""

AIDL_V1 = """package dev.x.host;
/** The broker. */
interface IBroker {
    // the main call
    String call(String request);
    void ping();
}
"""


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class Repo:
    def __init__(self, root):
        self.root = root
        sh(root, "git", "init", "-q", "-b", "main")
        sh(root, "git", "config", "user.email", "t@example.invalid")
        sh(root, "git", "config", "user.name", "t")
        sh(root, "git", "config", "commit.gpgsign", "false")

    def put(self, files, tag):
        for path, text in files.items():
            full = os.path.join(self.root, path)
            if text is None:
                os.remove(full)
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(text)
        sh(self.root, "git", "add", "-A")
        sh(self.root, "git", "commit", "-q", "--allow-empty", "-m", tag)
        sh(self.root, "git", "tag", tag)


class ReleaseAncestorTests(unittest.TestCase):
    pinned = "a" * 40
    release = "b" * 40

    def response(self, **changes):
        result = {
            "status": "behind", "ahead_by": 0, "behind_by": 5,
            "base_commit": {"sha": self.pinned},
            "merge_base_commit": {"sha": self.release},
        }
        result.update(changes)
        return result

    def test_exact_ancestor_only(self):
        self.assertTrue(ls.release_is_ancestor(self.response(), self.pinned, self.release))

    def test_forward_divergent_and_unknown_are_not_skipped(self):
        for status in ("ahead", "diverged", "identical", None):
            self.assertFalse(ls.release_is_ancestor(self.response(status=status), self.pinned, self.release))
        self.assertFalse(ls.release_is_ancestor(self.response(ahead_by=1), self.pinned, self.release))
        self.assertFalse(ls.release_is_ancestor(self.response(behind_by=0), self.pinned, self.release))
        self.assertFalse(ls.release_is_ancestor(self.response(merge_base_commit={"sha": "c" * 40}),
                                                self.pinned, self.release))
        self.assertFalse(ls.release_is_ancestor(self.response(base_commit={"sha": "c" * 40}),
                                                self.pinned, self.release))
        for invalid in ({}, None, [], self.response(behind_by="5"), self.response(ahead_by=False)):
            self.assertFalse(ls.release_is_ancestor(invalid, self.pinned, self.release))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = os.path.join(self.tmp.name, "lib")
        self.app = os.path.join(self.tmp.name, "app")
        os.makedirs(self.lib)
        os.makedirs(self.app)
        self.repo = Repo(self.lib)
        self.repo.put({"ui/api/ui.api": API_V1, "aidl/dev/x/host/IBroker.aidl": AIDL_V1}, "v1")

    def tearDown(self):
        self.tmp.cleanup()

    def v2(self, **files):
        self.repo.put(files, "v2")

    def changes(self):
        return ls.diff(self.lib, "v1", "v2")

    def source(self, path, text):
        full = os.path.join(self.app, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def consumer(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = ls.main(["consumer", "--library", self.lib, "--from", "v1", "--to", "v2",
                            "--sources", self.app, *extra])
        return code, out.getvalue()


class DiffTests(Base):
    def test_no_change(self):
        self.v2()
        self.assertEqual(self.changes(), [])

    def test_added_member_is_not_breaking(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n",
                                                    "\tpublic final fun render ()V\n\tpublic final fun hide ()V\n")})
        [c] = self.changes()
        self.assertFalse(c.breaking)
        self.assertFalse(c.abstract_addition)

    def test_removed_member_is_breaking(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        [c] = self.changes()
        self.assertTrue(c.breaking)
        self.assertEqual(c.members, {"render"})

    def test_getter_names_include_property(self):
        self.assertEqual(ls.member_names("public final fun getTitle ()Ljava/lang/String;"), {"getTitle", "title"})
        self.assertEqual(ls.member_names("public final fun isOn ()Z"), {"isOn"})
        self.assertEqual(ls.member_names("public fun <init> ()V"), {"<init>"})
        self.assertEqual(ls.member_names("public final fun copy-abc ()V"), {"copy"})

    def test_removed_type_is_breaking(self):
        self.v2(**{"ui/api/ui.api": API_V1.split("public final class dev/x/ui/Other")[0]})
        [c] = self.changes()
        self.assertTrue(c.breaking)
        self.assertEqual(c.type_name, "dev.x.ui.Other")

    def test_abstract_member_added_to_interface(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace(
            "\tpublic abstract fun load ()Ljava/util/List;\n",
            "\tpublic abstract fun load ()Ljava/util/List;\n\tpublic abstract fun size ()I\n")})
        [c] = self.changes()
        self.assertFalse(c.breaking)
        self.assertTrue(c.abstract_addition)

    def test_aidl_append_is_fine(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("void ping();", "void ping();\n    int count();")})
        [c] = self.changes()
        self.assertFalse(c.breaking)
        self.assertTrue(c.abstract_addition)
        self.assertEqual(c.members, {"count"})

    def test_aidl_insert_in_middle_is_breaking(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("void ping();", "int count();\n    void ping();")})
        changes = self.changes()
        self.assertTrue(any(c.breaking for c in changes))

    def test_aidl_reorder_is_breaking(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace(
            "String call(String request);\n    void ping();", "void ping();\n    String call(String request);")})
        self.assertTrue(any(c.breaking for c in self.changes()))

    def test_aidl_comment_change_is_no_change(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("the main call", "the main call, documented")})
        self.assertEqual(self.changes(), [])

    def test_aidl_explicit_codes_allow_reordering_text(self):
        coded = "package dev.x.host;\ninterface IBroker {\n    String call(String r) = 1;\n    void ping() = 2;\n}\n"
        self.repo.put({"aidl/dev/x/host/IBroker.aidl": coded}, "v1b")
        self.repo.put({"aidl/dev/x/host/IBroker.aidl": coded.replace(
            "String call(String r) = 1;\n    void ping() = 2;", "void ping() = 2;\n    String call(String r) = 1;")},
            "v2b")
        self.assertEqual(ls.diff(self.lib, "v1b", "v2b"), [])

    def test_aidl_removed_file_is_breaking(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": None})
        [c] = self.changes()
        self.assertTrue(c.breaking)

    def test_diff_command_exit_code(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ls.main(["diff", "--library", self.lib, "--from", "v1", "--to", "v2"]), 0)
            self.assertEqual(ls.main(["diff", "--library", self.lib, "--from", "v1", "--to", "v2",
                                      "--fail-on-breaking"]), 1)


class ConsumerTests(Base):
    def test_unused_breaking_change_is_safe(self):
        self.v2(**{"ui/api/ui.api": API_V1.split("public final class dev/x/ui/Other")[0]})
        self.source("src/A.kt", "package app\nimport dev.x.ui.Item\nfun f() = Item(\"a\").render()\n")
        code, out = self.consumer()
        self.assertEqual(code, 0)
        self.assertIn("Safe to move", out)

    def test_used_removed_member_breaks(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        self.source("src/A.kt", "package app\nimport dev.x.ui.Item\nfun f() = Item(\"a\").render()\n")
        code, out = self.consumer()
        self.assertEqual(code, 1)
        self.assertIn("Breaks this program", out)
        self.assertIn("A.kt", out)

    def test_removed_getter_matched_by_property(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun getTitle ()Ljava/lang/String;\n", "")})
        self.source("src/A.kt", "package app\nimport dev.x.ui.*\nfun f(i: Item) = i.title\n")
        code, _ = self.consumer()
        self.assertEqual(code, 1)

    def test_used_type_but_other_member_is_only_a_check(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        self.source("src/A.kt", "package app\nimport dev.x.ui.Item\nfun f(i: Item) = i.title\n")
        code, out = self.consumer()
        self.assertEqual(code, 0)
        self.assertIn("none of the changed members appear", out)

    def test_same_package_simple_name_counts(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        self.source("src/A.kt", "package dev.x.ui\nfun f(i: Item) = i.render()\n")
        code, _ = self.consumer()
        self.assertEqual(code, 1)

    def test_simple_name_without_import_does_not_count(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        self.source("src/A.kt", "package app\nclass Item { fun render() {} }\nfun f() = Item().render()\n")
        code, _ = self.consumer()
        self.assertEqual(code, 0)

    def test_aidl_append_breaks_an_implementer(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("void ping();", "void ping();\n    int count();")})
        self.source("src/Host.kt", "package app\nimport dev.x.host.IBroker\n"
                    "class Host : IBroker.Stub() {\n  override fun call(r: String) = r\n  override fun ping() {}\n}\n")
        code, out = self.consumer()
        self.assertEqual(code, 1)
        self.assertIn("Host.kt", out)

    def test_aidl_append_is_fine_for_a_caller(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("void ping();", "void ping();\n    int count();")})
        self.source("src/Client.kt", "package app\nimport dev.x.host.IBroker\nfun f(b: IBroker) = b.ping()\n")
        code, _ = self.consumer()
        self.assertEqual(code, 0)

    def test_aidl_append_is_fine_for_a_holder_of_the_interface(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("void ping();", "void ping();\n    int count();")})
        self.source("src/Use.kt", "package app\nimport dev.x.host.IBroker\n"
                    "class Holder(val b: IBroker) {\n  fun f(binder: android.os.IBinder) = IBroker.Stub.asInterface(binder)\n"
                    "  var c: IBroker? = null\n}\n")
        code, _ = self.consumer()
        self.assertEqual(code, 0)

    def test_names_in_comments_do_not_count(self):
        self.v2(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("void ping();", "void ping();\n    int count();")})
        self.source("src/Doc.kt", "package app\n/** This class extends the idea of [dev.x.host.IBroker]. */\n"
                    "class Doc : Base() {}\n// see https://example.invalid/x : IBroker\n")
        code, _ = self.consumer()
        self.assertEqual(code, 0)

    def test_top_level_function_removed_breaks_its_importer(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace(
            "\tpublic static final fun spokenName (Ljava/lang/String;)Ljava/lang/String;\n", "")})
        self.source("src/N.kt", "package app\nimport dev.x.ui.spokenName\nfun f() = spokenName(\"a\")\n")
        code, _ = self.consumer()
        self.assertEqual(code, 1)

    def test_other_top_level_function_removed_is_fine(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic static final fun unused ()V\n", "")})
        self.source("src/N.kt", "package app\nimport dev.x.ui.spokenName\nfun f() = spokenName(\"a\")\n")
        code, _ = self.consumer()
        self.assertEqual(code, 0)

    def test_excluded_folder_is_skipped(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        self.source("vendor/lib/A.kt", "package dev.x.ui\nfun f(i: Item) = i.render()\n")
        self.assertEqual(self.consumer()[0], 1)
        self.assertEqual(self.consumer("--exclude", os.path.join(self.app, "vendor"))[0], 0)

    def test_kotlin_supertype_after_constructor(self):
        self.assertTrue(ls.implements("class S(val x: Int) : Base(), dev.x.ui.Source {\n}", "dev.x.ui.Source"))
        self.assertFalse(ls.implements("class S(val s: Source) : Base() {\n}", "dev.x.ui.Source"))
        self.assertTrue(ls.implements("public class H extends IBroker.Stub {}", "dev.x.host.IBroker"))
        self.assertTrue(ls.implements("object O : IBroker.Stub() {}", "dev.x.host.IBroker"))

    def test_interface_member_added_breaks_kotlin_implementer(self):
        self.v2(**{"ui/api/ui.api": API_V1.replace(
            "\tpublic abstract fun load ()Ljava/util/List;\n",
            "\tpublic abstract fun load ()Ljava/util/List;\n\tpublic abstract fun size ()I\n")})
        self.source("src/S.kt", "package app\nimport dev.x.ui.Source\nclass S : Source {\n"
                    "  override fun load() = listOf<Any>()\n}\n")
        code, _ = self.consumer()
        self.assertEqual(code, 1)

    def test_step_summary_written(self):
        self.v2()
        summary = os.path.join(self.tmp.name, "summary.md")
        os.environ["GITHUB_STEP_SUMMARY"] = summary
        try:
            self.consumer()
        finally:
            del os.environ["GITHUB_STEP_SUMMARY"]
        with open(summary) as f:
            self.assertIn("No interface spec changed", f.read())



RUST_V1 = """pub mod demo
pub mod demo::store
pub fn demo::open(path: &str) -> demo::store::Store
pub fn demo::unused()
pub struct demo::store::Store
impl demo::store::Store
pub fn demo::store::Store::get(&self, key: &str) -> core::option::Option<alloc::string::String>
pub fn demo::store::Store::len(&self) -> usize
impl demo::store::Backend for demo::store::Store
pub trait demo::store::Backend
pub fn demo::store::Backend::read(&self) -> u8
pub enum demo::store::Mode
pub demo::store::Mode::Fast
pub demo::store::Mode::Safe
"""


class RustTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = os.path.join(self.tmp.name, "lib")
        self.app = os.path.join(self.tmp.name, "app")
        os.makedirs(self.lib)
        os.makedirs(self.app)
        self.repo = Repo(self.lib)
        self.repo.put({"demo/api/demo.public-api.txt": RUST_V1}, "v1")

    def tearDown(self):
        self.tmp.cleanup()

    def v2(self, text):
        self.repo.put({"demo/api/demo.public-api.txt": text}, "v2")

    def source(self, text):
        with open(os.path.join(self.app, "main.rs"), "w") as f:
            f.write(text)

    def consumer(self):
        with redirect_stdout(io.StringIO()):
            return ls.main(["consumer", "--library", self.lib, "--from", "v1", "--to", "v2", "--sources", self.app])

    def test_parse_lines(self):
        self.assertEqual(ls.parse_rust_line("pub fn demo::store::Store::get(&self) -> u8"),
                         ("demo::store::Store", "fn", "get"))
        self.assertEqual(ls.parse_rust_line("pub struct demo::store::Store"), ("demo::store::Store", "struct", None))
        self.assertEqual(ls.parse_rust_line("pub fn demo::open(p: &str)"), ("demo::", "fn", "open"))
        self.assertEqual(ls.parse_rust_line("pub demo::store::Mode::Fast"), ("demo::store::Mode", "field", "Fast"))
        self.assertEqual(ls.parse_rust_line("impl demo::store::Backend for demo::store::Store"),
                         ("impl", "demo::store::Backend", "demo::store::Store"))
        self.assertIsNone(ls.parse_rust_line("impl demo::store::Store"))

    def test_addition_is_not_breaking(self):
        self.v2(RUST_V1 + "pub fn demo::store::Store::clear(&mut self)\n")
        [c] = ls.diff(self.lib, "v1", "v2")
        self.assertFalse(c.breaking)
        self.assertFalse(c.abstract_addition)

    def test_removed_method_breaks_a_caller(self):
        self.v2(RUST_V1.replace("pub fn demo::store::Store::get(&self, key: &str) -> core::option::Option<alloc::string::String>\n", ""))
        self.source("use demo::store::Store;\nfn f(s: &Store) { s.get(\"k\"); }\n")
        self.assertEqual(self.consumer(), 1)

    def test_removed_method_not_called_is_fine(self):
        self.v2(RUST_V1.replace("pub fn demo::store::Store::len(&self) -> usize\n", ""))
        self.source("use demo::store::Store;\nfn f(s: &Store) { s.get(\"k\"); }\n")
        self.assertEqual(self.consumer(), 0)

    def test_changed_signature_breaks(self):
        self.v2(RUST_V1.replace("pub fn demo::open(path: &str)", "pub fn demo::open(path: &std::path::Path)"))
        self.source("fn main() { let s = demo::open(\"x\"); }\n")
        self.assertEqual(self.consumer(), 1)

    def test_root_function_removed_unused(self):
        self.v2(RUST_V1.replace("pub fn demo::unused()\n", ""))
        self.source("fn main() { let s = demo::open(\"x\"); }\n")
        self.assertEqual(self.consumer(), 0)

    def test_other_crate_with_same_names_does_not_count(self):
        self.v2(RUST_V1.replace("pub fn demo::store::Store::get(&self, key: &str) -> core::option::Option<alloc::string::String>\n", ""))
        self.source("use other::Store;\nfn f(s: &Store) { s.get(\"k\"); }\n")
        self.assertEqual(self.consumer(), 0)

    def test_trait_method_added_breaks_implementer(self):
        self.v2(RUST_V1 + "pub fn demo::store::Backend::write(&mut self, b: u8)\n")
        [c] = ls.diff(self.lib, "v1", "v2")
        self.assertTrue(c.abstract_addition)
        self.source("use demo::store::Backend;\nstruct Mine;\nimpl Backend for Mine { fn read(&self) -> u8 { 0 } }\n")
        self.assertEqual(self.consumer(), 1)

    def test_trait_method_added_fine_for_caller(self):
        self.v2(RUST_V1 + "pub fn demo::store::Backend::write(&mut self, b: u8)\n")
        self.source("use demo::store::Backend;\nfn f(b: &dyn Backend) -> u8 { b.read() }\n")
        self.assertEqual(self.consumer(), 0)

    def test_removed_variant_breaks_user(self):
        self.v2(RUST_V1.replace("pub demo::store::Mode::Safe\n", ""))
        self.source("use demo::store::Mode;\nfn f() -> Mode { Mode::Safe }\n")
        self.assertEqual(self.consumer(), 1)

    def test_removed_type_breaks_user(self):
        self.v2(RUST_V1.replace("pub enum demo::store::Mode\npub demo::store::Mode::Fast\npub demo::store::Mode::Safe\n", ""))
        self.source("use demo::store::{Store, Mode};\nfn f() -> Mode { Mode::Fast }\n")
        self.assertEqual(self.consumer(), 1)


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        self.repo = Repo(self.lib)
        self.repo.put({"Cargo.toml": '[workspace.package]\nversion = "0.3.0"\n', "ui/api/ui.api": API_V1,
                       "aidl/dev/x/host/IBroker.aidl": AIDL_V1}, "v0.3.0")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, **files):
        self.n = getattr(self, "n", 0) + 1
        self.repo.put(files, f"work-{self.n}")

    def run_rules(self):
        return ls.rules(self.lib, "", "")

    def test_nothing_changed(self):
        self.commit()
        self.assertEqual(self.run_rules()[0], 0)

    def test_breaking_dump_change_needs_breaking_version(self):
        self.commit(**{"ui/api/ui.api": API_V1.replace("\tpublic final fun render ()V\n", "")})
        self.assertEqual(self.run_rules()[0], 1)
        self.commit(**{"Cargo.toml": '[workspace.package]\nversion = "0.4.0"\n'})
        self.assertEqual(self.run_rules()[0], 0)

    def test_aidl_break_fails_whatever_the_version(self):
        self.commit(**{"aidl/dev/x/host/IBroker.aidl": AIDL_V1.replace("    void ping();\n", ""),
                       "Cargo.toml": '[workspace.package]\nversion = "1.0.0"\n'})
        self.assertEqual(self.run_rules()[0], 1)

    def test_newly_published_format_is_not_a_change(self):
        self.commit(**{"demo/api/demo.public-api.txt": RUST_V1})
        code, text = self.run_rules()
        self.assertEqual(code, 0)
        self.assertIn("published from here on", text)

    def test_versions(self):
        self.assertTrue(ls.is_breaking_version("v0.3.6", "0.4.0"))
        self.assertFalse(ls.is_breaking_version("v0.3.6", "0.3.7"))
        self.assertTrue(ls.is_breaking_version("v1.2.0", "2.0.0"))
        self.assertFalse(ls.is_breaking_version("v1.2.0", "1.9.0"))
        self.assertTrue(ls.is_breaking_version("v0.5.0-pre.1", "0.6.0"))

    def test_gradle_version(self):
        os.remove(os.path.join(self.lib, "Cargo.toml"))
        with open(os.path.join(self.lib, "gradle.properties"), "w") as f:
            f.write("org.gradle.jvmargs=-Xmx2g\nlib.version=0.1.4\n")
        self.assertEqual(ls.library_version(self.lib), "0.1.4")


class DepsTests(unittest.TestCase):
    def test_cargo_git_dependencies(self):
        with tempfile.TemporaryDirectory() as d:
            Repo(d)
            os.makedirs(os.path.join(d, "crates", "a"))
            with open(os.path.join(d, "crates", "a", "Cargo.toml"), "w") as f:
                f.write('[dependencies]\nnet-remote = { git = "https://github.com/mytop-project/mytop-net", tag = "v0.2.6" }\n'
                        'x = { git = "https://github.com/someone/else", rev = "abc" }\n'
                        'w = { git = "https://github.com/mytop-project/windowcast.git", rev = "7359936" }\n')
            self.assertEqual(ls.deps(d), [{"repo": "mytop-project/mytop-net", "from": "v0.2.6", "submodule": ""},
                                          {"repo": "mytop-project/windowcast", "from": "7359936", "submodule": ""}])


class UnpublishedTests(Base):
    def test_consumer_cannot_tell_for_a_new_format(self):
        self.repo.put({"demo/api/demo.public-api.txt": RUST_V1}, "v2")
        code, out = self.consumer()
        self.assertEqual(code, 0)
        self.assertIn("Can't tell for the Rust API listing", out)

    def test_consumer_cannot_tell_when_no_version_publishes_a_spec(self):
        bare = os.path.join(self.tmp.name, "bare")
        os.makedirs(bare)
        repo = Repo(bare)
        repo.put({"README.md": "one\n"}, "v1")
        repo.put({"README.md": "two\n"}, "v2")
        out = io.StringIO()
        with redirect_stdout(out):
            code = ls.main(["consumer", "--library", bare, "--from", "v1", "--to", "v2", "--sources", self.app])
        self.assertEqual(code, 0)
        self.assertIn("Can't tell: this version publishes no interface spec yet", out.getvalue())
        self.assertNotIn("No interface spec changed", out.getvalue())


if __name__ == "__main__":
    unittest.main()


# --- Compatibility ranges (mytop-project/tracker#1035) ---------------------------------------------------------

class RangeTests(unittest.TestCase):
    def test_caret_and_comparators(self):
        r = ls.parse_range("0.7")
        self.assertTrue(ls.in_range("v0.7.0", r))
        self.assertTrue(ls.in_range("0.7.9", r))
        self.assertFalse(ls.in_range("0.8.0", r))
        self.assertFalse(ls.in_range("0.6.9", r))
        r = ls.parse_range(">=0.41, <0.43")
        self.assertTrue(ls.in_range("v0.42.3", r))
        self.assertFalse(ls.in_range("v0.43.0", r))
        self.assertTrue(ls.in_range("1.4.0", ls.parse_range("^1.2")))
        self.assertFalse(ls.in_range("2.0.0", ls.parse_range("^1.2")))
        self.assertTrue(ls.in_range("0.0.3", ls.parse_range("^0.0.3")))
        self.assertFalse(ls.in_range("0.0.4", ls.parse_range("^0.0.3")))

    def test_pre_release_sits_below_its_release(self):
        r = ls.parse_range(">=0.5.23, <0.6")
        self.assertFalse(ls.in_range("v0.5.23-dev.1019", r))
        self.assertTrue(ls.in_range("v0.5.24-dev.1", r))

    def test_ranges_need_both_ends(self):
        for bad in (">=0.7", "<0.8", "", "latest", "0.7 || 0.8"):
            with self.assertRaises(ls.CompatError, msg=bad):
                ls.parse_range(bad)

    def test_protocol_ranges(self):
        self.assertEqual(ls.parse_protocol_range("17..=18"), (17, 18))
        self.assertEqual(ls.parse_protocol_range("17..19"), (17, 18))
        self.assertEqual(ls.parse_protocol_range(18), (18, 18))
        with self.assertRaises(ls.CompatError):
            ls.parse_protocol_range("19..=17")


class ProtocolRuleTests(unittest.TestCase):
    def fails(self, old, new, breaking=False):
        return ls.protocol_rules(old, new, breaking)[0]

    def test_additive_bump_keeping_the_minimum_passes(self):
        self.assertEqual(self.fails({"wc": (17, 17)}, {"wc": (17, 18)}), [])

    def test_bump_that_drops_the_old_version_fails_even_when_breaking(self):
        self.assertTrue(self.fails({"wc": (17, 17)}, {"wc": (18, 18)}, breaking=True))

    def test_raising_the_minimum_needs_a_breaking_version(self):
        self.assertTrue(self.fails({"wc": (16, 18)}, {"wc": (17, 18)}))
        self.assertEqual(self.fails({"wc": (16, 18)}, {"wc": (17, 18)}, breaking=True), [])

    def test_current_never_goes_down(self):
        self.assertTrue(self.fails({"wc": (17, 18)}, {"wc": (17, 17)}, breaking=True))

    def test_dropping_a_protocol_needs_a_breaking_version(self):
        self.assertTrue(self.fails({"wc": (17, 18)}, {}))
        self.assertEqual(self.fails({"wc": (17, 18)}, {}, breaking=True), [])

    def test_bad_declaration(self):
        with self.assertRaises(ls.CompatError):
            ls.protocols_of({"protocols": {"wc": {"current": 17, "minimum": 18}}}, "x")
        with self.assertRaises(ls.CompatError):
            ls.protocols_of({"protocols": {"wc": {"current": "18"}}}, "x")


class CompatRulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        self.repo = Repo(self.lib)
        self.repo.put({"Cargo.toml": '[workspace.package]\nversion = "0.41.0"\n',
                       "compat.toml": "[protocols.windowcast]\ncurrent = 17\nminimum = 17\n"}, "v0.41.0")

    def tearDown(self):
        self.tmp.cleanup()

    def test_forced_update_fails_and_negotiated_bump_passes(self):
        self.repo.put({"compat.toml": "[protocols.windowcast]\ncurrent = 18\nminimum = 18\n",
                       "Cargo.toml": '[workspace.package]\nversion = "0.42.0"\n'}, "work-1")
        code, text = ls.rules(self.lib, "", "")
        self.assertEqual(code, 1, text)
        self.assertIn("share no version", text)
        self.repo.put({"compat.toml": "[protocols.windowcast]\ncurrent = 18\nminimum = 17\n"}, "work-2")
        code, text = ls.rules(self.lib, "", "")
        self.assertEqual(code, 0, text)
        self.assertIn("17 to 17 -> 17 to 18", text)

    def test_invalid_compat_fails(self):
        self.repo.put({"compat.toml": "[protocols.windowcast\n"}, "work-1")
        self.assertEqual(ls.rules(self.lib, "", "")[0], 1)


REFS = """aaaa000000000000000000000000000000000001\trefs/tags/v0.6.2
aaaa000000000000000000000000000000000002\trefs/tags/v0.7.0
aaaa000000000000000000000000000000000003\trefs/tags/v0.7.4
bbbb000000000000000000000000000000000009\trefs/tags/v0.7.5
aaaa000000000000000000000000000000000004\trefs/tags/v0.7.5^{}
aaaa000000000000000000000000000000000005\trefs/tags/v0.8.0
aaaa000000000000000000000000000000000006\trefs/tags/v0.8.1-rc.1
"""


class ProgramRangesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prog = self.tmp.name
        Repo(self.prog)
        os.makedirs(os.path.join(self.prog, "crates", "a"))
        self.write("crates/a/Cargo.toml",
                   '[dependencies]\nsync-core = { git = "https://github.com/mytop-project/mytop-sync", tag = "v0.7.0" }\n'
                   'sync-pair = { git = "https://github.com/mytop-project/mytop-sync", tag = "v0.7.0" }\n')
        self.write("app/ui.pin", "v0.7.4  # mytop-ui release\n")
        sh(self.prog, "git", "add", "-A")
        sh(self.prog, "git", "update-index", "--add", "--cacheinfo",
           "160000,aaaa000000000000000000000000000000000001,vendor/ui")
        sh(self.prog, "git", "commit", "-q", "-m", "program")
        self.described = []

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, text):
        os.makedirs(os.path.dirname(os.path.join(self.prog, path)), exist_ok=True)
        with open(os.path.join(self.prog, path), "w") as f:
            f.write(text)

    def check(self, compat):
        self.write("compat.toml", compat)
        return ls.check_ranges(self.prog, refs_for=lambda repo: REFS,
                               describe_for=lambda repo, sha: self.described.append(sha) or "v0.7.0")

    def test_locks_in_and_out_of_range(self):
        code, text, results = self.check(
            '[libraries."mytop-project/mytop-sync"]\nrange = ">=0.7, <0.8"\nlock = "cargo"\n'
            '[libraries."mytop-project/mytop-ui"]\nrange = "0.7"\nlock = "submodule:vendor/ui"\n'
            '[protocols.windowcast]\nrange = "17..=18"\n')
        self.assertEqual(code, 1, text)
        by = {r["repo"]: r for r in results}
        self.assertTrue(by["mytop-project/mytop-sync"]["ok"])
        self.assertEqual(by["mytop-project/mytop-sync"]["newest_in_range"], "v0.7.5")
        self.assertEqual(by["mytop-project/mytop-sync"]["newest_in_range_sha"], "aaaa000000000000000000000000000000000004")
        self.assertEqual(by["mytop-project/mytop-sync"]["newest"], "v0.8.0")
        self.assertFalse(by["mytop-project/mytop-ui"]["ok"])
        self.assertIn("vendor/ui is at v0.6.2, outside the range this program accepts (0.7)", text)
        self.assertIn("accepts 17 to 18", text)

    def test_untagged_commit_is_described(self):
        sh(self.prog, "git", "update-index", "--cacheinfo", "160000,cccc000000000000000000000000000000000007,vendor/ui")
        sh(self.prog, "git", "commit", "-q", "-m", "move")
        code, text, _ = self.check('[libraries."mytop-project/mytop-ui"]\nrange = "0.7"\nlock = "submodule:vendor/ui"\n')
        self.assertEqual(code, 0, text)
        self.assertIn("a commit after v0.7.0", text)
        self.assertEqual(self.described, ["cccc000000000000000000000000000000000007"])

    def test_disagreeing_cargo_pins_fail(self):
        self.write("crates/a/Cargo.toml",
                   '[dependencies]\nsync-core = { git = "https://github.com/mytop-project/mytop-sync", tag = "v0.7.0" }\n'
                   'sync-pair = { git = "https://github.com/mytop-project/mytop-sync", rev = "abc" }\n')
        code, text, _ = self.check('[libraries."mytop-project/mytop-sync"]\nrange = "0.7"\nlock = "cargo"\n')
        self.assertEqual(code, 1)
        self.assertIn("disagree", text)

    def test_move_locks_to_newest_in_range(self):
        _, _, results = self.check(
            '[libraries."mytop-project/mytop-sync"]\nrange = "0.7"\nlock = "cargo"\n'
            '[libraries."mytop-project/mytop-ui"]\nrange = ">=0.6, <0.8"\nlock = "submodule:vendor/ui"\n'
            '[libraries."mytop-project/pinned"]\nrange = "0.7"\nlock = "file:app/ui.pin"\n')
        for r in results:
            self.assertTrue(ls.move_lock(self.prog, r["repo"], r["lock"], r["newest_in_range"], r["newest_in_range_sha"]))
        cargo = open(os.path.join(self.prog, "crates/a/Cargo.toml")).read()
        self.assertEqual(cargo.count('tag = "v0.7.5"'), 2)
        staged = subprocess.run(["git", "ls-files", "-s", "vendor/ui"], cwd=self.prog, capture_output=True,
                                text=True).stdout
        self.assertIn("aaaa000000000000000000000000000000000004", staged)
        self.assertEqual(open(os.path.join(self.prog, "app/ui.pin")).read(), "v0.7.5  # mytop-ui release\n")

    def test_no_compat_file_is_not_checked(self):
        self.assertEqual(ls.check_ranges(self.prog), (0, "", []))
