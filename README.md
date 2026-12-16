<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="web/veoveo.svg">
    <img alt="VeoVeo" src="web/veoveo-ink.svg" width="252">
  </picture>
</h1>

<p align="center"><strong>A local video recorder for ONVIF and RTSP cameras</strong><br>
Watch live, rewind to a motion event and save the clip you need. Your recordings stay on your NAS or computer.</p>

<p align="center">
  <a href="https://github.com/galdo320/VeoVeo/releases/tag/v0.8.10"><strong>Get the 0.8.10 preview</strong></a> &nbsp; · &nbsp;
  <a href="https://github.com/galdo320/VeoVeo/releases/download/v0.8.10/VeoVeo-Demo.html">Download the offline demo</a> &nbsp; · &nbsp;
  <a href="#installation">Install</a> &nbsp; · &nbsp;
  <a href="ROADMAP.md">Roadmap</a>
</p>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/light.jpg">
  <img alt="VeoVeo live view with four sample cameras, recent activity and a recording timeline" src="docs/screenshots/live.jpg" width="100%">
</picture>

**Try it without cameras.** Download the demo HTML file and open it in a browser. Switch layouts, scrub the timeline and change themes offline. The screenshots use sample pictures and simulated activity. The recorder detects motion today. Person, vehicle and pet labels in the demo illustrate [planned local detection](ROADMAP.md).

## What's new in 0.8.10

- **Full screen.** Show all your live cameras together, including cameras on other pages. Move the pointer or tap to show the controls. Choose **Fill** to crop the edges or **Fit** for the entire image. Press **Esc** or select **Exit** to return to your previous view.
- **Reorder.** Open **Live view** or **Cameras**, choose **Reorder** and drag a camera or use the arrows. Save the order for this browser. The grid, timeline, camera list and shortcuts follow it.
- **Grouped events.** Expand one camera and hour at a time. Recent activity keeps the latest event within reach and folds earlier detections into the same hour. All clips retain their individual playback and protection controls.
- **Safer editing.** Clicking outside a dialog keeps it open. Camera setup explains what a secondary stream does before you enable it.

[![Full screen with four sample cameras and no controls](docs/screenshots/wall.jpg)](docs/screenshots/wall.jpg)

| Reorder cameras | Browse events by camera and hour |
| --- | --- |
| [![Camera order editor](docs/screenshots/order.jpg)](docs/screenshots/order.jpg) | [![Groups of events with activity by minute](docs/screenshots/events.jpg)](docs/screenshots/events.jpg) |

**Dark, Light and System.** Settings and open tabs stay in sync. System follows your device. If Light still looks dark, check for a browser extension that changes colors on this site. VeoVeo flags a detected mismatch in Settings and leaves browser preferences alone. [See Dark](docs/screenshots/live.jpg) · [See Light](docs/screenshots/light.jpg)

The clock starts in 12-hour format. **Settings → Clock and alerts → Time format** also supports 24-hour time. Changing it preserves the recorder time zone and saved timestamps.

## Installation

**Already running a compatible 0.8 preview?** Open **Settings → Updates → Check for updates**. Review the version, select **Install** and confirm **Install now**. The recorder backs up settings before restarting. Allow for a brief gap in recording. [Signed updates and rollback](docs/UPDATES.md)

**Moving from 0.7?** The 0.8 preview adds media services. Follow the [migration guide](docs/MIGRATION.md) to prepare a separate project and keep your original installation available.

For a new recorder, download one of the complete kits. Extract the ZIP and keep the folder together. The first build needs an internet connection.

| Platform | Download | First launch |
| --- | --- | --- |
| Synology DSM | [Synology ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.10/VeoVeo-Synology-0.8.10.zip) | Open **Synology Setup.html** on your computer. Use the generated file to create a [Container Manager project](docs/SYNOLOGY.md) on the NAS. |
| macOS | [Mac ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.10/VeoVeo-Mac-0.8.10.zip) | Start Docker Desktop and double-click **Start VeoVeo.command**. [Mac guide](docs/DESKTOP.md) |
| Windows | [Windows ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.10/VeoVeo-Windows-0.8.10.zip) | Start Docker Desktop in Linux container mode and double-click **Start VeoVeo.cmd**. [Windows guide](docs/DESKTOP.md) |

