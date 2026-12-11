#!/usr/bin/env python3
"""library-specs: will moving to a new library release break the program that uses it? Answered from the
library's checked-in interface specs, without building either side (the owner, 2026-12-11: "use library specs so
we know if things will break or not without needing a whole build").

A shared library (mytop-project/tracker#867) keeps its public interface in files it checks in:

  - Kotlin/JVM modules: the binary-compatibility validator's dump, <module>/api/<module>.api;
  - Android Binder interfaces: the .aidl files themselves. Binder numbers a method by its place in the
    interface, so a method may only ever be added at the end (or carry an explicit "= N" code that never
    changes).

Two commands, both reading git objects only (no checkout of either revision):

  diff     --library DIR --from REV --to REV [--fail-on-breaking]
           What changed in the specs between two revisions of the library, split into breaking changes
           (a type or member removed or changed, an AIDL method removed, moved or changed) and additions.
           The library's own CI uses it with --fail-on-breaking against its last release.

  consumer --library DIR --from REV --to REV --sources DIR [DIR ...]
           The same diff, then which of those changes the program's sources actually touch. FROM is the
           program's pin, TO the release it would move to. Exit 1 when a breaking change touches a type the
           program uses, or when an interface the program implements gained a member it has to add.

How "uses" is decided (by reading text, so it errs towards reporting): a type is used by a source file that
names it by its full name, or that is in its package or imports its package with a wildcard and names it by its
simple name. A changed member counts only when its name (or, for a Kotlin getter getFoo, foo) also appears in a
file that uses the type; a changed constructor counts when the type is followed by "(" there. A type is
implemented by a file that declares a class extending it (": Name", "implements Name") or, for AIDL, uses
Name.Stub. Rust crates are not covered: cargo-semver-checks guards them inside each library.

Run the tests: python3 -m unittest discover -s tools -p 'test_*.py'
"""
import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

SOURCE_SUFFIXES = (".kt", ".kts", ".java", ".aidl")


def git(library, *args):
    return subprocess.run(["git", "-C", library, *args], check=True, capture_output=True, text=True).stdout


def spec_files(library, rev):
    names = git(library, "ls-tree", "-r", "--name-only", rev).splitlines()
    return [n for n in names if (n.endswith(".api") and "/api/" in f"/{n}") or n.endswith(".aidl")]


def read(library, rev, path):
    return git(library, "show", f"{rev}:{path}")


# --- Kotlin/JVM dumps -------------------------------------------------------------------------------------------

@dataclass
class ApiClass:
    name: str  # dotted, nested parts joined with "$" as in the dump
    header: str
    members: list = field(default_factory=list)

    @property
    def is_abstract(self):
        return " interface " in f" {self.header} " or " abstract " in f" {self.header} "


def parse_api(text):
    classes, current = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if current is None:
            if line.endswith("{"):
                head = line[:-1].strip()
                words = head.split(" : ")[0].split()
                current = ApiClass(words[-1].replace("/", "."), head)
            continue
        if line == "}":
            classes[current.name] = current
            current = None
        else:
            current.members.append(line)
    return classes


def member_names(member):
    """The names a source file would use to reach a dump member: fun getFoo -> getFoo, foo; field BAR -> BAR."""
    m = re.search(r"\b(?:fun|field)\s+([^\s(]+)", member)
    if not m:
        return set()
    name = m.group(1)
    if name == "<init>":
        return {"<init>"}
    names = {name.split("-")[0]}
    for prefix in ("get", "set", "is"):
        if name.startswith(prefix) and len(name) > len(prefix) and name[len(prefix)].isupper():
            rest = name[len(prefix):]
            names.add(rest[0].lower() + rest[1:] if prefix != "is" else name)
    return names


# --- AIDL --------------------------------------------------------------------------------------------------------

@dataclass
class AidlType:
    name: str  # dotted
    kind: str  # "interface" or "parcelable"
    methods: list = field(default_factory=list)


def strip_comments(text):
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"(?<!:)//[^\n]*", " ", text)  # not the // of a URL in a string


