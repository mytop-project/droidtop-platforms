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

Compatibility ranges (mytop-project/tracker#1035), from compat.toml:

  rules       also checks a library's [protocols.NAME] current and minimum against its last release.
  ranges      --program DIR [--json FILE]   each lock a program's [libraries."owner/name"] names lies inside its range.
  move-locks  --program DIR [--only REPO ...]   moves those locks to the newest release inside the range, staged.

Run the tests: python3 -m unittest discover -s tools -p 'test_*.py'
"""
import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

SOURCE_SUFFIXES = (".kt", ".kts", ".java", ".aidl", ".rs")
RUST_SUFFIX = ".public-api.txt"


def git(library, *args):
    return subprocess.run(["git", "-C", library, *args], check=True, capture_output=True, text=True).stdout


def spec_files(library, rev):
    names = git(library, "ls-tree", "-r", "--name-only", rev).splitlines()
    return [n for n in names if (n.endswith(".api") and "/api/" in f"/{n}") or n.endswith(".aidl")
            or (n.endswith(RUST_SUFFIX) and "/api/" in f"/{n}")]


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


# --- Rust public API listings -----------------------------------------------------------------------------------
# A crate's listing is cargo-public-api's output (--simplified), checked in as <crate>/api/<lib name>.public-api.txt:
# one public item per line, by its full path ("pub fn my_crate::Client::new(...) -> Self", "pub struct
# my_crate::Client", "impl my_crate::Source for my_crate::Disk"). Its "owner" here is the type a member belongs to, or,
# for a free function, constant or macro, its module (as a Kotlin file facade).

RUST_TYPE_KINDS = {"struct", "enum", "trait", "union", "type", "mod"}
RUST_PATH = re.compile(r"(?<![\w:])([A-Za-z_]\w*(?:::[A-Za-z_]\w*)+)")


def parse_rust_line(line):
    """-> (owner, kind, member or None) for an item line; ("impl", trait, type) for a trait impl; None otherwise."""
    line = re.sub(r"^(#\[[^\]]*\]\s*)+", "", line.strip())
    if not line:
        return None
    if line.startswith("impl"):
        m = re.match(r"impl(?:<.*?>)?\s+(?:!?\s*)?(.+?)\s+for\s+(.+)$", line)
        if not m:
            return None  # an inherent impl block line says nothing by itself
        trait = RUST_PATH.search(m.group(1))
        typ = RUST_PATH.search(m.group(2))
        return ("impl", trait.group(1) if trait else m.group(1), typ.group(1) if typ else m.group(2))
    if not line.startswith("pub"):
        return None
    head = line.split("(")[0].split("<")[0]
    words = re.findall(r"[A-Za-z_]+", head.split("::")[0])
    kind = next((w for w in words if w in RUST_TYPE_KINDS | {"fn", "const", "static", "macro", "use"}), "field")
    m = RUST_PATH.search(line[len("pub"):])
    if not m:
        return None
    path = m.group(1)
    if kind in RUST_TYPE_KINDS:
        return (path, kind, None)
    segs = path.split("::")
    owner = "::".join(segs[:-1])
    return (owner if "::" in owner else owner + "::", kind, segs[-1])  # "my_crate::" owns the crate root's items


def parse_rust(text):
    """-> {owner: ApiClass}; header holds the owner's own declaration line, members every other line under it."""
    owners = {}
    kinds = {}
    for raw in text.splitlines():
        parsed = parse_rust_line(raw)
        if not parsed:
            continue
        line = raw.strip()
        if parsed[0] == "impl":
            _, trait, typ = parsed
            owners.setdefault(typ, ApiClass(typ, "")).members.append(line)
            continue
        owner, kind, member = parsed
        if member is None:
            owners.setdefault(owner, ApiClass(owner, "")).header = line
            kinds[owner] = kind
        else:
            owners.setdefault(owner, ApiClass(owner, "")).members.append(line)
    return owners, kinds


def rust_member_names(line):
    parsed = parse_rust_line(line)
    if not parsed:
        return set()
    if parsed[0] == "impl":
        return {parsed[1].split("::")[-1]}
    return {parsed[2]} if parsed[2] else set()


def diff_rust(path, old_text, new_text):
    old, old_kinds = parse_rust(old_text)
    new, new_kinds = parse_rust(new_text)
    changes = []
    for name, oc in old.items():
        nc = new.get(name)
        if nc is None or (oc.header and not nc.header):
            members = set() if old_kinds.get(name, "mod") != "mod" else set().union(*map(rust_member_names, oc.members))
            changes.append(Change(name, True, f"item removed: {name}", members=members, spec=path))
            continue
        if oc.header and oc.header != nc.header:
            changes.append(Change(name, True, f"declaration changed: {oc.header} -> {nc.header}", spec=path))
        removed = [m for m in oc.members if m not in nc.members]
        if removed:
            changes.append(Change(name, True, f"{len(removed)} item(s) removed or changed under {name}: "
                                  + "; ".join(removed), members=set().union(*map(rust_member_names, removed)),
                                  spec=path))
        added = [m for m in nc.members if m not in oc.members]
        if added:
            trait = new_kinds.get(name) == "trait" and any(parse_rust_line(m)[1] == "fn" for m in added
                                                             if parse_rust_line(m) and parse_rust_line(m)[0] != "impl")
            changes.append(Change(name, False, f"{len(added)} item(s) added under {name}: " + "; ".join(added),
                                  members=set().union(*map(rust_member_names, added)), abstract_addition=trait,
                                  spec=path))
    for name in new.keys() - old.keys():
        changes.append(Change(name, False, f"item added: {name}", spec=path))
    return changes


def diff(library, from_rev, to_rev):
    old_files, new_files = set(spec_files(library, from_rev)), set(spec_files(library, to_rev))
    changes = []
    for path in sorted(old_files | new_files):
        old_text = read(library, from_rev, path) if path in old_files else ""
        new_text = read(library, to_rev, path) if path in new_files else ""
        if old_text == new_text:
            continue
        kind = diff_aidl if path.endswith(".aidl") else diff_rust if path.endswith(RUST_SUFFIX) else diff_api
        changes += kind(path, old_text, new_text)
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
    if "::" in type_name:
        return rust_uses(text, type_name)
    package, simple, refs, top = split_name(type_name)
    if is_facade(type_name):
        return bool(re.search(rf"^\s*(?:package\s+{re.escape(package)}\s*;?\s*$|import\s+{re.escape(package)}\.)",
                              text, re.M))
    if top in text:
        return True
    in_scope = re.search(rf"^\s*package\s+{re.escape(package)}\s*;?\s*$", text, re.M) or \
        re.search(rf"^\s*import\s+{re.escape(package)}\.\*", text, re.M)
    return bool(in_scope) and any(re.search(rf"\b{re.escape(r)}\b", text) for r in refs)


def rust_uses(text, owner):
    """A Rust file uses an item when it names the crate and either spells the item's path or brings its name in."""
    segs = [s for s in owner.split("::") if s]
    crate = segs[0]
    if not re.search(rf"\b{re.escape(crate)}::|\buse\s+{re.escape(crate)}\b", text):
        return False
    if owner in text:
        return True
    last = segs[-1]
    if len(segs) == 1:
        return True  # the crate root's free items: decided by the member names
    return bool(re.search(rf"\b{re.escape(last)}\b", text))


def rust_implements(text, owner):
    name = re.escape(owner.split("::")[-1])
    return bool(re.search(rf"\bimpl\b[^{{;]*?\b{name}\b(?:<[^{{;]*?>)?\s+for\b", text))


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
    if "::" in type_name:
        return rust_implements(text, type_name)
    _, simple, refs, _ = split_name(type_name)
    name = re.escape(refs[-1])
    if re.search(rf"\b{name}\.Stub\s*\(", text) or re.search(rf"\bextends\s+(?:[\w.]+\.)?{name}\.Stub\b", text):
        return True  # an AIDL service: the generated Stub is the only way to implement one
    if re.search(rf"\b(?:class|interface)\s+\w+[^{{;]*\b(?:implements|extends)\b[^{{;]*\b{name}\b(?!\.Stub)", text):
        return True  # Java
    return any(re.search(rf"(?:^|[\s,(])(?:[\w.]+\.)?{name}\b(?!\.)", s) for s in kotlin_supertypes(text))


def mentions_member(text, type_name, names):
    if "::" in type_name:
        return any(re.search(rf"\b{re.escape(n)}\b", text) for n in names)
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


# --- What a revision publishes, and the version rule -------------------------------------------------------------

FORMATS = {"Kotlin API dump": lambda n: n.endswith(".api"), "AIDL": lambda n: n.endswith(".aidl"),
           "Rust API listing": lambda n: n.endswith(RUST_SUFFIX)}


def format_of(path):
    return next(name for name, test in FORMATS.items() if test(path))


def unpublished(library, from_rev, to_rev):
    """Spec formats TO has and FROM has none of: FROM predates them, so their changes can't be told."""
    old = {format_of(n) for n in spec_files(library, from_rev)}
    new = {format_of(n) for n in spec_files(library, to_rev)}
    return sorted(new - old)


def known_changes(library, from_rev, to_rev):
    missing = unpublished(library, from_rev, to_rev)
    return [c for c in diff(library, from_rev, to_rev) if format_of(c.spec) not in missing], missing


def library_version(library):
    """The version the next release will carry: the root Cargo.toml's ([workspace.package] or [package]), else
    gradle.properties' lib.version, version or VERSION_NAME."""
    cargo = os.path.join(library, "Cargo.toml")
    if os.path.exists(cargo):
        section = None
        for line in open(cargo, encoding="utf-8"):
            s = line.strip()
            if s.startswith("["):
                section = s
            m = re.match(r'version\s*=\s*"([^"]+)"', s)
            if m and section in ("[workspace.package]", "[package]"):
                return m.group(1)
    props = os.path.join(library, "gradle.properties")
    if os.path.exists(props):
        for key in ("lib.version", "version", "VERSION_NAME"):
            for line in open(props, encoding="utf-8"):
                m = re.match(rf"\s*{re.escape(key)}\s*=\s*(\S+)", line)
                if m:
                    return m.group(1)
    return None


def is_breaking_version(last, now):
    def parts(v):
        nums = re.findall(r"\d+", v.lstrip("v").split("-")[0])
        return [int(x) for x in nums[:3]] + [0] * (3 - len(nums[:3]))
    lmaj, lmin, _ = parts(last)
    nmaj, nmin, _ = parts(now)
    return nmaj > lmaj or (lmaj == 0 and nmaj == 0 and nmin > lmin)


def rules(library, from_rev, version):
    """A library's own CI: since its last release, an AIDL interface only grows at the end (always), and any other
    breaking spec change needs a breaking version. -> (exit code, report)"""
    if not from_rev:
        run = subprocess.run(["git", "-C", library, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "HEAD"],
                             capture_output=True, text=True)
        from_rev = run.stdout.strip()
    if not from_rev:
        try:
            protocols_of(compat_at(library, None), COMPAT)
        except CompatError as e:
            return 1, f"### Library spec\n\n**Fails:** {e}\n"
        return 0, "### Library spec\n\nNothing released yet; nothing to compare.\n"
    changes, missing = known_changes(library, from_rev, "HEAD")
    lines = [f"### Library spec since {from_rev}", ""]
    lines += [f"- {f} is published from here on; {from_rev} has none to compare with." for f in missing]
    lines += [f"- {'BREAKING ' if c.breaking else ''}{c.what} ({c.spec})" for c in changes]
    if not changes and not missing:
        lines.append("- No spec changed.")
    aidl = [c for c in changes if c.breaking and c.spec.endswith(".aidl")]
    other = [c for c in changes if c.breaking and not c.spec.endswith(".aidl")]
    code = 0
    if aidl:
        lines += ["", "**Fails:** an AIDL interface lost, moved or changed a method. Binder numbers methods by their "
                  "place, so installed apps built against the old file would call the wrong one, whatever the version "
                  "says. Add methods at the end, or add a new interface beside the old one."]
        code = 1
    version = version or library_version(library)
    if other:
        if version and is_breaking_version(from_rev, version):
            lines += ["", f"Breaking changes since {from_rev}, and {version} is a breaking version: the CHANGELOG must "
                      "say what broke."]
        else:
            lines += ["", f"**Fails:** breaking spec changes since {from_rev}, but the version ({version or 'unknown'})"
                      " is not a breaking version after it (a new major, or in 0.x a new minor)."]
            code = 1
    try:
        old_p = protocols_of(compat_at(library, from_rev), f"{COMPAT} at {from_rev}")
        new_p = protocols_of(compat_at(library, None), COMPAT)
    except CompatError as e:
        return 1, "\n".join(lines + ["", f"**Fails:** {e}"]) + "\n"
    if old_p or new_p:
        fails, notes = protocol_rules(old_p, new_p, bool(version) and is_breaking_version(from_rev, version))
        lines += ["", "Protocols (compat.toml, mytop-project/tracker#1035):"] + [f"- {n}" for n in notes]
        if fails:
            lines += [""] + [f"**Fails:** {f}" for f in fails]
            code = 1
    return code, "\n".join(lines) + "\n"


def deps(program):
    """The mytop-project libraries a program uses: vendored submodules, and Cargo git dependencies.
    -> [{"repo", "from", "submodule"}]"""
    found = {}
    gm = os.path.join(program, ".gitmodules")
    if os.path.exists(gm):
        cfg = subprocess.run(["git", "config", "-f", gm, "--get-regexp", r"^submodule\..*\.(path|url)$"],
                             capture_output=True, text=True).stdout.splitlines()
        subs = {}
        for line in cfg:
            key, value = line.split(" ", 1)
            subs.setdefault(key.rsplit(".", 1)[0], {})[key.rsplit(".", 1)[1]] = value
        for s in subs.values():
            m = re.search(r"github\.com[/:]mytop-project/([\w.-]+?)(?:\.git)?/?$", s.get("url", ""))
            if not m or "path" not in s:
                continue
            tree = git(program, "ls-tree", "HEAD", "--", s["path"]).split()
            if len(tree) >= 3 and tree[1] == "commit":
                found[f"mytop-project/{m.group(1)}"] = {"repo": f"mytop-project/{m.group(1)}", "from": tree[2],
                                                        "submodule": s["path"]}
    for root, subdirs, names in os.walk(program):
        subdirs[:] = [d for d in subdirs if d not in (".git", "target", "build", "vendor", "node_modules")]
        if "Cargo.toml" not in names:
            continue
        text = open(os.path.join(root, "Cargo.toml"), encoding="utf-8").read()
        for m in re.finditer(r'git\s*=\s*"https://github\.com/mytop-project/([\w.-]+?)(?:\.git)?"([^}\n]*)', text):
            ref = re.search(r'\b(?:tag|rev)\s*=\s*"([^"]+)"', m.group(2))
            repo = f"mytop-project/{m.group(1)}"
            if ref and repo not in found:
                found[repo] = {"repo": repo, "from": ref.group(1), "submodule": ""}
    return sorted(found.values(), key=lambda d: d["repo"])


# --- Compatibility ranges (mytop-project/tracker#1035) ------------------------------------------------------------
#
# The owner, 2026-12-31: "We need libraries to include a range of compatibility, not direct version ties."
# A library's compat.toml says which protocol versions a release speaks ([protocols.NAME] current, minimum);
# a program's compat.toml says which versions of each library it accepts ([libraries."owner/name"] range, lock).
# The lock (a submodule commit, a Cargo rev or tag, a pin file) is the exact version built; it must lie in the range.

COMPAT = "compat.toml"
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


class CompatError(ValueError):
    pass


def parse_toml(text, where):
    import tomllib
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise CompatError(f"{where}: {e}") from None


def compat_at(library, rev):
    """The library's compat.toml at REV (a git revision, or None for the working tree), or {} when it has none."""
    if rev is None:
        path = os.path.join(library, COMPAT)
        if not os.path.exists(path):
            return {}
        return parse_toml(open(path, encoding="utf-8").read(), COMPAT)
    run = subprocess.run(["git", "-C", library, "show", f"{rev}:{COMPAT}"], capture_output=True, text=True)
    return parse_toml(run.stdout, f"{COMPAT} at {rev}") if run.returncode == 0 else {}


def parse_version(text):
    """'v1.2.3', '1.2', '0.5.23-dev.1019' -> (major, minor, patch, release) where release is 0 for a pre-release."""
    m = re.fullmatch(r"v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(-[\w.]+)?", text.strip())
    if not m:
        raise CompatError(f"not a version: {text!r}")
    return int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0), 0 if m.group(4) else 1