The desktop kits open on the same computer at [127.0.0.1:8099](http://127.0.0.1:8099/). For viewing on a phone or tablet, use the Synology project on your trusted local network. Keep the dashboard and media ports off the public internet.

### Connect your first camera

1. On a fresh kit installation, open `setup/VeoVeo-Setup.txt` in the project folder. Use the one-time code to create the administrator account. Sign in as **admin**, save the recovery file privately and choose a new username if you wish in **Settings → Username and password**.
2. Enable local streaming on your camera. Choose **Add camera → Discover**, select the device and enter its camera login. When multicast discovery is unavailable, choose **Manual setup** and paste the RTSP or RTSPS address from the camera.
3. Review the resolution, codec and frame rate of each detected profile. Choose the recording stream and an optional lighter feed. Select **Verify & add**. Repeat for other cameras, including different brands.
4. After the first recording closes, open the camera menu and choose **Diagnostics → Check recording**. Play back a minute and review **Storage**. New libraries start with a 5 GiB free-space target. Set a reserve that also leaves room for other applications.

## From live view to a saved clip

### Watch a single camera or a whole grid

The grid starts with the recording profile. Choose **Maximum** for the largest detected resolution or select a lighter stream on one tile. Your choice affects that viewer only. Use **Layouts** to save different arrangements. **Full screen** fits the live grid to the display. During playback it keeps the cameras on the current timeline together. If the browser blocks native full screen, the grid fills the tab.

The wall reuses active players. The recorder supports up to nine simultaneous WebRTC sources. Additional main feeds use HLS and may lag behind the first feeds. The number of simultaneous streams you can play depends on the recorder, network, browser and display device. Try a lighter profile on selected tiles if video starts to stutter.

**Secondary stream.** If your camera offers a second feed, choose a lower resolution such as 360p for motion analysis and preview images. This can reduce decoding work on the recorder and uses another camera connection. With it off, motion analysis uses local video from the main stream. The recording profile and the default grid quality stay the same.

<p align="center">
  <img src="docs/screenshots/phone.jpg" alt="Phone view with touch navigation" width="23%">
  &nbsp;
  <img src="docs/screenshots/tablet.jpg" alt="Portrait tablet with the live camera grid and timeline" width="38%">
</p>

WebRTC can share the recorder's incoming H.264 stream before it is split into files. The viewer can recover through other video paths, including HLS. For audio, enable sound on the camera and tap the speaker on its main stream. Extra live profiles are video only. Double-tap or pinch to zoom up to 8×, then drag to pan. The overview shows where you are in the frame.

| Saved layouts | Zoom and overview |
| --- | --- |
| [![Layout picker with saved camera arrangements](docs/screenshots/layouts.jpg)](docs/screenshots/layouts.jpg) | [![Zoomed camera with a miniature overview](docs/screenshots/zoom.jpg)](docs/screenshots/zoom.jpg) |

### Find the moment

Pick a day in **Events** or jump straight from recent activity to playback. Grouping starts automatically at 30 results unless you choose a different view. Hours follow the recorder’s time zone. The archive shows up to 500 matches. Narrow a busy day by camera or use the timeline to reach earlier recordings. Drag along the timeline to preview a recording before releasing. The viewer remembers the selected camera's audio when you jump between recordings and return to live.

![Events grouped by recorder day in gallery view](docs/screenshots/events.jpg)

Choose **Export clip**, set the start and duration, then select **Prepare MP4 → Download MP4**. Each clip can cover up to 15 continuous minutes and ends at a recording gap. Keep a separate copy of anything important.

### Check cameras and storage

| Cameras | Storage |
| --- | --- |
| [![Camera cards with live status and profile details](docs/screenshots/cameras.jpg)](docs/screenshots/cameras.jpg) | [![Volume use, recording estimates and retention settings](docs/screenshots/storage.jpg)](docs/screenshots/storage.jpg) |
| Inspect stream profiles, check the last completed file and export a CSV inventory. | Review volume usage and daily estimates. Choose a cleanup policy and protect important events. |

## Under the hood

Python, SQLite, FFmpeg and NumPy handle recording, motion and storage. MediaMTX and a local UDP relay start with the project. The browser interface uses HTML, CSS and JavaScript and supports English and Spanish. GitHub hosts the downloads and answers update checks.

[Architecture](docs/ARCHITECTURE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Validation and limits](docs/VALIDATION.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

[![Verify VeoVeo](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml)

Third-party notices cover [HLS.js](web/vendor/hls-LICENSE.txt), [Inter](web/vendor/inter-LICENSE.txt) and [Lucide](web/vendor/lucide-LICENSE.txt). A license for the original project code has yet to be selected.
