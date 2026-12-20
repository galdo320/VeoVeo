#!/bin/sh
# Reproduce the shipped, offline verifier from the reviewed trust snapshot.
set -eu
if [ "$#" != 1 ] || [ ! -d "$1" ]; then
    echo 'Usage: sh tsverify/build.sh /existing/output/directory' >&2
    exit 2
fi
output=$(cd "$1" && pwd)
cd "$(dirname "$0")"
export GOENV=off GOTOOLCHAIN=local GOFLAGS="" GOOS=linux GOARCH=amd64 GOAMD64=v1 CGO_ENABLED=0
[ "$(go env GOVERSION)" = go1.27.5 ] || { echo 'Use Go 1.27.5.' >&2; exit 1; }
go mod verify
tmp=$(mktemp -d)
trap 'rm -f "$tmp/tsverify"; rmdir "$tmp"' EXIT
go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -buildid=" -o "$tmp/tsverify" .
unset GOOS GOARCH
python3 -IB licenses.py "$tmp/tsverify" "$output/VeoVeo-TSVerify-Notices.txt"
go run -mod=readonly -trimpath -buildvcs=false ../remote/cmd/pack/main.go "$tmp/tsverify" "$output/VeoVeo-TSVerify-0.8.19-linux-amd64.gz"
