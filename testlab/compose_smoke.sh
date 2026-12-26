#!/usr/bin/env bash
# Only for fresh, GitHub-hosted Ubuntu runners. Run with bash testlab/compose_smoke.sh.
set +x
set -euo pipefail
umask 077

if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_OS:-} != Linux ||
      ${VEO_CI_RUNNER:-${RUNNER_ENVIRONMENT:-}} != github-hosted ||
      ${RUNNER_TEMP:-} != /* || ! -d ${RUNNER_TEMP:-} ]] || ! grep -qx 'ID=ubuntu' /etc/os-release; then
    echo 'This smoke test requires a fresh GitHub-hosted Ubuntu runner.' >&2
    exit 2
fi

# Never use a remote daemon, an existing installation directory or a checkout .env.
unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES
export DOCKER_HOST=unix:///var/run/docker.sock
export VEOVEO_BIND=127.0.0.1 VEOVEO_PORT=8099 VEO_LAN_IP=127.0.0.1 VEO_LAN_CIDR=loopback VEOVEO_TZ=Etc/UTC
root=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
work=$(mktemp -d -- "$RUNNER_TEMP/veoveo-smoke-XXXXXXXXXXXX")
project=${work##*/}
project=${project,,}
readonly root work project
started=0

compose() {
    docker compose --project-name "$project" --project-directory "$work" \
        --file "$work/compose.yaml" --env-file "$work/environment" "$@"
}

cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if (( started )); then
        compose down --volumes --timeout 20 || status=1
    fi
    if [[ $work == "$RUNNER_TEMP"/veoveo-smoke-???????????? ]]; then
        rm -rf -- "$work" || status=1
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir "$work"/{setup,recordings,deploy}
# The runner removes the disposable tree. Keep the test directories owned
# by the runner even when the writer in the fresh image runs as root.
mkdir -p "$work/recordings/.thumbs/preview-test"
: > "$work/environment"
cp -- "$root"/{compose.yaml,Dockerfile,.dockerignore} "$work/"
cp -R -- "$root"/{web,nvr} "$work/"
cp -- "$root"/deploy/{lan_proxy.py,mediamtx.yml} "$work/deploy/"
chmod 644 "$work"/deploy/{lan_proxy.py,mediamtx.yml}
cd "$work"
docker compose version
compose config --quiet
compose config --format json | python3 -IB -c '
import json, pathlib, sys
cfg = json.load(sys.stdin)
project, root = sys.argv[1], pathlib.Path.cwd()
assert cfg["name"] == project
assert set(cfg["services"]) == {"web","recorder","motion","storage","discovery","updater","localmedia","realtime"}
for section in ("networks", "volumes"):
    for resource in cfg[section].values():
        assert not resource.get("external") and resource["name"].startswith(project+"_")
for service in cfg["services"].values():
    assert "container_name" not in service
    for mount in service.get("volumes", []):
        if mount["type"] == "bind":
            assert pathlib.Path(mount["source"]).resolve().is_relative_to(root)
    assert all(item.get("host_ip") == "127.0.0.1" for item in service.get("ports", []))
' "$project"
started=1
compose up -d --build --wait --wait-timeout 150

# Confirm that all six containers use the same built image, even on a clean host.
runtime=$(docker inspect --format '{{.Image}}' "$(compose ps -q web)")
for worker in recorder motion storage discovery updater; do
    [[ $(docker inspect --format '{{.Image}}' "$(compose ps -q "$worker")") == "$runtime" ]]
done
echo 'All six app services share one runtime image.'

# The coordinator only reports ready when web, recorder, storage, motion and
# discovery have all sent recent healthy heartbeats for the current release.
deadline=$((SECONDS+90))
until compose exec -T web python3 -B -m nvr.update_client --all-ready >/dev/null 2>&1; do
    if (( SECONDS >= deadline )); then
        echo 'The five workers did not become ready.' >&2
        compose ps --services --status running
        exit 1
    fi
    sleep 2
