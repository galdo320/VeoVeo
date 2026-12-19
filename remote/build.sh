#!/bin/sh
# Build from this module with the exact Go toolchain and checksummed modules.
set -eu
if [ "$#" != 1 ] || [ ! -d "$1" ]; then
    echo 'Usage: sh build.sh /existing/output/directory' >&2
    exit 2
fi
output=$(cd "$1" && pwd)
cd "$(dirname "$0")"
export GOENV=off GOTOOLCHAIN=local GOFLAGS="" GOOS=linux GOARCH=amd64 GOAMD64=v1 CGO_ENABLED=0
[ "$(go env GOVERSION)" = go1.27.5 ] || { echo 'Use Go 1.27.5.' >&2; exit 1; }
# The node only needs its two tailnet listeners. Exclude log uploads, host port
# mapping, subnet routing, exit nodes, file sharing and administration features.
tags=ts_omit_logtail,ts_omit_portmapper,ts_omit_portlist,ts_omit_advertiseexitnode,ts_omit_advertiseroutes,ts_omit_clientupdate,ts_omit_drive,ts_omit_relayserver,ts_omit_serve,ts_omit_ssh,ts_omit_taildrop,ts_omit_useexitnode,ts_omit_webclient,ts_omit_peerapiserver,ts_omit_peerapiclient,ts_omit_netlog,ts_omit_oauthkey,ts_omit_identityfederation,ts_omit_useproxy,ts_omit_useroutes,ts_omit_wakeonlan
go mod verify
tmp=$(mktemp -d)
trap 'rm -f "$tmp/veoveo"; rmdir "$tmp"' EXIT
go build -mod=readonly -trimpath -buildvcs=false -tags="$tags" -ldflags="-s -w -buildid=" -o "$tmp/veoveo" .
# Use the Go standard library for deterministic compression on macOS and Linux.
unset GOOS GOARCH
asset=VeoVeo-Tailscale-0.8.17-linux-amd64.gz
# The component release workflow names its artifact after the linked module.
# notices.py checks the actual version before using it as a filename.
python3 notices.py "$tmp/veoveo" "$output/VeoVeo-Tailscale-Notices.txt" "${TSNET_VERSION:-}"
if [ -n "${TSNET_VERSION:-}" ]; then
    asset="VeoVeo-Tailscale-$TSNET_VERSION-linux-amd64.gz"
fi
go run -mod=readonly -trimpath -buildvcs=false ./cmd/pack "$tmp/veoveo" "$output/$asset"
