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


if __name__ == "__main__":
    unittest.main()