def parse_aidl(text):
    text = strip_comments(text)
    pkg = re.search(r"\bpackage\s+([\w.]+)\s*;", text)
    package = pkg.group(1) if pkg else ""
    types = {}
    for m in re.finditer(r"\b(?:@\w+\s+)*(?:oneway\s+)?interface\s+(\w+)\s*\{(.*?)\}", text, flags=re.S):
        methods = [" ".join(s.split()) for s in m.group(2).split(";") if s.strip()]
        methods = [s for s in methods if "(" in s]  # constants stay out of the method numbering
        name = f"{package}.{m.group(1)}" if package else m.group(1)
        types[name] = AidlType(name, "interface", methods)
    for m in re.finditer(r"\bparcelable\s+(\w+)\s*;", text):
        name = f"{package}.{m.group(1)}" if package else m.group(1)
        types[name] = AidlType(name, "parcelable")
    return types


def method_code(sig):
    m = re.search(r"=\s*(\d+)\s*$", sig)
    return int(m.group(1)) if m else None


def method_name(sig):
    m = re.search(r"(\w+)\s*\(", sig)
    return m.group(1) if m else sig


# --- The diff ----------------------------------------------------------------------------------------------------

@dataclass
class Change:
    type_name: str  # dotted; for a dump, the nested name with "$"
    breaking: bool
    what: str  # one line for the report
    members: set = field(default_factory=set)  # names to look for; empty means the whole type
    abstract_addition: bool = False  # a member added to an interface or abstract class
    spec: str = ""


def diff_api(path, old_text, new_text):
    old, new = parse_api(old_text), parse_api(new_text)
    changes = []
    for name, oc in old.items():
        nc = new.get(name)
        if nc is None:
            facade = set().union(*(member_names(m) for m in oc.members)) if is_facade(name) else set()
            changes.append(Change(name, True, f"type removed: {name}", members=facade, spec=path))
            continue
        if oc.header != nc.header:
            changes.append(Change(name, True, f"type declaration changed: {oc.header} -> {nc.header}", spec=path))
        removed = [m for m in oc.members if m not in nc.members]
        if removed:
            names = set().union(*(member_names(m) for m in removed))
            changes.append(Change(name, True, f"{len(removed)} member(s) removed or changed in {name}: "
                                  + "; ".join(removed), members=names, spec=path))
        added = [m for m in nc.members if m not in oc.members]
        if added:
            abstract = nc.is_abstract and any(" abstract " in f" {m} " for m in added)
            changes.append(Change(name, False, f"{len(added)} member(s) added to {name}: " + "; ".join(added),
                                  members=set().union(*(member_names(m) for m in added)),
                                  abstract_addition=abstract, spec=path))
    for name in new.keys() - old.keys():
        changes.append(Change(name, False, f"type added: {name}", spec=path))
    return changes


def diff_aidl(path, old_text, new_text):
    old, new = parse_aidl(old_text), parse_aidl(new_text)
    changes = []
    for name, ot in old.items():
        nt = new.get(name)
        if nt is None:
            changes.append(Change(name, True, f"AIDL {ot.kind} removed: {name}", spec=path))
            continue
        if ot.kind != nt.kind:
            changes.append(Change(name, True, f"AIDL {name} changed from {ot.kind} to {nt.kind}", spec=path))
            continue
        if ot.kind != "interface":
            continue
        o, n = ot.methods, nt.methods
        coded = all(method_code(s) is not None for s in o + n) and (o or n)
        if coded:
            oc = {method_code(s): s for s in o}
            nc = {method_code(s): s for s in n}
            broken = [s for c, s in oc.items() if nc.get(c) != s]
            added = [s for c, s in nc.items() if c not in oc]
        else:
            broken = [] if n[:len(o)] == o else [s for i, s in enumerate(o) if i >= len(n) or n[i] != s]
            added = n[len(o):] if not broken else [s for s in n if s not in o]
        if broken:
            changes.append(Change(name, True, f"AIDL methods of {name} removed, moved or changed (Binder numbers "
                                  f"them by place): " + "; ".join(broken), spec=path))
        if added:
            changes.append(Change(name, False, f"AIDL methods appended to {name}: " + "; ".join(added),
                                  members={method_name(s) for s in added}, abstract_addition=True, spec=path))
    for name in new.keys() - old.keys():
        changes.append(Change(name, False, f"AIDL {new[name].kind} added: {name}", spec=path))
    return changes


