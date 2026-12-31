#!/usr/bin/env bash
set -euo pipefail
lane=${1:?release lane required}
commit=${2:?commit required}
out=${3:?output directory required}
case "$lane" in unstable|testing|stable) ;; *) echo 'Invalid release lane' >&2; exit 1;; esac
test "$(git rev-parse HEAD)" = "$commit"
[[ "$commit" =~ ^[a-f0-9]{40}$ ]]
mkdir -p "$out"
name="${lane}-${commit}.tar.gz"
git archive --format=tar --prefix=source/ "$commit" | gzip -n > "$out/$name"
(cd "$out" && sha256sum "$name" > SHA256SUMS)
printf '{"channel":"%s","commit":"%s","asset":"%s"}\n' "$lane" "$commit" "$name" > "$out/release-info.json"
