#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
out=${1:-bin/cloud}
mkdir -p "$out"
export GOOS=linux CGO_ENABLED=0
go tool mkcatalog -manifest cloud/addon.json
for arch in arm arm64
do
    GOARCH=$arch GOARM=7 go build -trimpath -buildvcs=false -ldflags="-s -w" -o "$out/cloud-club-$arch" ./cloud
done
cp cloud/addon.json "$out/"
(cd "$out" && sha256sum cloud-club-arm cloud-club-arm64 addon.json > SHA256SUMS)
