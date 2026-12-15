# VeoVeo

**A local video recorder for ONVIF and RTSP cameras.** Watch a live camera, find the moment you need on a timeline and save it as an MP4. The recorder runs on a Synology NAS or a computer with Docker Desktop. Open the dashboard in a browser.

[![Verify VeoVeo](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml/badge.svg)](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml)
[**0.8.0 preview**](https://github.com/galdo320/VeoVeo/releases/tag/v0.8.0) · [Try the offline demo](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Demo.html) · [Roadmap](ROADMAP.md) · [Test results and limits](docs/VALIDATION.md)

![Four demonstration cameras, recent activity and timeline previews](docs/screenshots/live.jpg)

*The offline demo uses sample pictures and simulated events. A real installation detects motion. Person, vehicle and pet labels in the demo illustrate planned features.*

## Choose where to record

| Platform | Download | First start |
| --- | --- | --- |
| Synology DSM | [Synology ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Synology-0.8.0.zip) | Open **Synology Setup.html** on your computer. Create a [Container Manager project](docs/SYNOLOGY.md) on the NAS. |
| macOS | [Mac ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Mac-0.8.0.zip) | Open Docker Desktop, extract the ZIP and double-click **Start VeoVeo.command**. [Desktop guide](docs/DESKTOP.md) |
| Windows | [Windows ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Windows-0.8.0.zip) | Open Docker Desktop in Linux container mode, extract the ZIP and double-click **Start VeoVeo.cmd**. [Desktop guide](docs/DESKTOP.md) |

> **Upgrading a working 0.7 recorder?** Keep it on its current installation until you are ready for a maintenance window. The preview adds media services that require a new project once. Read [Move an existing recorder](docs/MIGRATION.md) before you start. Test with copies and keep the original project available for rollback.

The kits include the application, configuration and platform launcher or setup assistant. The first build requires internet access. Desktop kits use [Docker Desktop](https://docs.docker.com/desktop/) and open on the same computer at [127.0.0.1:8099](http://127.0.0.1:8099/). To view cameras on a phone or tablet, use the Synology installation on your trusted LAN. Keep the recorder private and leave port forwarding off.

## Your first camera

1. On a fresh install, open **setup/VeoVeo-Setup.txt** in the extracted folder. Use the one-time code to create the VeoVeo administrator account. Choose a unique password. You can sign in later as **admin**.
2. Enable local streaming on the camera. In **Add camera → Discover**, select a device and enter its camera login. If discovery is unavailable, choose **Manual setup** and enter the RTSP or RTSPS address supplied by the manufacturer. Desktop network isolation can limit multicast discovery.
3. Review detected resolutions, codecs and frame rates. Choose a main profile for recording and, if available, a lighter profile for the grid. Select **Verify & add**. Confirm that a new recording plays back.
4. Check **Storage**. A new library starts with a 5 GiB free-space target. Choose a reserve suited to your volume, especially if other applications share it. Protect important events and export a separate copy.

## Watch and review

- **Live video.** Automatic playback tries WebRTC on the main H.264 stream. HLS takes over when needed. Choose **Maximum** for the highest detected resolution, **Auto** for the grid or a specific profile. Changing live quality leaves recording settings alone.
- **Audio and zoom.** Enable camera audio, then tap the speaker on a tile. Enlarge it, double-tap or pinch to zoom up to 8×. Drag to pan and use the overview to find your position.
- **More than four cameras.** Reorder tiles, save favorite layouts and page through cameras. A single camera defaults to maximum quality. Larger grids can use secondary streams. Capacity depends on your recorder, network and cameras.
- **Playback.** Hover over or scrub the timeline for thumbnails. Jump to an event, select a date or return to **Live**. The timeline follows the recorder clock.
- **Export.** Choose **Export clip**, set the camera, start time and duration, then **Prepare MP4 → Download MP4**. A clip covers up to 15 continuous minutes and stops at a recording gap. **Cameras → Export CSV** saves a camera inventory.
- **Updates.** Open **Settings → Updates → Check for updates**. Review the version and select **Install now**. Compatible signed releases install through the dashboard. [How updates and rollback work](docs/UPDATES.md)

<p align="center">
  <img src="docs/screenshots/phone.jpg" alt="Phone camera grid" width="23%">
  <img src="docs/screenshots/zoom.jpg" alt="Landscape view with zoom and overview" width="72%">
</p>

[Tablet view](docs/screenshots/tablet.jpg) · [Saved layouts](docs/screenshots/layouts.jpg)

## Learn how it works

The recorder uses Python, SQLite, FFmpeg and NumPy. The browser client uses HTML, CSS and JavaScript. MediaMTX and a local UDP relay start with the project. Camera recording and playback run locally. GitHub distributes the software and serves manual update checks.

| Guide | What it covers |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | Video path, eight services, storage, time and network boundaries |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Missing devices, slow video, silent audio, gaps and recovery |
| [Validation](docs/VALIDATION.md) | Lab procedure, tested behavior and work remaining before a stable release |
| [Release process](docs/UPDATES.md) | Preview channel, public signing fingerprint, backups and rollback |
| [Contributing](CONTRIBUTING.md) | Build kits, run the tests and report issues without sharing private data |

Third-party notices are included for [HLS.js](web/vendor/hls-LICENSE.txt), [Inter](web/vendor/inter-LICENSE.txt) and [Lucide](web/vendor/lucide-LICENSE.txt). The project has not selected a license for its original code.
