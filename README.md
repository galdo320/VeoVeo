<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="web/veoveo.svg">
    <img alt="VeoVeo" src="web/veoveo-ink.svg" width="252">
  </picture>
</h1>

<p align="center">
  <strong>One timeline for your cameras</strong><br>
  Watch live, follow an event across cameras and export a clip. Record on your own NAS or computer.
</p>

<p align="center">
  <a href="#downloads">Downloads</a> ·
  <a href="docs/TOUR.md">Screenshots</a> ·
  <a href="docs/INSTALL.md">Setup</a> ·
  <a href="docs/ES.md">Español</a>
</p>

## Downloads

**VeoVeo 0.9.20 · Preview** &nbsp; [Release notes](https://github.com/galdo320/VeoVeo/releases/tag/v0.9.20) · [Try the offline demo](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Demo.html)

Choose one file for the device that will record your cameras.

| Recorder | Download | Requirements |
| :--- | :--- | :--- |
| **Synology** | [VeoVeo 0.9.20 - Synology.spk](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-0044-x86_64.spk) | x86-64 NAS, DSM 7.2.1+ and [Container Manager](docs/INSTALL.md#synology-nas) |
| **Mac** | [VeoVeo 0.9.20 - macOS.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-universal.zip) | macOS 12+, Apple silicon or Intel · [Test build](macos/README.md) |
| **Windows** | [VeoVeo 0.9.20 - Windows (Docker).zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Windows-0.9.20.zip) | [Docker Desktop](docs/DESKTOP.md) |

**Already running VeoVeo on Synology?** In the preview channel, open **Settings → Updates → Check for updates**. Recording pauses briefly during installation. [Update and recovery](docs/UPDATES.md) · [Installer verification](docs/SYNOLOGY-PACKAGE.md)

<details>
<summary>Mac signing, 0.7 libraries and other installation options</summary>

The Mac app is signed locally for testing and has not been notarized by Apple. Keep your security settings in place. You can use the [Mac Docker kit](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Mac-0.9.20.zip) instead.

For existing manual Synology projects, see the [Container Manager guide](docs/SYNOLOGY.md). Keep your original 0.7 project and backups. The manual importer can reject older databases. Read the [migration limits](docs/MIGRATION.md) before moving a library.

The [full release](https://github.com/galdo320/VeoVeo/releases/tag/v0.9.20) includes signatures, checksums, optional components and source archives. Keep the downloaded filenames intact for verification.

</details>

## Follow a recording

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/light.jpg">
  <img alt="Four demo cameras with the activity list on the right and a common timeline below" width="100%" src="docs/screenshots/live.jpg">
</picture>

1. **Connect a camera.** Discover ONVIF cameras or add an RTSP stream. [Check that a recording plays](docs/INSTALL.md#add-a-camera-and-verify-recording).
2. **Find the moment.** Open Activity, select an alert and compare cameras at the same recorder time. At 8× and 16× you see silent previews. Return to 1× for sound and detail.
3. **Keep the clip.** Select a time range in Recordings and export an MP4. If a camera has a gap or an unreliable clock, check the original before drawing conclusions.

| Activity | Review |
| --- | --- |
| [![Activity gallery with camera, event and time](docs/screenshots/events.jpg)](docs/screenshots/events.jpg) | [![Reviewing a sample front door event](docs/screenshots/playback.jpg)](docs/screenshots/playback.jpg) |
| Filter or group alerts. [Optional local AI](docs/LOCAL-AI.md) | Inspect an event. [See the full tour](docs/TOUR.md) |

*Screenshots use the 0.9.20 offline demo with sample pictures and simulated events.*

## Watch on another screen

Open the recorder in a browser on your computer, **iPhone** or **iPad**. [Connect a viewer](docs/INSTALL.md#connect-another-screen) · [Optional remote access](docs/TAILSCALE.md)

**Apple TV** uses a separate test app. Native tvOS, iPhone and iPad builds are not distributed in this release.

## Project

[What changed](docs/CHANGELOG.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Tests and limits](docs/VALIDATION.md) · [Roadmap](ROADMAP.md)

[Architecture](docs/ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Third-party notices](docs/TOUR.md#under-the-hood)

[![Verify VeoVeo](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml)
