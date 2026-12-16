#!/bin/sh
# Package Center can supply a specific address on a multi-LAN NAS. Never trust form input as a file path,
# a command, an environment file, or a network mask.
set +x
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077
fail() {
    if [ -n "${SYNOPKG_TEMP_LOGFILE:-}" ]; then
        printf '%s\n' "$1" > "$SYNOPKG_TEMP_LOGFILE"
    fi
    printf '%s\n' "$1" >&2
    exit 1
}
# The password comes from the DSM password widget. Keep it out of command
# arguments, helper environments, logs, project variables and the NAS share.
new_user=${wizard_veoveo_user:-}
new_password=${wizard_veoveo_password:-}
repeat_password=${wizard_veoveo_confirm:-}
unset wizard_veoveo_password wizard_veoveo_confirm wizard_veoveo_user
resume='@RESUME@'
if [ "${SYNOPKG_PKG_STATUS:-}" = INSTALL ] && [ "$resume" != yes ]; then
    case "$new_user" in ''|[!a-zA-Z0-9]*|*[!a-zA-Z0-9_.-]*) fail 'Choose a valid VeoVeo username.' ;; esac
    [ "${#new_user}" -ge 3 ] && [ "${#new_user}" -le 32 ] || fail 'Choose a username of 3 to 32 characters.'
    [ "$new_password" = "$repeat_password" ] || fail 'The VeoVeo passwords do not match.'
    case "$new_password" in *[[:cntrl:]]*|' '*|*' ') fail 'Use a password without control characters or leading or trailing spaces.' ;; esac
    [ "${#new_password}" -ge 12 ] && [ "${#new_password}" -le 512 ] || fail 'Use at least 12 characters for the VeoVeo password.'
    # Generate a fresh salt with the system OpenSSL. Check for PBKDF2 support
    # in preinst too, before DSM prepares the project. Never persist the IV.
    kdf=$(printf '%s\n' "$new_password" | openssl enc -aes-256-cbc -md sha256 -salt -pbkdf2 -iter 600000 -P -pass stdin 2>/dev/null) ||
        fail 'The DSM OpenSSL installation needs PBKDF2 support.'
    salt=$(printf '%s\n' "$kdf" | awk -F= '/^salt[ ]*=/{print $2}')
    verifier=$(printf '%s\n' "$kdf" | awk -F= '/^key[ ]*=/{print $2}')
    unset kdf
    case "$salt$verifier" in *[!a-fA-F0-9]*) fail 'Could not prepare the VeoVeo account.' ;; esac
    [ "${#salt}" = 16 ] || [ "${#salt}" = 32 ] || fail 'Invalid salt length.'
    [ "${#verifier}" = 64 ] || fail 'Invalid verifier length.'
fi
unset new_password repeat_password
account=${SYNOPKG_USERNAME:-}
case "$account" in ''|-*) fail 'Install from Package Center with your DSM account.' ;; esac
owner=$(id -u "$account") || fail 'The DSM installer account is unavailable.'
case "$owner" in ''|*[!0-9]*) fail 'The DSM installer account is invalid.' ;; esac
[ "$owner" -ge 1024 ] && [ "$owner" -lt 65534 ] || fail 'Use a local DSM administrator account.'
# Container Manager checks bind sources at startup. Keep these mounts under
# the persistent DSM package directory, independently of the volume number.
storage=/var/packages/VeoVeoNVR/var/recorder
check_storage() {
    # DSM can retain application data after an uninstall. Never adopt files
    # left in the package root by pre-release installers or follow links.
    if [ -L "$storage" ] || { [ -e "$storage" ] && [ ! -d "$storage" ]; }; then
        fail 'Unexpected recorder storage path. Existing data was left in place.'
    fi
    for name in config recordings private updates control discovery; do
        path=$storage/$name
        if [ -L "$path" ] || { [ -e "$path" ] && [ ! -d "$path" ]; }; then
            fail 'Unexpected file or link in VeoVeo package storage. Existing data was left in place.'
        fi
        if [ "${SYNOPKG_PKG_STATUS:-}" = INSTALL ] && [ "$resume" != yes ] && [ -d "$path" ]; then
            # An earlier failed start can leave empty mount points.
            [ -r "$path" ] && [ -x "$path" ] && entries=$(ls -A "$path") && [ -z "$entries" ] ||
                fail 'This volume already contains VeoVeo data. Restore the original package to use it.'
        fi
    done
}
verify_recorder() {
    # The resume build never provisions an account or initializes an empty
    # volume. Check the files in place without reading the recovery value.
    for dir in config recordings private private/setup; do
        [ -d "$storage/$dir" ] && [ ! -L "$storage/$dir" ] ||
            fail 'No original recorder on this volume. Choose the volume used for VeoVeo.'
    done
    db=$storage/config/veoveo.db
    recovery=$storage/private/setup/VeoVeo-Recovery.txt
    [ -f "$db" ] && [ ! -L "$db" ] && [ -r "$db" ] && [ -w "$db" ] &&
        [ "$(head -c 15 "$db")" = 'SQLite format 3' ] ||
        fail 'The original recorder database is missing or unavailable. No new account was created.'
    [ -f "$recovery" ] && [ ! -L "$recovery" ] && [ -r "$recovery" ] &&
        [ "$(wc -c < "$recovery")" -eq 44 ] ||
        fail 'The original recovery file is unavailable. Keep the original recorder files.'
}
if [ "$resume" = yes ]; then
    check_storage
    # DSM may not expose the package var symlink until after preinst.
    if [ "@STAGE@" != preinst ] || [ -d "$storage" ]; then
        verify_recorder
    fi
