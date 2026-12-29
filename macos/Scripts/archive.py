"""Package the local preview. No publishing, signing identities or network I/O."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from audit_bundle import audit, distribution_mode, guard, release, require, verify_zip
from build import DEPS, digest
from tools.privacy_mac import MEDIA

LABEL = f"VeoVeo-{release.VERSION}-macOS"


def inspect_checkout():
    items = sp.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"], cwd=ROOT)
    paths = {os.fsdecode(name) for name in items.split(b"\0") if name}
    for rel in sorted(paths):
        item = ROOT / rel
        require(not item.is_symlink() and item.is_file() and item.resolve().is_relative_to(ROOT),
                "Unexpected checkout item")
        guard.inspect_source(rel, item.read_bytes())
    print("OK source review", len(paths), flush=True)


def add(z, filename, path):
    require(path.is_file() and not path.is_symlink(), "Unexpected archive input")
    info = zipfile.ZipInfo(filename)
    info.create_system = 3
    info.external_attr = distribution_mode(path) << 16
    z.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def media_sources(path, depot):
    members = {"build-media.sh": HERE / "build-media.sh", "README.md": HERE / "MEDIA.md"}
    members["ffmpeg-8.1.4-rtsp.patch"] = HERE / "ffmpeg-8.1.4-rtsp.patch"
    for name in MEDIA:
        src = depot / name
        require(src.is_file() and not src.is_symlink() and digest(src) == DEPS[name][1],
                "Unverified media source")
        members["downloads/" + name] = src
    with zipfile.ZipFile(path, "x") as z:
        for key, src in members.items():
            add(z, "Media/" + key, src)
    with zipfile.ZipFile(path) as z:
        require(z.namelist() == ["Media/" + name for name in members], "Media archive members")
        for key, src in members.items():
            data = z.read("Media/" + key)
            expected = DEPS[src.name][1] if key.startswith("downloads/") else digest(src)
            require(hashlib.sha256(data).hexdigest() == expected, "Changed media source")


def archive(work, out):
    app = work / "build/product/VeoVeo.app"
    require(out != ROOT and ROOT not in out.parents and not out.exists() and not out.is_symlink(),
            "Use an unused output folder outside the repository")
    inspect_checkout()
    audit(app)
    out.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as stage:
        folder = Path(stage) / "output"
        folder.mkdir(mode=0o700)
        main = folder / (LABEL + "-universal.zip")
        with zipfile.ZipFile(main, "x") as z:
            for f in sorted(app.rglob("*")):
                if f.is_file():
                    add(z, f.relative_to(app.parent).as_posix(), f)
        verify_zip(main, app)
        sp.run(["/usr/bin/ditto", "-x", "-k", main, folder], check=True)
        restored = folder / app.name
        audit(restored)
        verify_zip(main, restored)
        require(stat.S_IMODE((restored/"Contents/MacOS/VeoVeo").stat().st_mode) & 0o111, "Not executable")
        media_sources(folder / (LABEL + "-media-sources.zip"), work / "downloads")
        guard.check_assets([main, folder / (LABEL + "-media-sources.zip")])
        shutil.copyfile(HERE.parent / "README.md", folder / "README.md")
        for f in folder.iterdir():
            require(not f.is_symlink(), "Unexpected output link")
        manifest = "".join(f"{digest(f)}  {f.name}\n" for f in sorted(folder.iterdir()) if f.is_file())
        (folder/"SHA256SUMS").write_text(manifest)
        require(not out.exists(), "Output changed while packaging")
        folder.rename(out)
        print("OK local preview", release.VERSION, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    options = parser.parse_args()
    try:
        archive(options.work.resolve(), options.out.absolute())
    except guard.Finding as exc:
        sys.exit("Blocked · " + str(exc))
