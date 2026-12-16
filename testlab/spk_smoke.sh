#!/usr/bin/env bash
# Use only on a disposable GitHub-hosted Ubuntu runner after verifying the SPK.
set +x
set -euo pipefail
umask 077
if [[ $# != 1 || ! -f "$1" || -L "$1" || "$1" != *.spk ]]; then
    echo 'Usage: bash testlab/spk_smoke.sh /path/to/verified.spk' >&2
    exit 2
fi
exec python3 -IBu "$(dirname -- "$0")/spk_smoke.py" "$1"