def diff(library, from_rev, to_rev):
    old_files, new_files = set(spec_files(library, from_rev)), set(spec_files(library, to_rev))
    changes = []
    for path in sorted(old_files | new_files):
        old_text = read(library, from_rev, path) if path in old_files else ""
        new_text = read(library, to_rev, path) if path in new_files else ""
        if old_text == new_text:
            continue
        changes += (diff_aidl if path.endswith(".aidl") else diff_api)(path, old_text, new_text)
    return changes


# --- The program's side ------------------------------------------------------------------------------------------

def load_sources(dirs, exclude=()):
    files = {}
    skip = {os.path.normpath(os.path.abspath(e)) for e in exclude}
    for d in dirs:
        for root, subdirs, names in os.walk(d):
            subdirs[:] = [s for s in subdirs if s not in (".git", "build", ".gradle", "target")
                          and os.path.normpath(os.path.abspath(os.path.join(root, s))) not in skip]
            for n in names:
                if n.endswith(SOURCE_SUFFIXES):
                    p = os.path.join(root, n)
                    with open(p, encoding="utf-8", errors="replace") as f:
                        files[p] = strip_comments(f.read())  # a name in a doc comment is not a use
    return files


def split_name(type_name):
    """dev.x.Foo$Bar -> ("dev.x", "Foo", ["Foo.Bar", "Bar"], "dev.x.Foo")"""
    top = type_name.split("$")[0]
    package, _, simple = top.rpartition(".")
    nested = type_name.split("$")[1:]
    refs = [".".join([simple] + nested)] + ([nested[-1]] if nested else [])
    return package, simple, refs, top


def is_facade(type_name):
    """A Kotlin file's top-level functions and properties land in a class named after the file plus "Kt"
    (Notices.kt -> NoticesKt). Sources never name that class: they import the functions themselves."""
    return type_name.endswith("Kt") and "$" not in type_name


def uses(text, type_name):
    package, simple, refs, top = split_name(type_name)
    if is_facade(type_name):
        return bool(re.search(rf"^\s*(?:package\s+{re.escape(package)}\s*;?\s*$|import\s+{re.escape(package)}\.)",
                              text, re.M))
    if top in text:
        return True
    in_scope = re.search(rf"^\s*package\s+{re.escape(package)}\s*;?\s*$", text, re.M) or \
        re.search(rf"^\s*import\s+{re.escape(package)}\.\*", text, re.M)
    return bool(in_scope) and any(re.search(rf"\b{re.escape(r)}\b", text) for r in refs)


def kotlin_supertypes(text):
    """The supertype lists of the Kotlin classes and objects declared in text (the part after the ':' that follows
    the name and any constructor parameters), so a parameter typed with an interface is not taken for an
    implementation of it."""
    lists = []
    for m in re.finditer(r"\b(?:class|object)\s+\w+\s*(?:<[^>{}]*>)?", text):
        i = m.end()
        while i < len(text) and text[i] in " \t\n":
            i += 1
        if text.startswith("constructor", i):
            i += len("constructor")
        while i < len(text) and text[i] in " \t":
            i += 1
        if i < len(text) and text[i] == "(":
            depth = 0
            while i < len(text):
                depth += {"(": 1, ")": -1}.get(text[i], 0)
                i += 1
                if depth == 0:
                    break
        while i < len(text) and text[i] in " \t\n":
            i += 1
        if i < len(text) and text[i] == ":":
            end = min([j for j in (text.find("{", i), text.find("\n\n", i), len(text)) if j >= 0])
            lists.append(text[i + 1:end])
    return lists