def caret_upper(v, parts):
    """The first version a caret range excludes: ^1.2 -> 2.0.0, ^0.7 -> 0.8.0, ^0.0.3 -> 0.0.4."""
    major, minor, patch = v[:3]
    if major > 0 or parts == 1:
        return (major + 1, 0, 0, 0)
    if minor > 0 or parts == 2:
        return (0, minor + 1, 0, 0)
    return (0, 0, patch + 1, 0)


def parse_range(text):
    """A semver range as Cargo writes it: comparators joined by commas ('>=0.7, <0.8'), or a bare or ^ version
    meaning the caret range ('0.7' == '>=0.7.0, <0.8.0'). -> list of (op, version)"""
    if not isinstance(text, str) or not text.strip():
        raise CompatError("a range must be a non-empty string")
    out = []
    for part in (p.strip() for p in text.split(",")):
        m = re.fullmatch(r"(>=|<=|>|<|=|\^)?\s*(v?\d+(?:\.\d+){0,2}(?:-[\w.]+)?)", part)
        if not m:
            raise CompatError(f"not a range: {text!r}")
        op, v = m.group(1) or "^", m.group(2)
        ver = parse_version(v)
        if op == "^":
            parts = len(v.lstrip("v").split("-")[0].split("."))
            out += [(">=", ver[:3] + (0,)), ("<", caret_upper(ver, parts))]
        else:
            out.append((op, ver))
    lows = [v for op, v in out if op in (">=", ">", "=")]
    if not any(op in ("<", "<=", "=") for op, _ in out):
        raise CompatError(f"{text!r} has no upper bound: say where the next breaking version starts")
    if not lows:
        raise CompatError(f"{text!r} has no lower bound: say the oldest version that works")
    return out