fi
host=${wizard_veoveo_address:-}
case "$host" in *[!0-9.]*) fail 'Enter the active private IPv4 address of this NAS.' ;; esac
[ "${#host}" -le 15 ] || fail 'The NAS address is too long.'
preferred=
pinned=
handoff=$storage/.upgrade-lan
if [ "${SYNOPKG_PKG_STATUS:-}" = UPGRADE ] || [ "$resume" = yes ]; then
    check_storage
    current="${SYNOPKG_PKGDEST:?}/project/deploy/settings"
    # Only the package account can write here. No service mounts this parent.
    # DSM may replace the project directory between preupgrade and postinst.
    if [ -L "$handoff" ] || { [ -e "$handoff" ] && [ ! -f "$handoff" ]; }; then
        fail 'Unexpected upgrade file in VeoVeo storage.'
    fi
    if [ -f "$handoff" ]; then
        pinned=$(awk -v owner="$owner" '
            NR == 1 && NF == 4 && $1 == "VeoVeo-LAN" && $2 == owner &&
            $3 ~ /^[0-9.]+$/ && $4 ~ /^[0-9.]+\/[0-9]+$/ { line=$3 " " $4 }
            END { if (NR != 1 || line == "") exit 1; print line }
        ' "$handoff") || fail 'Check the existing VeoVeo network selection.'
    fi
    if [ "@STAGE@" = preupgrade ] && [ "$resume" != yes ]; then
        [ -d "$storage/config" ] && [ -d "$storage/recordings" ] && [ -d "$storage/private" ] ||
            fail 'This preview needs a fresh installation. It cannot migrate an earlier external recording folder.'
        # A retry must start from the actual installation, not a cancelled update.
        pinned=
        [ -f "$current" ] && [ ! -L "$current" ] || fail 'Cannot find the original VeoVeo network settings.'
    fi
    if [ -n "$pinned" ]; then
        preferred=$pinned
    elif [ -f "$current" ] && [ ! -L "$current" ]; then
        previous=$(sed -n 's/^VV_DSM_SETUP_UID=//p' "$current") || fail 'Cannot verify the owner of this installation.'
        [ "$previous" = "$owner" ] || fail 'Use the DSM account that installed this package. The recorder has not been changed.'
        preferred=$(awk -F= '
            /^VV_DSM_HOST=[0-9.]+$/ { ip=$2; hosts++ }
            /^VV_DSM_NETWORK=[0-9.]+\/[0-9]+$/ { net=$2; nets++ }
            END { if (hosts != 1 || nets != 1) exit 1; print ip, net }
        ' "$current") || fail 'Cannot read the original VeoVeo network settings.'
    elif [ -z "$host" ] && [ ! -d "$storage/config" ] && [ "$resume" != yes ]; then
        fail 'Cannot find the original VeoVeo installation.'
    fi
elif [ "${SYNOPKG_PKG_STATUS:-}" != INSTALL ]; then
    fail 'Unknown DSM package operation.'
fi
# Use only active, private LAN addresses reported locally. A stored address
# is a preference, never a source of network or prefix configuration.
selection=$(ip -o -4 addr show up scope global | awk -v selected="$host" -v preferred="$preferred" '
    $3 == "inet" && $2 ~ /^(ovs_)?(eth|bond|en|lan|wlan|eno|ens|enp[0-9]+s)[0-9]+([.][0-9]+)?(@[^ ]+)?$/ {
        if (split($4, addr, "/") != 2) next
        ip=addr[1]
        if (selected != "" && ip != selected) next
        if (split(ip, oct, "[.]") != 4) next
        for (k=1; k<=4; k++) {
            if (oct[k] !~ /^(0|[1-9][0-9]?[0-9]?)$/ || oct[k]+0 > 255) next
        }
        if (!(oct[1]==10 || (oct[1]==172 && oct[2]>=16 && oct[2]<=31) ||
                (oct[1]==192 && oct[2]==168))) next
        if (addr[2] !~ /^[0-9][0-9]$/) next
        bits=addr[2]+0
        if (bits < 16 || bits > 30) next
        size=2^(32-bits)
        number=(oct[3]+0)*256+oct[4]
        base=int(number/size)*size
        if (number == base || number == base+size-1) next
        line=sprintf("%s %d.%d.%d.%d/%d", ip, oct[1], oct[2], int(base/256), base%256, bits)
        found++
        if (line == preferred) matches++
    }
    END {
        if (selected == "" && matches == 1) print preferred
        else if (found == 1) print line
        else exit 1
    }
') || fail 'Enter one private NAS address from Control Panel > Network > Network Interface (/16 to /30).'
if [ -n "$pinned" ] && [ "$selection" != "$pinned" ]; then
    fail 'The selected LAN changed during the upgrade. Check the NAS address and try again.'
fi
host=${selection%% *}
network=${selection#* }
if [ "@STAGE@" = preupgrade ]; then
    saved=$(mktemp "$storage/.upgrade-lan.XXXXXXXX")
    printf 'VeoVeo-LAN %s %s %s\n' "$owner" "$host" "$network" > "$saved"
    mv -f "$saved" "$handoff"
fi
if [ "@STAGE@" = preinst ] && [ "${SYNOPKG_PKG_STATUS:-}" = INSTALL ]; then
    # Refuse to reuse a manually installed recorder or its storage. Never
    # prompt the user to shut down, move or delete a working installation.
    check_storage
    check_port() {
        table="/proc/net/$1"
        [ -r "$table" ] || fail 'Cannot check local port availability. Installation stopped.'
        set -- "$table" "$2" "$3"
        if [ -e "${table}6" ]; then set -- "$@" "${table}6"; fi
        awk -v suffix=":$2" -v tcp="$3" '
            toupper($2) ~ (suffix "$") && (!tcp || toupper($4) == "0A") { busy = 1 }
            END { if (busy) exit 1 }
        ' "$1" ${4:+"$4"}
    }
    check_port tcp 1FA3 1 || fail 'TCP 8099 is in use. Leave the existing service running and cancel this installation.'
    check_port udp 1FFD 0 || fail 'UDP 8189 is in use. Leave the existing service running and cancel this installation.'
fi
[ "@STAGE@" = postinst ] || exit 0
var=${SYNOPKG_PKGVAR:?}
base=${storage%/recorder}
[ -d "$var" ] && [ -d "$base" ] && [ "$(cd "$var" && pwd -P)" = "$(cd "$base" && pwd -P)" ] ||
    fail 'Cannot find the private VeoVeo storage on the selected package volume.'
check_storage
if [ ! -d "$storage" ]; then
    mkdir -m 0700 "$storage" || fail 'Could not initialize the recorder folder.'
fi
for name in config recordings private updates control discovery; do
    if [ ! -d "$storage/$name" ]; then
        mkdir -m 0700 "$storage/$name" || fail 'Could not prepare private VeoVeo storage.'
    fi
done
# DSM may already have created the containers. Publish non-secret settings to
# a directory mounted read-only at runtime. No Compose interpolation needed.
cd "${SYNOPKG_PKGDEST:?}/project"
if [ "$resume" = yes ]; then
    [ ! -e enrollment/admin ] && [ ! -L enrollment/admin ] ||
        fail 'An unfinished administrator setup is present. No changes were made to the account.'
elif [ "${SYNOPKG_PKG_STATUS:-}" = INSTALL ]; then
    [ -d enrollment ] && [ ! -L enrollment ] && [ ! -e enrollment/admin ] && [ ! -L enrollment/admin ] ||
        fail 'Unexpected account enrollment directory.'
    chmod 0700 enrollment
    tmp_account=$(mktemp ./enrollment/initial.XXXXXXXX)
    printf '%s\n%s\n%s\n' "$new_user" "$salt" "$verifier" > "$tmp_account"
    unset verifier salt
    chmod 0600 "$tmp_account"
    mv "$tmp_account" enrollment/admin
fi
cd deploy
for out in settings active.yml; do
    [ ! -L "$out" ] || fail 'Unexpected link in the package directory.'
done
instance=$(od -An -N16 -tx1 /dev/urandom | tr -d '[:space:]')
[ "${#instance}" -eq 32 ] || fail 'Could not create the installation ID.'
temp=$(mktemp ./settings.XXXXXXXX)
media=$(mktemp ./media.XXXXXXXX)
cat mediamtx.yml > "$media"
printf '\nwebrtcAdditionalHosts: ["%s"]\n' "$host" >> "$media"
printf 'VV_DSM_HOST=%s\nVV_DSM_NETWORK=%s\nVV_DSM_SETUP_UID=%s\nVV_DSM_INSTANCE=%s\n' \
    "$host" "$network" "$owner" "$instance" > "$temp"
chmod 0644 "$media" "$temp"
mv -f "$media" active.yml
mv -f "$temp" settings
if [ -n "$pinned" ]; then
    rm -f "$handoff"
fi
