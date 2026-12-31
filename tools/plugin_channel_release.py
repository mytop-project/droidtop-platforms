#!/usr/bin/env python3
"""Immutable signed plug-in channel publication metadata. No network writes."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

CHANNELS = frozenset({"unstable", "testing", "stable"})
SHA = re.compile(r"[0-9a-f]{40}\Z")
SUFFIX = re.compile(r"(?:-[a-z0-9][a-z0-9-]{0,47})?\Z")


def exact_sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("an exact lowercase 40-character commit SHA is required")
    return value


def immutable_tag(channel, commit, suffix=""):
    if channel not in CHANNELS:
        raise ValueError("not a canonical release branch")
    if not isinstance(suffix, str) or not SUFFIX.fullmatch(suffix):
        raise ValueError("invalid plugin tag suffix")
    return f"plugin-{channel}{suffix}.{exact_sha(commit)}"


def validate_pin(pin, channel):
    if not isinstance(pin, dict) or pin.get("line") != channel or channel not in CHANNELS:
        raise ValueError("the composition line must match the canonical channel")
    exact_sha(pin.get("pluginCore"))
    upstream = pin.get("upstream")
    if upstream is not None:
        exact_sha(upstream)
        if not isinstance(pin.get("upstreamVersion"), str) or not pin["upstreamVersion"]:
            raise ValueError("upstream release version must be pinned")
    elif "upstream" not in pin:
        raise ValueError("composition must explicitly declare upstream or null")
    return pin


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def verify_source(channel, commit, tool, core, host_ref):
    immutable_tag(channel, commit)
    exact_sha(host_ref)
    if git("rev-parse", f"{commit}^{{commit}}") != commit:
        raise ValueError("release commit unavailable")
    pins = []
    for name in ("plugin-line/line.json", "enginehost/line.json"):
        result = subprocess.run(["git", "show", f"{commit}:{name}"], capture_output=True, text=True)
        if result.returncode == 0:
            pins.append(json.loads(result.stdout))
    if len(pins) != 1:
        raise ValueError("exactly one composition pin is required")
    pin = validate_pin(pins[0], channel)
    core_tip = exact_sha(git("rev-parse", f"{core}^{{commit}}"))
    if subprocess.run(["git", "merge-base", "--is-ancestor", pin["pluginCore"], core_tip]).returncode:
        raise ValueError("pinned plug-in core is not an ancestor of canonical develop")
    declarations = []
    for root in ("plugin-line", "enginehost"):
        path = f'{pin["pluginCore"]}:{root}/lines/{channel}/line.json'
        result = subprocess.run(["git", "show", path], capture_output=True, text=True)
        if result.returncode == 0:
            declarations.append(json.loads(result.stdout))
    if len(declarations) != 1 or not isinstance(declarations[0], dict):
        raise ValueError("the pinned core must explicitly declare this canonical line")
    declaration = declarations[0]
    if "upstream" not in declaration:
        raise ValueError("line upstream declaration is missing")
    upstream = declaration["upstream"]
    if isinstance(upstream, dict):
        upstream = exact_sha(upstream.get("commit"))
    elif upstream is not None:
        raise ValueError("invalid declared upstream")
    if upstream != pin["upstream"] or declaration.get("version") != pin.get("upstreamVersion"):
        raise ValueError("composition does not match the exact declared upstream and version")
    # Use the existing authoritative composer; it checks declaration, upstream,
    # pinned core ancestry and exact tree, not merely the presence of a manifest.
    subprocess.run([sys.executable, str(tool), "check", "--line", commit,
                    "--core", core, "--fetch", "origin"], check=True)
    return {"channel": channel, "commit": commit, "hostCommit": host_ref, "developCommit": core_tip, "composition": pin}


def native_verify_signature(manifest_bytes, jws, manifest):
    # Reuse the exact trust-root and verifier that the native catalog uses.
    generator = Path(__file__).resolve().parent.parent / "generator"
    sys.path.insert(0, str(generator))
    import droidtop_plugins_index as catalog
    root_spki, _ = catalog.load_root()
    names = catalog.signed_plugin_ids("channel bundle", manifest_bytes, jws.decode("ascii"), root_spki)
    plugin_id = manifest["id"]
    if manifest.get("origin") != catalog.ORIGIN or plugin_id != plugin_id.lower() or not plugin_id.startswith(catalog.ORIGIN + "."):
        raise ValueError("invalid plug-in origin or identifier")
    if names and not catalog.covers(names, plugin_id):
        raise ValueError("signing certificate does not authorize the plug-in identifier")


def signed_metadata(directory, proof, channel, commit, suffix="", *, verify_signature=native_verify_signature):
    tag = immutable_tag(channel, commit, suffix)
    if not isinstance(proof, dict) or proof.get("channel") != channel or proof.get("commit") != commit:
        raise ValueError("composition proof is not for this exact source")
    exact_sha(proof.get("hostCommit"))
    exact_sha(proof.get("developCommit"))
    validate_pin(proof.get("composition"), channel)
    bundles = list(directory.glob("*.droidplugin.tar.xz"))
    if len(bundles) != 1 or not bundles[0].is_file() or bundles[0].is_symlink():
        raise ValueError("exactly one regular signed plug-in bundle is required")
    bundle = bundles[0]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.droidplugin\.tar\.xz", bundle.name):
        raise ValueError("invalid bundle name")
    with tarfile.open(bundle, "r:xz") as archive:
        wanted = {}
        for member in archive:
            if member.name in {"manifest.json", "manifest.jws"}:
                if member.name in wanted or not member.isfile() or not (0 < member.size <= 1024 * 1024):
                    raise ValueError("missing, ambiguous or invalid signed manifest")
                wanted[member.name] = archive.extractfile(member).read()
    if set(wanted) != {"manifest.json", "manifest.jws"}:
        raise ValueError("the build did not produce the native signed manifest")
    manifest = json.loads(wanted["manifest.json"])
    if not isinstance(manifest, dict) or not all(isinstance(manifest.get(k), str) and manifest[k].strip() for k in ("id", "version")):
        raise ValueError("invalid signed plug-in manifest identity/version")
    verify_signature(wanted["manifest.json"], wanted["manifest.jws"], manifest)
    with bundle.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    info = {**proof, "tag": tag, "pluginId": manifest["id"], "version": manifest["version"],
            "asset": bundle.name, "sha256": digest, "prerelease": channel != "stable"}
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify-source")
    verify.add_argument("channel"); verify.add_argument("commit"); verify.add_argument("host_ref")
    verify.add_argument("--tool", required=True, type=Path); verify.add_argument("--core", default="origin/develop")
    verify.add_argument("--output", type=Path, required=True)
    plan = commands.add_parser("release-info")
    plan.add_argument("channel"); plan.add_argument("commit"); plan.add_argument("--suffix", default="")
    plan.add_argument("--directory", required=True, type=Path); plan.add_argument("--proof", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "verify-source":
        proof = verify_source(args.channel, args.commit, args.tool, args.core, args.host_ref)
        args.output.write_text(json.dumps(proof, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    else:
        info = signed_metadata(args.directory, json.loads(args.proof.read_text()), args.channel, args.commit, args.suffix)
        (args.directory / "release-info.json").write_text(json.dumps(info, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        (args.directory / "SHA256SUMS").write_text(f'{info["sha256"]}  {info["asset"]}\n', encoding="utf-8")
        print(info["tag"])


if __name__ == "__main__":
    main()