def in_range(version, comparators):
    v = parse_version(version) if isinstance(version, str) else version
    checks = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b,
              "<": lambda a, b: a < b, "=": lambda a, b: a[:3] == b[:3]}
    return all(checks[op](v, bound) for op, bound in comparators)


def parse_protocol_range(text):
    """'17..=18', '17..19' or a single '18' -> (low, high) inclusive."""
    s = str(text).strip()
    m = re.fullmatch(r"(\d+)\s*\.\.(=?)\s*(\d+)", s)
    if m:
        low, high = int(m.group(1)), int(m.group(3)) - (0 if m.group(2) else 1)
    elif s.isdigit():
        low = high = int(s)
    else:
        raise CompatError(f"not a protocol range: {text!r} (write it as 17..=18)")
    if low > high:
        raise CompatError(f"empty protocol range: {text!r}")
    return low, high


def protocols_of(compat, where):
    out = {}
    for name, p in (compat.get("protocols") or {}).items():
        if not isinstance(p, dict) or not isinstance(p.get("current"), int) or not isinstance(p.get("minimum"), int):
            raise CompatError(f"{where}: [protocols.{name}] needs whole numbers current and minimum")
        if p["minimum"] > p["current"]:
            raise CompatError(f"{where}: [protocols.{name}] minimum {p['minimum']} is above current {p['current']}")
        out[name] = (p["minimum"], p["current"])
    return out


