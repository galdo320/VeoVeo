# VeoVeo

**A local video recorder for ONVIF and RTSP cameras.** Watch a live camera, find the moment you need on a timeline and save it as an MP4. The recorder runs on a Synology NAS or a computer with Docker Desktop. Open the dashboard in a browser.

[![Verify VeoVeo](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml/badge.svg)](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml)
[**0.8.7 app preview**](https://github.com/galdo320/VeoVeo/releases/tag/v0.8.7) · [Try the offline demo](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Demo.html) · [Roadmap](ROADMAP.md) · [Test results and limits](docs/VALIDATION.md)

![Four demonstration cameras, recent activity and timeline previews](docs/screenshots/live.jpg)

*The offline demo uses sample pictures and simulated events. A real installation detects motion. Person, vehicle and pet labels in the demo illustrate planned features.*

## Choose where to record

Existing 0.8 preview recorders can install the signed app from **Settings → Updates**. For a new installation, start with the platform kit below and then check for app updates.

| Platform | Download | First start |
| --- | --- | --- |
| Synology DSM | [Synology ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Synology-0.8.0.zip) | Open **Synology Setup.html** on your computer. Create a [Container Manager project](docs/SYNOLOGY.md) on the NAS. |
| macOS | [Mac ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Mac-0.8.0.zip) | Open Docker Desktop, extract the ZIP and double-click **Start VeoVeo.command**. [Desktop guide](docs/DESKTOP.md) |
| Windows | [Windows ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.0/VeoVeo-Windows-0.8.0.zip) | Open Docker Desktop in Linux container mode, extract the ZIP and double-click **Start VeoVeo.cmd**. [Desktop guide](docs/DESKTOP.md) |

> **Upgrading a working 0.7 recorder?** Keep it on its current installation until you are ready for a maintenance window. The preview adds media services that require a new project once. Read [Move an existing recorder](docs/MIGRATION.md) before you start. Test with copies and keep the original project available for rollback.

The kits include the application, configuration and platform launcher or setup assistant. The first build requires internet access. Desktop kits use [Docker Desktop](https://docs.docker.com/desktop/) and open on the same computer at [127.0.0.1:8099](http://127.0.0.1:8099/). To view cameras on a phone or tablet, use the Synology installation on your trusted LAN. Keep the recorder private and leave port forwarding off.

## Your first camera

1. For a fresh installation from a ZIP kit, open **setup/VeoVeo-Setup.txt** in the extracted folder. Use the one-time code to create the VeoVeo administrator account. Choose a unique password. The initial username is **admin**. After updating, use **Settings → Username and password** to change the account. Store a recovery file privately.
2. Enable local streaming on the camera. In **Add camera → Discover**, select a device and enter its camera login. If discovery is unavailable, choose **Manual setup** and enter the RTSP or RTSPS address supplied by the manufacturer. Desktop network isolation can limit multicast discovery.
3. Review detected resolutions, codecs and frame rates. Choose a main profile for recording and an optional lighter stream. Clicking outside the setup dialog keeps the scan and your edits open. Select **Verify & add**. Confirm that a new recording plays back.
4. Check **Storage**. A new library starts with a 5 GiB free-space target. Choose a reserve suited to your volume, especially if other applications share it. Protect important events and export a separate copy.

## Watch and review

- **Live video.** WebRTC shares the recorder’s incoming H.264 video before it is cut into segments. If the shared feed is unavailable, the viewer can use a separate camera connection. On failure, it can use recent recorder segments over WebRTC, then HLS. **Reconnect viewer** retries live playback on this device while recording continues. The grid and enlarged view default to **Main · Recording**. Use the quality selector on a tile to choose a detected profile, **Maximum** for the largest one or **Auto** for layout-based selection. Previous selections on this browser are remembered. Changing live quality leaves recording settings alone.
- **Audio and zoom.** Enable camera audio, select the main profile and tap the speaker on a tile. Secondary and extra live profiles are video only. Enlarge it, double-tap or pinch to zoom up to 8×. Drag to pan and use the overview to find your position.
- **More than four cameras.** Reorder tiles, save favorite layouts and page through cameras. For larger grids on a slower connection, choose **Auto** or a lighter profile. Capacity depends on your recorder, network and cameras.
- **Recording check.** Open the camera menu and choose **Diagnostics → Check recording** to inspect the last completed file and review gaps over the past 24 hours.
- **Playback.** Hover over or scrub the timeline for thumbnails. Skipping ahead or back, jumping between recordings and returning to live keep the same camera’s audio selection. A muted camera stays muted. Jump to an event, select a date or return to **Live**. The timeline follows the recorder clock.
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
