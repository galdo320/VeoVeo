"""Build-host entry point. The end user only needs the resulting app."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEPS = json.loads((HERE / "dependencies.json").read_text())
PYTHON = "python-3.13.17-macos11.pkg"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def prepare(work, offline=False):
    depot = work / "downloads"
    require(not depot.is_symlink(), "Invalid downloads folder")
    depot.mkdir(mode=0o700, exist_ok=True)
    for name, (url, checksum) in DEPS.items():
        dest = depot / name
        require(Path(name).name == name and not dest.is_symlink() and url.startswith("https://"),
                "Invalid dependency")
        if not dest.exists():
            require(not offline, "Missing local file " + name)
            with tempfile.TemporaryDirectory(dir=depot) as scratch:
                part = Path(scratch) / "download"
                sp.run(["/usr/bin/curl", "-q", "-fLsS", "--proto", "=https", "--proto-redir", "=https",
                        "--retry", "2", "--connect-timeout", "15", "--max-time", "900", "-o", part, url],
                       check=True)
                require(digest(part) == checksum, "Unexpected download " + name)
                part.rename(dest)
        require(dest.is_file() and digest(dest) == checksum, "Unrecognized dependency " + name)
    status = sp.check_output(["/usr/sbin/pkgutil", "--check-signature", depot / PYTHON],
                             text=True, env=dict(os.environ, LC_ALL="C"))
    require("Developer ID Installer: Python Software Foundation (BMM5U3QVKW)" in status,
            "Unexpected installer signer")
    print("Verified", len(DEPS), "pinned files and the Python installer signature", flush=True)
    return depot


def compile_all(work, depot):
    for cmd in ("xcrun", "cmake", "ninja", "ffmpeg"):
        require(shutil.which(cmd), "Build tool required: " + cmd)
    build = work / "build"
    # Never build over an existing object tree, including a cache populated by
    # a different checkout. Only content-verified downloads may be reused.
    require(not build.exists() and not build.is_symlink(), "Use a fresh work folder")
    build.mkdir(mode=0o700)
    env = {k: v for k, v in os.environ.items() if k in (
        "HOME", "PATH", "TMPDIR", "LANG", "DEVELOPER_DIR", "JOBS")}
    env.update(PYTHONDONTWRITEBYTECODE="1", MACOSX_DEPLOYMENT_TARGET="12.0", LC_ALL="C",
               CLANG_MODULE_CACHE_PATH=os.environ.get("VEO_BUILD_MODULES") or str(build/"module-cache"),
               VEO_BUILD_MODULES=os.environ.get("VEO_BUILD_MODULES", ""), GIT_CEILING_DIRECTORIES=str(work))
    def run(*args):
        print("Building", Path(args[1]).name, flush=True)
        sp.run(args, cwd=work, env=env, check=True)

    run("/usr/sbin/pkgutil", "--expand-full", depot / PYTHON, build / "python")
    for arch in ("arm64", "amd64"):
        target = build / ("mtx-" + arch)
        target.mkdir()
        run("/usr/bin/tar", "-xf", depot / f"mediamtx_v1.15.4_darwin_{arch}.tar.gz", "-C", target)
    run("/bin/bash", HERE/"fixtures.sh", build/"fixtures")
    run("/bin/bash", HERE/"build-media.sh", depot, build/"media")
    run("/bin/bash", HERE/"build-vision.sh", depot, build)
    run("/bin/bash", HERE/"build-gemma.sh", depot/"llama-b9430.tar.gz", build/"gemma")
    run(sys.executable, "-IB", HERE/"package.py", work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--offline", action="store_true", help="Use only verified downloads already on disk")
    parser.add_argument("--verify-only", action="store_true", help="Prepare and check dependencies without building")
    args = parser.parse_args()
    work = args.work.resolve()
    require(sys.platform == "darwin", "Build using macOS")
    require(ROOT != work and ROOT not in work.parents and work not in ROOT.parents
            and re.fullmatch(r"[-A-Za-z0-9_./]+", str(work)),
            "Use a dedicated work folder outside the source tree without spaces")
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(work.stat().st_uid == os.geteuid() and not work.stat().st_mode & 0o022,
            "Use a build folder only you can modify")
    depot = prepare(work, args.offline)
    if not args.verify_only:
        compile_all(work, depot)


if __name__ == "__main__":
    main()