def protocol_rules(old, new, breaking):
    """Since the last release: current never goes down; minimum never goes above the last release's current (that
    would force both sides to update together); raising minimum, or dropping a protocol, needs a breaking version.
    old and new map a protocol's name to (minimum, current). -> (failures, notes)"""
    fails, notes = [], []
    for name, (nmin, ncur) in sorted(new.items()):
        if name not in old:
            notes.append(f"protocol {name}: speaks {nmin} to {ncur} (newly declared)")
            continue
        omin, ocur = old[name]
        notes.append(f"protocol {name}: {omin} to {ocur} -> {nmin} to {ncur}")
        if ncur < ocur:
            fails.append(f"protocol {name}: current went down from {ocur} to {ncur}; a release never speaks an older "
                         "protocol than the one before it.")
        if nmin > ocur:
            fails.append(f"protocol {name}: minimum {nmin} is above the last release's current {ocur}, so the two "
                         "releases share no version and every device would have to update at once. Keep minimum at "
                         f"{ocur} or lower for at least this release.")
        elif nmin > omin and not breaking:
            fails.append(f"protocol {name}: minimum rose from {omin} to {nmin}, which stops older devices connecting; "
                         "that needs a breaking version, and the CHANGELOG must say which devices stop working.")
        elif nmin > omin:
            notes.append(f"protocol {name}: minimum rose to {nmin} in a breaking version: the CHANGELOG must say "
                         "which devices stop working.")
    for name in sorted(old.keys() - new.keys()):
        if not breaking:
            fails.append(f"protocol {name}: no longer declared; dropping a protocol needs a breaking version.")
    return fails, notes


