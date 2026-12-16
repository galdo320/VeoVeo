#!/bin/sh
# Container Manager owns the project. Its startup worker runs before "start".
PATH=/usr/syno/bin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH
case "${1:-}" in
    prestart|prestop|stop) exit 0 ;;
    start|status) ;;
    *) exit 1 ;;
esac
settings="${SYNOPKG_PKGDEST:?}/project/deploy/settings"
address=$(sed -n 's/^VV_DSM_HOST=//p' "$settings") || exit 3
instance=$(sed -n 's/^VV_DSM_INSTANCE=//p' "$settings") || exit 3
case "$address" in ''|*[!0-9.]*) exit 3 ;; esac
case "$instance" in ''|*[!0-9a-f]*) exit 3 ;; esac
[ "${#instance}" -eq 32 ] || exit 3
ready() {
    reply=$(curl -q --noproxy '*' -fsS --connect-timeout 1 --max-time 3 "http://$address:8099/.well-known/veoveo/$instance" 2>/dev/null) &&
        [ "$reply" = "ready-$instance" ]
}
# The HTTP listener can open before the last worker sends its first heartbeat.
# Never accept a different process or an unready login page on the same port.
limit=3
if [ "$1" = start ]; then limit=90; fi
deadline=$(( $(date +%s) + limit ))
tries=0
until ready; do
    tries=$((tries+1))
    [ "$tries" -lt "$limit" ] && [ "$(date +%s)" -lt "$deadline" ] || {
        [ "$1" = start ] || exit 3
        if [ -n "${SYNOPKG_TEMP_LOGFILE:-}" ]; then
            printf '%s\n' 'VeoVeo could not confirm all recorder services. Check the veoveo-nvr project logs in Container Manager.' > "$SYNOPKG_TEMP_LOGFILE"
        fi
        exit 1
    }
    sleep 1
done
exit 0
