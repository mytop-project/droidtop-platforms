#!/usr/bin/env python3
"""rust-public-api: write or check the public API listing a Rust library publishes for each of its crates.

A listing is what cargo-public-api prints for the crate (all features, -ss: without blanket and auto-trait impls),
checked in as <crate dir>/api/<lib name>.public-api.txt. It is the crate's spec: tools/library_specs.py compares two
revisions of it to tell a program whether moving to a release breaks it, with no build on the program's side.

  write  [--package NAME ...]   regenerate the listings (run this after changing a crate's public API)
  check  [--package NAME ...]   fail when a checked-in listing is not what the crate's code says (CI)

With no --package, every library crate in the workspace that is not marked publish = false gets one. The toolchain
must be the pinned nightly below, so the listing does not change with the nightly of the day. cargo-public-api always
runs the toolchain named "nightly", so make that name the pinned one:

  rustup toolchain install nightly-2026-12-11 --profile minimal
  rustup toolchain link nightly "$(rustc +nightly-2026-12-11 --print sysroot)"   # where no other nightly is installed

and put cargo-public-api on PATH (cargo install --locked cargo-public-api@0.53.0).
"""
import argparse
import difflib
import json
import os
import subprocess
import sys

NIGHTLY = "nightly-2026-12-11"
NIGHTLY_COMMIT_DATE = "2026-12-10"  # what `rustc +nightly -V` prints for it
SUFFIX = ".public-api.txt"


def crates(packages):
    meta = json.loads(subprocess.run(["cargo", "metadata", "--no-deps", "--format-version", "1"], check=True,
                                     capture_output=True, text=True).stdout)
    out = []
    for p in meta["packages"]:
        if packages and p["name"] not in packages:
            continue
        if not packages and p.get("publish") == []:
            continue
        lib = next((t for t in p["targets"] if set(t["kind"]) & {"lib", "rlib"}), None)
        if lib:
            out.append((p["name"], lib["name"], os.path.dirname(p["manifest_path"])))
    missing = set(packages) - {c[0] for c in out}
    if missing:
        sys.exit(f"no library crate named {', '.join(sorted(missing))} in this workspace")
    return out


def listing(package):
    cmd = ["cargo", "public-api", "-p", package, "-ss", "--all-features", "--color", "never"]
    run = subprocess.run(cmd, capture_output=True, text=True)
    if run.returncode != 0:
        sys.stderr.write(run.stderr)
        sys.exit(f"cargo public-api failed for {package}")
    return run.stdout if run.stdout.endswith("\n") else run.stdout + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=["write", "check"])
    p.add_argument("--package", nargs="*", default=[])
    a = p.parse_args(argv)
    version = subprocess.run(["rustc", "+nightly", "-V"], capture_output=True, text=True).stdout.strip()
    if NIGHTLY_COMMIT_DATE not in version:
        sys.exit(f"the toolchain named nightly is {version or 'missing'}, not {NIGHTLY}; see this file's header")
    stale = []
    for package, lib, folder in crates(a.package):
        path = os.path.join(folder, "api", lib + SUFFIX)
        text = listing(package)
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        rel = os.path.relpath(path)
        if a.mode == "write":
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            print(f"{'unchanged' if old == text else 'wrote'} {rel} ({text.count(chr(10))} items)")
        elif old != text:
            stale.append(rel)
            sys.stdout.writelines(difflib.unified_diff((old or "").splitlines(True), text.splitlines(True),
                                                       f"{rel} (checked in)", f"{rel} (from the code)"))
        else:
            print(f"{rel}: current")
    if stale:
        print(f"\nThe public API listing is not current for: {', '.join(stale)}.\n"
              "Run python3 <droidtop-platforms>/tools/rust_public_api.py write and commit the result. A removed or changed"
              " line is a breaking change: the version must say so.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