# The program's side.

def release_tags(refs_text):
    """vX.Y.Z tags and their commits from `git ls-remote --tags` output. -> {tag: sha}"""
    tags, peeled = {}, {}
    for line in refs_text.splitlines():
        if "\t" not in line and " " not in line:
            continue
        sha, ref = line.split(None, 1)
        if not ref.startswith("refs/tags/"):
            continue
        name = ref[len("refs/tags/"):]
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        elif RELEASE_TAG.match(name):
            tags[name] = sha
    return {t: peeled.get(t, s) for t, s in tags.items()}


def newest(tags, comparators=None):
    ok = [t for t in tags if comparators is None or in_range(t, comparators)]
    return max(ok, key=parse_version) if ok else None


def cargo_locks(program, repo):
    """Every Cargo git dependency on REPO: [(file, line number, ref kind, ref)]."""
    found = []
    pat = re.compile(r'git\s*=\s*"https://github\.com/' + re.escape(repo) + r'(?:\.git)?"([^}\n]*)')
    for root, subdirs, names in os.walk(program):
        subdirs[:] = [d for d in subdirs if d not in (".git", "target", "build", "vendor", "node_modules")]
        if "Cargo.toml" not in names:
            continue
        path = os.path.join(root, "Cargo.toml")
        for n, line in enumerate(open(path, encoding="utf-8"), 1):
            m = pat.search(line)
            if m:
                ref = re.search(r'\b(tag|rev)\s*=\s*"([^"]+)"', m.group(1))
                found.append((path, n, ref.group(1) if ref else "", ref.group(2) if ref else ""))
    return found


