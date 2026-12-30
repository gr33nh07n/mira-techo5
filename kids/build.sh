#!/bin/sh
# Keep release files and any local addresses apart from the source tree.
set -eu
umask 077
cd "$(dirname "$0")/.."
out=${1:-bin/kids}
case "${MIRA_PUBLIC_KEY:-}" in *[!0-9a-f]*|'') echo "Supply the paired public key" >&2; exit 1;; esac
[ "${#MIRA_PUBLIC_KEY}" = 64 ] || exit 1
mkdir -p "$out"
export GOOS=linux CGO_ENABLED=0
go tool mkcatalog -manifest kids/addon.json
for arch in arm arm64
do
    GOARCH=$arch GOARM=7 go build -trimpath -buildvcs=false -ldflags="-s -w -X main.publicHex=$MIRA_PUBLIC_KEY" -o "$out/mira-kids-$arch" ./kids
done
cp kids/addon.json "$out/"
(cd "$out" && sha256sum mira-kids-arm mira-kids-arm64 addon.json > SHA256SUMS)
