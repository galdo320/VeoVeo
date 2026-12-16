<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="web/veoveo.svg">
    <img alt="VeoVeo" src="web/veoveo-ink.svg" width="252">
  </picture>
</h1>

<p align="center"><strong>A local video recorder for ONVIF and RTSP cameras</strong><br>
Watch live, rewind to a motion event and save the clip you need. Your recordings stay on your NAS or computer.</p>

## Installation

**Already using a 0.8 preview?** Open VeoVeo and choose **Settings → Updates → Check for updates → Install → Install now**. The dashboard downloads and verifies the signed update. Keep your existing project and files. Allow a brief pause while recording restarts. [Check or roll back an update](docs/UPDATES.md)

**Moving from 0.7?** Follow the [migration guide](docs/MIGRATION.md) before starting a new project.

### First installation · Choose one 0.8.11 preview download

Pick the device that will stay on to record your cameras. Only that device needs VeoVeo. Open the dashboard in a browser to watch video and manage recordings.

| Recorder | Download the complete kit | Install first | Open after extracting |
| --- | --- | --- | --- |
| **Synology NAS** | [VeoVeo-Synology-0.8.11.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.8.11/VeoVeo-Synology-0.8.11.zip) | **Container Manager** from DSM Package Center | [Synology Setup.html](#synology-nas) |
| **Mac** | [VeoVeo-Mac-0.8.11.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.8.11/VeoVeo-Mac-0.8.11.zip) | [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/) | [Start VeoVeo.command](#mac-and-windows) |
| **Windows** | [VeoVeo-Windows-0.8.11.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.8.11/VeoVeo-Windows-0.8.11.zip) | [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) | [Start VeoVeo.cmd](#mac-and-windows) |

**What gets installed?** The kit starts a local container project with the dashboard, recorder, camera discovery, motion detection, storage management, updater and WebRTC media services. The first build needs internet access and can take several minutes. The kit includes its own launch instructions in `START-HERE.md`. You can complete setup without SSH, Termius or typing terminal commands.

**Just looking?** [Download VeoVeo-Demo.html](https://github.com/galdo320/VeoVeo/releases/download/v0.8.11/VeoVeo-Demo.html) and open it in your browser. It works offline with sample images and simulated events.

### Synology NAS

Use a 64-bit NAS that supports **Container Manager → Project**. This preview ships as a project ZIP. Package Center installs Container Manager. You will use File Station and Container Manager for VeoVeo.

1. **Extract the Synology ZIP on your computer.** In DSM File Station, upload the whole `VeoVeo` folder, including hidden files, to a private location with space for recordings. Check that `Dockerfile`, `deploy`, `web`, `nvr` and `setup` are together.
2. **Prepare the network settings.** In DSM, open **Control Panel → Network → Network Interface**. On your computer, open **Synology Setup.html** from the extracted folder. Enter the NAS IPv4 address and matching subnet mask. Keep web port 8099 if available. Select **Download docker-compose.yml** and note the local address shown.
3. **Start the project in DSM.** Choose **Container Manager → Project → Create**. Name it `veoveo`. Select the folder containing `Dockerfile`, choose **Upload** and select the downloaded `docker-compose.yml`. Leave Web Station off. Build and start the project.
4. **Open your dashboard.** On the same trusted network, visit the address from step 2, for example `http://192.168.1.20:8099`. Use the same address on your phone or tablet. Leave port forwarding off. The dashboard uses TCP 8099 by default and WebRTC uses UDP 8189.
5. Continue with [first sign-in](#first-sign-in). If the page does not open, see [Synology troubleshooting](docs/SYNOLOGY.md#if-it-does-not-start).

### Mac and Windows

1. Install and open **Docker Desktop**. Wait for the engine to start. On Windows, use Linux containers.
2. Extract your ZIP to a private folder with enough disk space. Open the extracted `VeoVeo` folder. Keep it in place.
3. On **Mac**, double-click **Start VeoVeo.command**. On **Windows**, double-click **Start VeoVeo.cmd**. Leave the window open while the project builds. The launcher opens the browser and selects the setup file.
4. Continue with [first sign-in](#first-sign-in). Reopen the dashboard on the same computer at [127.0.0.1:8099](http://127.0.0.1:8099/). Keep the computer awake and Docker Desktop running to record. [Desktop troubleshooting](docs/DESKTOP.md#if-startup-stops)

### First sign-in

The first start of a new ZIP installation creates **setup/VeoVeo-Setup.txt** inside the project folder. Open it in File Station on the NAS, Finder on Mac or File Explorer on Windows. Copy the one-time code into the welcome screen and choose a VeoVeo password with at least 12 characters. Setup signs you in automatically. Use **admin** for subsequent sign-ins. You can change both fields later in **Settings → Username and password**. If the dashboard offers a recovery file, keep it private.

### Add a camera and verify recording

1. Enable RTSP or ONVIF on the camera. Choose **Add camera → Discover** and select the camera. Use the camera's local streaming credentials. If discovery finds nothing, use **Manual setup** with its RTSP or RTSPS address.
2. For WebRTC with sound, use a main H.264 stream with audio and select **Record audio when available**. A lower-resolution secondary stream is optional for motion detection and snapshots.
   - **ONVIF or Aqara** — Choose **Detect streams**, select the recording profile, name the camera and click **Verify & add**.
   - **Manual RTSP or RTSPS** — Enter the main stream URL and name. Click **Test connection**, then **Add camera**. If you entered additional live streams, choose the recording profile and click **Verify & add**.
3. In **Live view**, check the resolution on the camera tile. Tap its speaker to listen. For automatic WebRTC recovery, keep **Settings → Live video on this device → Automatic · WebRTC first** selected.
4. Once a recording file closes, open that camera's **… → Diagnostics → Check recording**. Play a recent minute with sound. Check the recorder clock and adjust the free-space reserve under **Storage**.

<details>
<summary>Which other files are on the release page?</summary>

The dashboard uses the **VeoVeo-App** ZIP, signature and public key for updates. The standalone **VeoVeo-Synology-Setup.html** only generates a project file and is already included in the Synology kit. **SHA256SUMS.txt** lists download checksums. GitHub's **Source code** archives are for development. For a new recorder choose one platform ZIP above.

</details>

## What's new in 0.8.11

- **Automatic WebRTC recovery.** Camera tiles connect in sequence. Each can reconnect independently, with the recording profile and selected audio. If a tile switches to HLS, it keeps playing while VeoVeo checks for a working WebRTC stream in the background.
- **Full screen.** Four live cameras fill a typical landscape display edge to edge. This can crop the sides slightly. Move the pointer or tap to reveal **Fit** for the whole image or **Fill** for edge-to-edge video. The browser remembers your choice. Press **Esc** or choose **Exit** to return.

[Release notes](https://github.com/galdo320/VeoVeo/releases/tag/v0.8.11) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Roadmap](ROADMAP.md)

## Explore VeoVeo

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/light.jpg">
  <img alt="VeoVeo live view with four sample cameras, recent activity and a recording timeline" src="docs/screenshots/live.jpg" width="100%">
</picture>

**Try it without cameras.** Download the demo HTML file and open it in a browser. Switch layouts, scrub the timeline and change themes offline. The screenshots use sample pictures and simulated activity. The recorder detects motion today. Person, vehicle and pet labels in the demo illustrate [planned local detection](ROADMAP.md).

- **Reorder cameras** in **Live view** or **Cameras**. Drag a camera or use the arrows and select **Save order**. The grid, timeline, camera list and shortcuts follow your order in this browser.
- **Review events** grouped by camera and hour. Expand a group to play or protect individual clips.

[![Full screen with four sample cameras and no controls](docs/screenshots/wall.jpg)](docs/screenshots/wall.jpg)

| Reorder cameras | Browse events by camera and hour |
| --- | --- |
| [![Camera order editor](docs/screenshots/order.jpg)](docs/screenshots/order.jpg) | [![Groups of events with activity by minute](docs/screenshots/events.jpg)](docs/screenshots/events.jpg) |

**Dark, Light and System.** Settings and open tabs stay in sync. System follows your device. If Light still looks dark, check for a browser extension that changes colors on this site. VeoVeo flags a detected mismatch in Settings and leaves browser preferences alone. [See Dark](docs/screenshots/live.jpg) · [See Light](docs/screenshots/light.jpg)

The clock starts in 12-hour format. **Settings → Clock and alerts → Time format** also supports 24-hour time. Changing it preserves the recorder time zone and saved timestamps.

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