def read_lock(program, repo, lock):
    """What a lock says the program builds: a tag name or a commit. -> (ref, where) """
    kind, _, arg = lock.partition(":")
    if kind == "submodule":
        tree = git(program, "ls-tree", "HEAD", "--", arg).split()
        if len(tree) < 3 or tree[1] != "commit":
            raise CompatError(f"{arg} is not a submodule")
        return tree[2], arg
    if kind == "cargo":
        locks = cargo_locks(program, repo)
        if not locks:
            raise CompatError(f"no Cargo git dependency on {repo}")
        refs = {ref for _, _, _, ref in locks}
        if "" in refs:
            raise CompatError(f"a Cargo dependency on {repo} has no tag or rev")
        if len(refs) > 1:
            raise CompatError(f"the Cargo dependencies on {repo} disagree ({', '.join(sorted(refs))}); "
                              "keep one library at one version")
        return refs.pop(), "Cargo.toml"
    if kind == "file":
        path = os.path.join(program, arg)
        if not os.path.exists(path):
            raise CompatError(f"{arg} does not exist")
        words = [w for line in open(path, encoding="utf-8") for w in line.split("#")[0].split()]
        if not words:
            raise CompatError(f"{arg} is empty")
        return words[0], arg
    raise CompatError(f"lock {lock!r}: write submodule:PATH, cargo or file:PATH")


def describe(repo, sha, url=None):
    """The newest release tag at or before SHA, from a commit-only fetch of the library. -> tag or None"""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["git", "init", "-q", d], check=True)
        url = url or f"https://github.com/{repo}"
        fetched = subprocess.run(["git", "-C", d, "fetch", "-q", "--filter=tree:0", "--tags", url, sha],
                                 capture_output=True, text=True)
        if fetched.returncode != 0:
            return None
        run = subprocess.run(["git", "-C", d, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*",
                              sha], capture_output=True, text=True)
        tag = run.stdout.strip()
        return tag if RELEASE_TAG.match(tag) else None


