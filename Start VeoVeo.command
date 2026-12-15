#!/bin/bash
# Double-click in Finder. All persistent files belong to the Compose project.
set -eu
set -o pipefail
PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:$HOME/.docker/bin:/Applications/Docker.app/Contents/Resources/bin"
export PATH
fail() {
    printf '\nVeoVeo could not start.\n%s\n\nSee START-HERE.md or docs/DESKTOP.md for help.\n' "$1" >&2
    if [ -t 0 ]; then printf 'Press Return to close. '; read -r key || :; fi
    exit 1
}
compose() { docker compose -p veoveo -f compose.yaml "$@"; }
CDPATH='' cd -P "$(dirname "$0")" || fail 'Open the launcher from the extracted VeoVeo folder.'
[ -f compose.yaml ] || fail 'Extract the complete VeoVeo download first. Keep the launcher beside compose.yaml.'
printf '\n  VeoVeo  /  Desktop\n\nChecking Docker Desktop...\n'
command -v docker >/dev/null 2>&1 || fail 'Install Docker Desktop for Mac from https://docs.docker.com/desktop/setup/install/mac-install/ and open it first.'
docker compose version >/dev/null 2>&1 || fail 'Update Docker Desktop to a version with Docker Compose V2.'
engine=${DOCKER_HOST:-}
if [ -z "$engine" ] || [ -n "${DOCKER_CONTEXT:-}" ]; then
    engine=$(docker context inspect --format '{{.Endpoints.docker.Host}}') || fail 'Select the local Docker Desktop context.'
fi
case "$engine" in unix://*) ;; *) fail 'Select the local Docker Desktop context. Remote engines are unsupported.' ;; esac
os=$(docker info --format '{{.OSType}}' 2>/dev/null) || fail 'Open Docker Desktop, wait for the engine to start and double-click again.'
[ "$os" = linux ] || fail 'Use Docker Desktop with Linux containers.'
compose config --quiet || fail 'Check compose.yaml and any local .env settings.'
# Let Compose resolve environment precedence. Never source or print .env.
cfg=$(compose config --environment | awk '/^(VEOVEO_PORT|VEOVEO_BIND|VEO_LAN_IP|VEO_LAN_CIDR)=/{print}') ||
    fail 'Update Docker Desktop and check your Compose configuration.'
value() { printf '%s\n' "$cfg" | awk -v key="$1" -F= '$1==key {print substr($0,length(key)+2)}'; }
port=$(value VEOVEO_PORT)
port=${port:-8099}
case "$port" in 0*|*[!0-9]*|??????*) fail 'Set VEOVEO_PORT to a number from 1 to 65535.' ;; esac
[ "$port" -le 65535 ] || fail 'Set VEOVEO_PORT to a number from 1 to 65535.'
for name in VEOVEO_BIND VEO_LAN_IP; do
    case "$(value "$name")" in ''|127.0.0.1) ;; *) fail 'Desktop mode uses loopback. Manage a network installation with its original Compose settings.' ;; esac
done
case "$(value VEO_LAN_CIDR)" in ''|loopback) ;; *) fail 'Use the original network deployment for LAN access.' ;; esac
url="http://127.0.0.1:$port/"
project=$(docker ps -aq --filter label=com.docker.compose.project=veoveo) || fail 'Could not check existing installations in Docker Desktop.'
for id in $project; do
    owner=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$id") || fail 'Could not verify the installation folder.'
    [ "$owner" -ef . ] || fail 'Another folder owns this VeoVeo installation. Start it from the original folder.'
done
page() { curl -q --noproxy '*' --max-time 2 --silent "$url"; }
if [ -n "$project" ]; then
    printf 'Opening your existing recorder...\n'
    compose start || fail 'Docker could not resume the recorder. Check its containers and desktop port settings.'
else
    volumes=$(docker volume ls -q --filter label=com.docker.compose.project=veoveo) || fail 'Cannot check for existing VeoVeo data.'
    [ -z "$volumes" ] || fail 'Existing VeoVeo volumes found without their containers. Check the original installation before continuing.'
    if page >/dev/null; then fail "The web port $port is already in use. Check Docker Desktop or choose a free VEOVEO_PORT."; fi
    printf 'Preparing VeoVeo. The first build can take several minutes.\n'
    docker compose -p veoveo -f compose.yaml up -d --build || fail 'Check the Docker Desktop messages above, available disk space, shared folder access and ports for web and UDP 8189.'
fi
printf 'Waiting for the local web interface...\n'
tries=60
while :; do
    if [ "$(compose port web 8099 2>/dev/null)" = "127.0.0.1:$port" ] &&
        page | grep -F '<title>VeoVeo</title>' >/dev/null; then break; fi
    tries=$((tries-1))
    [ "$tries" -gt 0 ] || fail 'The web interface is not ready. Check the web logs in Docker Desktop and confirm the original port before trying again.'
    sleep 1
done
printf '\nVeoVeo is ready at %s\n' "$url"
if [ -f setup/VeoVeo-Setup.txt ]; then
    printf 'Use the one-time code in setup/VeoVeo-Setup.txt for first sign-in.\nKeep it private. Finder will select the file.\n'
    open -R "$PWD/setup/VeoVeo-Setup.txt" || printf 'Open the setup folder in Finder.\n'
fi
open "$url" || printf 'Open the address above in your browser.\n'
printf 'You can close this window. Leave Docker Desktop running.\n'