done
echo 'All five workers are ready.'

# Visit the published HTTP port from the host. Send one STUN binding request
# to the published media port, then check that the relay created a peer socket.
python3 -IB - <<'PY'
from http.client import HTTPConnection
import os, socket, struct

host = '127.0.0.1'
http = HTTPConnection(host, 8099, timeout=4)
http.request('GET', '/')
page = http.getresponse()
assert page.status == 200 and b'<title>VeoVeo</title>' in page.read()
http.close()
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.sendto(struct.pack('!HHI12s', 1, 0, 0x2112A442, os.urandom(12)), (host, 8189))
PY

# Keep the one-time code, generated password and session inside the disposable
# container. No runtime logs, environment dumps or response bodies go to CI.
compose exec -T web python3 -IB - <<'PY'
from http.client import HTTPConnection
from pathlib import Path
import json, re, secrets, socket, stat, time

host = '127.0.0.1'
def request(path, payload=None, cookie='', expected=200):
    conn = HTTPConnection(host, 8099, timeout=5)
    try:
        conn.request('POST' if payload else 'GET', path, json.dumps(payload) if payload else None,
                     {'Content-Type':'application/json', 'Cookie':cookie})
        res = conn.getresponse()
        assert res.status == expected, f'Unexpected HTTP {res.status} on {path}'
        return json.loads(res.read()), res.getheader('Set-Cookie', '').split(';')[0]
    finally:
        conn.close()

setup = Path('/setup/VeoVeo-Setup.txt')
assert setup.is_file() and not setup.is_symlink() and stat.S_IMODE(setup.stat().st_mode)==0o600
assert request('/api/state', expected=401)[0].get('setup_required')
code, password = setup.read_text().strip(), secrets.token_urlsafe(24)
assert re.fullmatch(r'[A-Za-z0-9_-]{32}', code)
user, cookie = request('/api/setup', {'code':code, 'password':password, 'confirm':password})
assert user['user']=='admin' and cookie and not setup.exists()
state = request('/api/state', cookie=cookie)[0]
updates = request('/api/updates', cookie=cookie)[0]
assert state['webrtc'] and not state['cameras'] and state['storage']['available']
assert updates['ready'] and updates['current']==state['version']
print('First-run setup, authenticated web state and release readiness passed.')

path = '/veo_'+'0'*24
with socket.create_connection((host,18554), timeout=4) as rtsp:
    rtsp.sendall(f'OPTIONS rtsp://{host}:18554{path} RTSP/1.0\r\nCSeq: 1\r\n\r\n'.encode())
    with rtsp.makefile('rb') as response:
        assert response.readline().startswith(b'RTSP/1.0 200 ')
whep = HTTPConnection(host, 18889, timeout=4)
whep.request('OPTIONS', path+'/whep', headers={'Origin':'http://127.0.0.1:8099',
                                             'Access-Control-Request-Method':'POST'})
assert whep.getresponse().status in (200, 204)
whep.close()

# /proc/net/udp describes the shared web, realtime and localmedia namespace.
# An ephemeral connected socket to MediaMTX confirms the published packet
# traversed the actual mapping and source filter, even before any ICE session.
for attempt in range(30):
    rows = [line.split() for line in Path('/proc/net/udp').read_text().splitlines()[1:]]
    local = {row[1] for row in rows}
    media = f'0100007F:{8189:04X}'
    if media in local and f'00000000:{18189:04X}' in local and any(row[2]==media for row in rows):
        break
    time.sleep(.2)
else:
    raise SystemExit('Expected MediaMTX listener and forwarded UDP peer were not ready.')
print('RTSP, WHEP and the published UDP path to the local media listener passed.')
PY

for role in motion web; do
    compose exec -T -e VEO_DISPOSABLE=preview "$role" python3 -B - "$role" < "$root/testlab/preview_bridge.py"
done