def implements(text, type_name):
    _, simple, refs, _ = split_name(type_name)
    name = re.escape(refs[-1])
    if re.search(rf"\b{name}\.Stub\s*\(", text) or re.search(rf"\bextends\s+(?:[\w.]+\.)?{name}\.Stub\b", text):
        return True  # an AIDL service: the generated Stub is the only way to implement one
    if re.search(rf"\b(?:class|interface)\s+\w+[^{{;]*\b(?:implements|extends)\b[^{{;]*\b{name}\b(?!\.Stub)", text):
        return True  # Java
    return any(re.search(rf"(?:^|[\s,(])(?:[\w.]+\.)?{name}\b(?!\.)", s) for s in kotlin_supertypes(text))


def mentions_member(text, type_name, names):
    _, simple, refs, _ = split_name(type_name)
    for n in names:
        if n == "<init>":
            if re.search(rf"\b{re.escape(refs[-1])}\s*\(", text):
                return True
        elif re.search(rf"\b{re.escape(n)}\b", text):
            return True
    return False


@dataclass
class Finding:
    change: Change
    level: str  # "breaks", "check", "fine"
    files: list


def judge(changes, files):
    findings = []
    for c in changes:
        users = [p for p, t in files.items() if uses(t, c.type_name)]
        if not users:
            findings.append(Finding(c, "fine", []))
            continue
        if c.breaking:
            touching = [p for p in users if not c.members or mentions_member(files[p], c.type_name, c.members)]
            findings.append(Finding(c, "breaks" if touching else "check", touching or users))
        elif c.abstract_addition:
            impl = [p for p in users if implements(files[p], c.type_name)]
            findings.append(Finding(c, "breaks" if impl else "fine", impl))
        else:
            findings.append(Finding(c, "fine", users))
    return findings


# --- Output ------------------------------------------------------------------------------------------------------

def report(title, findings, root):
    rel = lambda p: os.path.relpath(p, root)  # noqa: E731
    breaks = [f for f in findings if f.level == "breaks"]
    check = [f for f in findings if f.level == "check"]
    lines = [f"### {title}", ""]
    if not findings:
        lines.append("No interface spec changed.")
    elif not breaks and not check:
        lines.append(f"Safe to move: none of the {len(findings)} spec change(s) touch what this program uses.")
    for label, group in (("Breaks this program", breaks),
                         ("Changed in a type this program uses, but none of the changed members appear", check)):
        if group:
            lines += ["", f"**{label}:**"]
            for f in group:
                lines.append(f"- {f.change.what} ({f.change.spec})")
                lines += [f"  - {rel(p)}" for p in f.files[:10]]
    others = [f for f in findings if f.level == "fine"]
    if others:
        lines += ["", f"<details><summary>{len(others)} other change(s), not used here</summary>", ""]
        lines += [f"- {f.change.what}" for f in others]
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


def emit(text):
    sys.stdout.write(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("diff", "consumer"):
        s = sub.add_parser(name)
        s.add_argument("--library", required=True, help="a clone of the library with both revisions in it")
        s.add_argument("--from", dest="from_rev", required=True)
        s.add_argument("--to", dest="to_rev", required=True)
        if name == "diff":
            s.add_argument("--fail-on-breaking", action="store_true")
        else:
            s.add_argument("--sources", nargs="+", required=True, help="the program's source folders")
            s.add_argument("--exclude", nargs="*", default=[],
                           help="folders to leave out, such as the library's own submodule")
            s.add_argument("--title", default="")
    a = p.parse_args(argv)
    changes = diff(a.library, a.from_rev, a.to_rev)
    if a.cmd == "diff":
        breaking = [c for c in changes if c.breaking]
        lines = [f"### Interface specs, {a.from_rev} -> {a.to_rev}", ""]
        lines += [f"- {'BREAKING ' if c.breaking else ''}{c.what} ({c.spec})" for c in changes] or ["No change."]
        emit("\n".join(lines) + "\n")
        return 1 if a.fail_on_breaking and breaking else 0
    findings = judge(changes, load_sources(a.sources, a.exclude))
    emit(report(a.title or f"{a.from_rev} -> {a.to_rev}", findings, os.getcwd()))
    return 1 if any(f.level == "breaks" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
