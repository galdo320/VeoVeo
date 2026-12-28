# Explore VeoVeo

[VeoVeo](../README.md) · [Downloads](../README.md#downloads) · [Releases](https://github.com/galdo320/VeoVeo/releases)

These views show the 0.9.20 offline demo with sample cameras and simulated activity.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="screenshots/light.jpg">
  <img alt="VeoVeo live view with four sample cameras, recent activity and a recording timeline" src="screenshots/live.jpg" width="100%">
</picture>

**Try it without cameras.** [Download the demo HTML file](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Demo.html) and open it in a browser. Switch layouts, scrub the timeline and change themes offline. The screenshots and demo use sample pictures and simulated detections. Only an installed recorder can run [local AI](LOCAL-AI.md).

- **Reorder cameras** in **Live view** or **Cameras**. Drag a camera or use the arrows and select **Save order**. The grid, timeline, camera list and shortcuts follow your order in this browser.
- **Review events** grouped by camera and hour. Expand a group to play or protect individual clips.

[![Full screen with four sample cameras and no controls](screenshots/wall.jpg)](screenshots/wall.jpg)

| Reorder cameras | Browse events by camera and hour |
| --- | --- |
| [![Camera order editor](screenshots/order.jpg)](screenshots/order.jpg) | [![Groups of events with activity by minute](screenshots/events.jpg)](screenshots/events.jpg) |

**Dark, Light and System.** Settings and open tabs stay in sync. System follows your device. If Light still looks dark, check for a browser extension that changes colors on this site. VeoVeo flags a detected mismatch in Settings and leaves browser preferences alone. [See Dark](screenshots/live.jpg) · [See Light](screenshots/light.jpg)

The clock starts in 12-hour format. **Settings → Clock and alerts → Time format** also supports 24-hour time. Changing it preserves the recorder time zone and saved timestamps.

## From live view to a saved clip

[![Single camera with one timeline and recent activity](screenshots/single.jpg)](screenshots/single.jpg)

### Watch a single camera or a whole grid

The grid starts with the recording profile. Choose **Maximum** for the largest detected resolution or select a lighter stream on one tile. Your choice affects that viewer only. Use **Layouts** to save different arrangements. **Full screen** fits the live grid to the display. During playback it keeps the cameras on the current timeline together. If the browser blocks native full screen, the grid fills the tab.

The wall reuses active players. The recorder supports up to nine simultaneous WebRTC sources. Additional main feeds use HLS and may lag behind the first feeds. The number of simultaneous streams you can play depends on the recorder, network, browser and display device. Try a lighter profile on selected tiles if video starts to stutter.

**Secondary stream.** If your camera offers a second feed, choose a lower resolution such as 360p for motion analysis and preview images. This can reduce decoding work on the recorder and uses another camera connection. With it off, motion analysis uses local video from the main stream. The recording profile and the default grid quality stay the same.

<p align="center">
  <img src="screenshots/phone.jpg" alt="Phone view with touch navigation" width="23%">
  &nbsp;
  <img src="screenshots/tablet.jpg" alt="Portrait tablet with the live camera grid and timeline" width="38%">
</p>

WebRTC can share the recorder's incoming H.264 stream before it is split into files. The viewer can recover through other video paths, including HLS. For audio, enable sound on the camera and tap the speaker on its main stream. Extra live profiles are video only. Double-tap or pinch to zoom up to 8×, then drag to pan. The overview shows where you are in the frame.

| Saved layouts | Zoom and overview |
| --- | --- |
| [![Layout picker with saved camera arrangements](screenshots/layouts.jpg)](screenshots/layouts.jpg) | [![Zoomed camera with a miniature overview](screenshots/zoom.jpg)](screenshots/zoom.jpg) |

### Find the moment

Pick a day in **Activity** or jump straight from recent activity to playback. Grouping starts automatically at 30 results unless you choose a different view. Hours follow the recorder’s time zone. The archive shows up to 500 matches. Narrow a busy day by camera or use the timeline to reach earlier recordings. Drag along the timeline to preview a recording before releasing. The viewer remembers the selected camera's audio when you jump between recordings and return to live.

![Events grouped by recorder day in gallery view](screenshots/events.jpg)

If a thumbnail has streaks, the recorder tries to recover a picture from the same event. Open the recording to check the original.

[![Sample event and playback controls](screenshots/playback.jpg)](screenshots/playback.jpg)

Choose **Export clip**, set the start and duration, then select **Prepare MP4 → Download MP4**. Each clip can cover up to 15 continuous minutes and ends at a recording gap. Keep a separate copy of anything important.

### Check cameras and storage

| Cameras | Storage |
| --- | --- |
| [![Camera cards with live status and profile details](screenshots/cameras.jpg)](screenshots/cameras.jpg) | [![Volume use, recording estimates and retention settings](screenshots/storage.jpg)](screenshots/storage.jpg) |
| Inspect stream profiles, check the last completed file and export a CSV inventory. | Review volume usage and daily estimates. Choose a cleanup policy and protect important events. |

## Under the hood

Python, SQLite, FFmpeg and NumPy handle recording, motion and storage. MediaMTX and a local UDP relay start with the project. The browser interface uses HTML, CSS and JavaScript and supports English and Spanish. GitHub hosts the downloads and answers update checks.

The optional remote component uses Tailscale's official [tsnet Go library](https://tailscale.com/docs/features/tsnet). VeoVeo builds and tests the integration independently and distributes [signed component updates](UPDATES.md#optional-tailscale-component) separately from application updates. Use of the library does not imply endorsement by Tailscale.

[Architecture](ARCHITECTURE.md) · [Troubleshooting](TROUBLESHOOTING.md) · [Validation and limits](VALIDATION.md) · [Contributing](../CONTRIBUTING.md) · [Security](../SECURITY.md)

[![Verify VeoVeo](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml)

Third-party notices cover [HLS.js](../web/vendor/hls-LICENSE.txt), [Inter](../web/vendor/inter-LICENSE.txt) and [Lucide](../web/vendor/lucide-LICENSE.txt). A license for the original project code has yet to be selected.
