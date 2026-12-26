# Build the Mac preview

These instructions are for developers. For installation, see [the Mac guide](README.md).

## What the app contains

The SwiftUI window uses WebKit to show the same dashboard as the other recorders. The app starts and supervises its own DVR, motion and storage workers, MediaMTX and the web service. Only loopback interfaces accept connections. The DVR keeps the system awake while recording and stays open when you close the window. There is no login item or network-wide listener.

The embedded CPython interpreter starts a fixed service module. The app includes dynamically linked FFmpeg, OpenCV, NumPy, Opus and a CPU-only llama.cpp runtime. Downloaded AI assets are opt-in model data. They are verified against the manifests before use. The app launches the caption tool in offline mode. Keep the workspace, model files and test recordings outside the repository.

## Local build

Use an Apple silicon development Mac with Xcode and a macOS 26 or newer SDK, Rosetta for Intel checks, Python 3.11 or newer, CMake 3, Ninja and a developer FFmpeg with libx264. Only the developer encoder generates the four test charts. The app ships a separate limited FFmpeg build. Run from the root of the repository. Use a new private work directory without spaces. The full build verifies the 13 pinned files, expands the original Python installer as data, builds both architectures, checks each runtime and signs the bundle locally.

```sh
work="$(mktemp -d /private/tmp/veoveo-build.XXXXXXXX)"
python3 -IB macos/Scripts/build.py "$work"
app="$work/build/product/VeoVeo.app"
python3 -IB macos/Tests/trial.py "$app" --cpu arm64
python3 -IB macos/Tests/trial.py "$app" --cpu x86_64
```

Use `--verify-only` to prepare the build inputs without compiling. If `downloads` already contains the pinned files, `--offline` verifies them and skips the downloader. For an incremental change to the dashboard, service or SwiftUI, rerun `python3 -IB macos/Scripts/package.py "$work" --reuse-libraries` and repeat the checks.

Each UI test opens a visible window on a logged-in Mac. Keep it in the foreground. Its private test account and temporary recordings are discarded at the end. The four RTSP inputs use different 20 fps 2688 × 1520 charts with distinct quiet test tones. The app checks received Opus packets and displayed video, checks the recorded H.264 and AAC streams and decoded tone frequencies, and plays back the four saved videos together. A full result requires all four cameras. Running x86_64 through Rosetta checks software compatibility only.

To add an offline workload, append `--model E2B` or `--model E4B`. Use `--library` to point to a private directory with the corresponding verified pair of GGUF files. The test describes a bundled sample image while viewing and recording. This benchmark does not test detection accuracy, storage endurance or camera-to-screen latency.

Run `python3 -IB macos/Tests/restart.py "$app"` for the full recorder startup and shutdown check. It creates a private home, registers four loopback sources, records a complete interval, checks that a duplicate writer cannot start and reopens the same account with the Intel executable. It verifies storage preferences, compares the bytes of all four earlier recordings before and after recovery, then waits for a new interval. The sources use the bundled charts. Use `--cpus x86_64 x86_64` on a physical Intel Mac or `--cpus arm64 arm64` for two native Apple silicon launches. Allow about three minutes.

## Review and archive

```sh
python3 -IB macos/Scripts/audit_bundle.py "$app"
python3 -IB macos/Scripts/archive.py "$work" "$work/output"
cd "$work/output"
shasum -a 256 -c SHA256SUMS
```

The archive command scans tracked and untracked source, checks the app, rejects unreviewed files, writes the ZIP, extracts it and repeats the signature, architecture, dependency and byte checks. It also prepares a companion media source archive. It refuses to replace an existing output directory.

Different SDK, compiler, signing, encoder or library bytes can change a reviewed fingerprint. `audit_bundle.py --review` prints group fingerprints without approving them. Inspect the changed files in private, compare them to the verified inputs and confirm that no workstation paths, identifiers, recordings, credentials or other user data are present. Review each changed entry in `Scripts/reviewed.json` individually. Never derive approvals automatically from a failing build.

Local code signing is for testing. Public distribution requires a separate review of the sandbox and entitlements, the chosen distribution signature, the third-party notices, and the resulting installer. This script does not upload, publish or modify a recorder.