def check_ranges(program, refs_for=None, describe_for=None):
    """Each library the program's compat.toml names: is its lock inside the range, and which releases are in it?
    -> (exit code, report, [result dicts])"""
    path = os.path.join(program, COMPAT)
    if not os.path.exists(path):
        return 0, "", []
    refs_for = refs_for or (lambda repo: git(program, "ls-remote", "--tags", f"https://github.com/{repo}"))
    describe_for = describe_for or describe
    compat = parse_toml(open(path, encoding="utf-8").read(), COMPAT)
    lines, results, code = ["### Compatibility ranges (compat.toml)", ""], [], 0
    for name, p in (compat.get("protocols") or {}).items():
        try:
            low, high = parse_protocol_range((p or {}).get("range", ""))
            lines.append(f"- protocol {name}: accepts {low} to {high}")
        except CompatError as e:
            lines.append(f"- **protocol {name}:** {e}")
            code = 1
    for repo, entry in (compat.get("libraries") or {}).items():
        res = {"repo": repo, "range": (entry or {}).get("range", ""), "lock": (entry or {}).get("lock", "")}
        results.append(res)
        try:
            comparators = parse_range(res["range"])
            ref, where = read_lock(program, repo, res["lock"])
            tags = release_tags(refs_for(repo))
            if ref in tags or RELEASE_TAG.match(ref) or re.fullmatch(r"v\d+\.\d+\.\d+-[\w.]+", ref):
                version, exact = ref, True
            else:
                by_sha = [t for t, s in tags.items() if s == ref]
                if by_sha:
                    version, exact = newest(by_sha), True
                else:
                    version, exact = describe_for(repo, ref), False
            res.update(locked=ref, version=version, newest_in_range=newest(tags, comparators), newest=newest(tags))
            res["newest_in_range_sha"] = tags.get(res["newest_in_range"]) if res["newest_in_range"] else None
            shown = version if exact else (f"a commit after {version}" if version else "a commit with no release before it")
            if version is None or not in_range(version, comparators):
                res["ok"] = False
                code = 1
                lines.append(f"- **{repo}:** {where} is at {shown}, outside the range this program accepts "
                             f"({res['range']}).")
            else:
                res["ok"] = True
                lines.append(f"- {repo}: {where} is at {shown}, inside {res['range']}.")
            if res["newest_in_range"] and res["newest_in_range"] != version:
                lines.append(f"  - newest release in range: {res['newest_in_range']}")
            if res["newest"] and res["newest"] != res["newest_in_range"]:
                lines.append(f"  - newest release, outside the range: {res['newest']} (widening the range is a code "
                             "change here, after checking that release)")
        except (CompatError, subprocess.CalledProcessError) as e:
            res["ok"] = False
            code = 1
            msg = e.stderr.strip() if isinstance(e, subprocess.CalledProcessError) and e.stderr else str(e)
            lines.append(f"- **{repo}:** {msg}")
    return code, "\n".join(lines) + "\n", results


def move_lock(program, repo, lock, tag, sha):
    """Move one lock to TAG (commit SHA) and stage it. Submodules move in the index only (no checkout needed);
    Cargo deps get tag = TAG; pin files get TAG. -> True when something changed"""
    kind, _, arg = lock.partition(":")
    if kind == "submodule":
        current = git(program, "ls-tree", "HEAD", "--", arg).split()[2]
        if current == sha:
            return False
        git(program, "update-index", "--cacheinfo", f"160000,{sha},{arg}")
        return True
    if kind == "cargo":
        changed = False
        for path, n, _, ref in cargo_locks(program, repo):
            if ref == tag:
                continue
            lines = open(path, encoding="utf-8").read().split("\n")
            lines[n - 1] = re.sub(r'\b(?:tag|rev)\s*=\s*"[^"]+"', f'tag = "{tag}"', lines[n - 1], count=1)
            open(path, "w", encoding="utf-8").write("\n".join(lines))
            git(program, "add", "--", os.path.relpath(path, program))
            changed = True
        return changed
    if kind == "file":
        path = os.path.join(program, arg)
        text = open(path, encoding="utf-8").read()
        first = next((w for line in text.splitlines() for w in line.split("#")[0].split()), None)
        if first == tag:
            return False
        open(path, "w", encoding="utf-8").write(text.replace(first, tag, 1) if first else tag + "\n")
        git(program, "add", "--", arg)
        return True
    raise CompatError(f"lock {lock!r}: write submodule:PATH, cargo or file:PATH")


# --- Output ------------------------------------------------------------------------------------------------------

def report(title, findings, root, missing=()):
    rel = lambda p: os.path.relpath(p, root)  # noqa: E731
    breaks = [f for f in findings if f.level == "breaks"]
    check = [f for f in findings if f.level == "check"]
    lines = [f"### {title}", ""]
    for f in missing:
        lines.append(f"Can't tell for the {f}: the pinned version predates it, so there is nothing to compare with.")
    if missing:
        lines.append("")
    if not findings:
        lines.append("No interface spec changed." if not missing else "Nothing else in the specs changed.")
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


