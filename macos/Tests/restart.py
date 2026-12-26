"""Check the packaged production DVR with a temporary account and synthetic local RTSP only."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
from http.cookiejar import CookieJar
import json
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request


@contextmanager
def running(cmd, env):
    p = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield p
    finally:
        if p.poll() is None:
            p.terminate()
            p.wait(timeout=25)


def publish(root, tools, env, stack):
    # Reuse only the signed, loopback-only relay configuration and demo charts.
    resources = tools.parent / "Resources"
    text = (resources / "Service/relay.yml").read_text()
    with ExitStack() as ports:
        for original, kind in [(18554, socket.SOCK_STREAM), (18889, socket.SOCK_STREAM),
                               (8189, socket.SOCK_DGRAM)]:
            sock = ports.enter_context(socket.socket(socket.AF_INET, kind))
            sock.bind(("127.0.0.1", 0))
            number = sock.getsockname()[1]
            if original == 18554:
                rtsp = number
            text = text.replace(":" + str(original), ":" + str(number))
        relay = root / "test.yml"
        relay.write_text(text)
    server = stack.enter_context(running([tools / "mediamtx", relay], env))
    wait_for(server, lambda: ready(rtsp), 10)
    urls = {}
    for i in range(4):
        url = f"rtsp://127.0.0.1:{rtsp}/veo_{secrets.token_hex(12)}"
        urls["sample" + str(i)] = url
        stack.enter_context(running(
            [tools / "ffmpeg", "-nostdin", "-v", "error", "-re", "-stream_loop", "-1",
             "-i", resources / "Trial" / f"{i}.mp4", "-map", "0:v", "-map", "0:a",
             "-c", "copy", "-muxdelay", "0.01", "-rtsp_transport", "tcp", "-f", "rtsp", url], env))
    return urls


def ready(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def wait_for(process, check, seconds=30):
    deadline = time.monotonic() + seconds
    while process.poll() is None and time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.4)
    raise RuntimeError("Service stopped or timed out")


def client(port):
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    base = "http://127.0.0.1:" + str(port)

    def request(path, body=None, method=None, raw=False):
        req = Request(base + "/api/" + path, method=method,
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json", "Origin": base})
        with opener.open(req, timeout=30) as res:
            return res.read() if raw else json.load(res)

    return request


def recordings(api, cameras, instant):
    result = {}
    for cam in cameras:
        start = api(f"playback?cam={cam}&start={instant}")["start_ms"]
        if not start:
            return None
        video = api(f"playback.mp4?cam={cam}&start={start}", raw=True)
        assert len(video) > 10000 and video[4:8] == b"ftyp"
        result[cam] = hashlib.sha256(video).digest()
    return result


def test(root, tools, env, urls, cpus):
    home = root / "Prueba de cámaras" / "VeoVeo DVR"
    home.parent.mkdir(mode=0o700)
    runtime = home / "runtime.json"
    setup = home / "setup/VeoVeo-Setup.txt"
    entry = secrets.token_urlsafe(28)
    for phase, cpu in enumerate(cpus):
        cmd = ["/usr/bin/arch", "-" + cpu, tools / "VeoVeoCore", "--home", home]
        with running(cmd, env) as process:
            wait_for(process, runtime.exists)
            data = json.loads(runtime.read_text())
            assert data["owner"] == process.pid and data["setup"] == (phase == 0)
            assert home.stat().st_mode & 0o077 == 0
            api = client(data["port"])
            if phase == 0:
                assert api("setup", dict(code=setup.read_text().strip(),
                                         password=entry, confirm=entry))["ok"]
                assert not setup.exists()
                recovery = api("recovery-file", dict(password=entry), raw=True)
                assert recovery.strip() and api("state")["recovery_available"]
                assert api("settings", dict(retention_free_gb=18), "PATCH")["retention_free_gb"] == 18
                for name, url in urls.items():
                    added = api("cameras", dict(name=name, url_main=url, url_sub="", audio=True, extra=[]))
                    assert added["id"] == name
                with running(cmd, env) as duplicate:
                    assert duplicate.wait(timeout=15) != 0
                assert data == json.loads(runtime.read_text())
                print("OK single writer, private home and four camera registrations", flush=True)
            else:
                assert not setup.exists()
                assert api("login", dict(user="admin", password=entry))["ok"]
                assert api("recovery-file", dict(password=entry), raw=True) == recovery
                assert api("state")["settings"]["retention_free_gb"] == 18
                assert recordings(api, urls, instant) == previous
                other = secrets.token_urlsafe(28)
                assert api("recover", dict(user="admin", recovery=recovery.decode().strip(),
                                           password=other, confirm=other))["ok"]
                try:
                    api("state")
                    raise AssertionError("Session survived password recovery")
                except HTTPError as exc:
                    assert exc.code == 401
                assert api("login", dict(user="admin", password=other))["ok"]
                assert api("recovery-file", dict(password=other), raw=True) != recovery
                assert recordings(api, urls, instant) == previous
                print("OK login, storage, four exact recordings and recovery rotation", flush=True)

            def recording():
                s = api("state")
                if {c["id"] for c in s["cameras"] if c["recording"]} == set(urls):
                    return s["now"]

            point = wait_for(process, recording, 45)
            time.sleep(3)
            if phase == 0:
                instant = point + 1500
                previous = wait_for(process, lambda: recordings(api, urls, instant), 100)
            else:
                after = wait_for(process, lambda: recordings(api, urls, point + 1500), 100)
                assert previous != after and recordings(api, urls, instant) == previous
            print("OK four concurrent recordings before shutdown", phase + 1, cpu, flush=True)
        assert process.returncode == 0 and not runtime.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--cpus", nargs=2, choices=["arm64", "x86_64"],
                        default=["arm64", "x86_64"])
    args = parser.parse_args()
    app = args.bundle.resolve()
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep",
                    "--all-architectures", app], check=True)
    binaries = app / "Contents/MacOS"
    with tempfile.TemporaryDirectory(prefix="vv-test-") as folder, ExitStack() as stack:
        directory = Path(folder)
        environment = dict(PATH="/usr/bin:/bin", HOME=folder, LANG="en_US.UTF-8", TMPDIR=folder)
        sources = publish(directory, binaries, environment, stack)
        test(directory, binaries, environment, sources, args.cpus)
    print("OK private Mac DVR restart")