def release_is_ancestor(comparison, pinned, release):
    """Accept only proof that the automatically selected release predates the exact pin."""
    if not isinstance(comparison, dict) or pinned == release:
        return False
    base = comparison.get("base_commit")
    merge_base = comparison.get("merge_base_commit")
    ahead = comparison.get("ahead_by")
    behind = comparison.get("behind_by")
    return (comparison.get("status") == "behind"
            and isinstance(base, dict) and base.get("sha") == pinned
            and isinstance(merge_base, dict) and merge_base.get("sha") == release
            and type(ahead) is int and ahead == 0
            and type(behind) is int and behind > 0)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rules", help="a library's own CI: AIDL only grows, other breaks need a breaking version")
    r.add_argument("--library", default=".")
    r.add_argument("--from", dest="from_rev", default="", help="default: the last vX.Y.Z tag before HEAD")
    r.add_argument("--version", default="", help="default: read from Cargo.toml or gradle.properties")
    d = sub.add_parser("deps", help="list the mytop-project libraries a program uses, as JSON")
    d.add_argument("--program", default=".")
    g = sub.add_parser("ranges", help="a program's side: each lock in compat.toml lies inside its range")
    g.add_argument("--program", default=".")
    g.add_argument("--json", default="", help="also write the results here, for the workflow")
    m = sub.add_parser("move-locks", help="move each lock in compat.toml to the newest release inside its range")
    m.add_argument("--program", default=".")
    m.add_argument("--only", nargs="*", default=None, help="only these libraries (owner/name)")
    a = sub.add_parser("release-ancestor", help="prove a selected release tag is older than the pin from a compare response")
    a.add_argument("--from", dest="from_rev", required=True)
    a.add_argument("--to", dest="to_rev", required=True)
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
    if a.cmd == "rules":
        code, text = rules(a.library, a.from_rev, a.version)
        emit(text)
        return code
    if a.cmd == "deps":
        print(json.dumps(deps(a.program), indent=1))
        return 0
    if a.cmd in ("ranges", "move-locks"):
        try:
            code, text, results = check_ranges(a.program)
        except CompatError as e:
            emit(f"### Compatibility ranges\n\n**Fails:** {e}\n")
            return 1
        if a.cmd == "ranges":
            emit(text)
            if a.json:
                with open(a.json, "w", encoding="utf-8") as f:
                    json.dump(results, f, indent=1)
            return code
        moved = []
        for r in results:
            if a.only is not None and r["repo"] not in a.only:
                continue
            if r.get("newest_in_range") and r.get("newest_in_range_sha") and r["newest_in_range"] != r.get("version"):
                if move_lock(a.program, r["repo"], r["lock"], r["newest_in_range"], r["newest_in_range_sha"]):
                    moved.append(f"{r['repo']} {r.get('version') or r.get('locked')} -> {r['newest_in_range']}")
        emit("### Locks moved inside their ranges\n\n" + ("\n".join(f"- {m}" for m in moved) or "- none") + "\n")
        return 0
    if a.cmd == "release-ancestor":
        try:
            comparison = json.load(sys.stdin)
        except (ValueError, OSError):
            return 1
        return 0 if release_is_ancestor(comparison, a.from_rev, a.to_rev) else 1
    changes, missing = known_changes(a.library, a.from_rev, a.to_rev)
    if a.cmd == "diff":
        breaking = [c for c in changes if c.breaking]
        lines = [f"### Interface specs, {a.from_rev} -> {a.to_rev}", ""]
        lines += [f"- {'BREAKING ' if c.breaking else ''}{c.what} ({c.spec})" for c in changes] or ["No change."]
        emit("\n".join(lines) + "\n")
        return 1 if a.fail_on_breaking and breaking else 0
    if not spec_files(a.library, a.to_rev):
        title = a.title or f"{a.from_rev} -> {a.to_rev}"
        emit(f"### {title}\n\nCan't tell: this version publishes no interface spec yet, so there is nothing to compare.\n")
        print(f"::warning::Can't tell: {a.to_rev} publishes no interface spec", file=sys.stderr)
        return 0
    findings = judge(changes, load_sources(a.sources, a.exclude))
    emit(report(a.title or f"{a.from_rev} -> {a.to_rev}", findings, os.getcwd(), missing))
    for f in missing:
        print(f"::warning::Can't tell for the {f}: {a.from_rev} predates it", file=sys.stderr)
    return 1 if any(f.level == "breaks" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
