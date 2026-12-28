# VeoVeo release history

[VeoVeo](../README.md) · [Downloads](../README.md#downloads) · [Español](ES.md)

## What's new in 0.9.20

- Activity checks thumbnails for repeated rows. If a picture is damaged, the recorder looks for the same instant in the event recording without changing the original. Incomplete frames are excluded from local detection.
- Recordings with implicit sample durations no longer stall the timing scan. Exports can continue past a shorter overlapping file.

### Also included from the 0.9.19 source preview

- **Compare the same moment.** Pause a grid to review one instant across cameras. If a recording is missing, the other views keep their place. At 8× and 16×, grouped playback shows a sequence of matching stills with sound off. Return to 1× to inspect movement and listen to one camera.
- **Keep recordings on the same timeline.** The recorder checks incoming keyframes against the saved video, including on cameras you add later. Activity and app exports follow the same timing corrections as Recordings. The files on disk stay intact. Each camera can still take a different amount of time to send its first picture.
- **Recognize delays.** A live tile can warn that it is behind the others or lacks reliable time information. Check Recordings to compare details when a camera has just reconnected.
- **Reduce color errors at night.** VeoVeo checks the vehicle body away from the lamps before describing it as red. When the color is unclear, the description can omit it.
- **Choose how long a screen can watch.** Review the access period before approving the code. Access can expire automatically after just 15 minutes.

### From 0.9.18

- **Keep following a scene.** During a freeze, the browser can show recent pictures sooner while live video recovers. Sound stays on the original connection. Temporary pictures never replace recorded video.
- **Keep more of the original video.** When fragments of the same picture arrive slightly out of order, the recorder gives them a brief chance to fit back together. Camera details now distinguish missing video, missing audio and recovered packets on supported connections.
- **Reconnect sooner.** If a normally steady camera stops sending video and the recorder stops receiving frames, VeoVeo can retry sooner. Slow cameras keep the longer wait.

### From 0.9.17

- **Follow the scene while live video recovers.** VeoVeo can use recent pictures while it waits for normal video to resume. If several cameras pause together, a view that has to wait for help can try once more. A notice tells you when the picture may be incomplete. Audio continues on the original connection. The original recording stays intact.

- **Review recordings with a long first frame.** When a brief gap in sound affects the packet count, the player can still shorten an incorrect hold of several seconds if audio timing confirms the correction. Real gaps later in the recording stay visible.

### From 0.9.16

- **Keep watching during a video interruption.** If the recorder gets no picture on its first quick attempt, it can try again while your live view is still open. Sound stays on the original connection. When a picture may be incomplete, VeoVeo tells you on screen.
- **Keep recordings together.** Some recordings hold the first frame too long. VeoVeo checks the audio and video timing before shortening that hold for playback. It keeps the original files and any gaps later in the video.
- **Follow a car from one camera to the next.** For new recordings, VeoVeo can match the pictures it received live with pictures in the saved video. This helps place the video on the timeline even when the recorder had to wait for sound. If the pictures repeat or the times disagree, it keeps the usual timing checks.

### From 0.9.15

- **Follow movement across cameras.** VeoVeo compares consecutive files with the time it finished recording them. When those times confirm a clock drift, it adjusts the position on the timeline. This applies to new recordings and a background check of the previous 24 hours. The original video and audio stay intact.
- **Fewer pauses in Live and Recordings.** If a damaged frame interrupts playback, the dashboard can temporarily show pictures decoded on the recorder. The original audio continues. A message warns that the image may be incomplete until the next clear frame. Missing footage cannot be restored this way.

### From 0.9.14

- **Review at your own pace.** Choose 0.5×, 1×, 1.5×, 2×, 2.5×, 3× or 4× in Recordings and Activity. Change speed while playing or paused. Visible cameras in a recording follow the same time. Live video, saved files and exports keep their original timing.
- **Keep the moment in view.** The control works in the browser and in the Mac viewer. Higher speeds can skip frames on slower devices. Choose 1× to check a detail or listen closely.

### From 0.9.13

- **Live video stays closer to the action.** On supported H.264 cameras, a burst of video could put the picture ahead of the audio clock. Some players then held the picture back longer and longer. The recorder now times the live feed in finer steps. You can keep watching from the same linked screens.
- **Your library stays in place.** This change only affects live viewing. Update in **Settings** and allow a brief recorder restart. No need to add the cameras again or reinstall the package.

### From 0.9.12

- **Less typing.** Discover compatible recorders on your home network, scan a QR code or link a screen with an eight-digit code. The manual address and normal sign-in options are still available.
- **Lower live delay.** VeoVeo handles clock drift on the live feed separately from the video saved to disk. If playback falls behind, it checks a fresh connection before switching. A player's buffer measurement excludes camera and network delays.
- **Better recovery from a stalled camera.** An optional verified Linux recording component and the bundled Mac media tools can finish writing complete frames during a reconnect. Lost input cannot be reconstructed. [Update details](UPDATES.md#recording-through-a-disconnect)

### From 0.9.11

- **A wider view of each detection.** Open a car, person or animal alert in **Activity**. The clip now includes up to 20 seconds before detection, even for older alerts when that video still exists. New alerts on Synology can show the photo chosen by the detector while the dashboard keeps read-only access to recordings.
- **Find the photo in the recording.** Watch at your own pace or choose **Find photo** on supported devices for a faster search. Use **Pause on match** to inspect the recorded frame, **Replay moment** to watch the movement or **See all at this time** to check the other cameras. A visual match is approximate. [Photo and video guide](LOCAL-AI.md#compare-a-photo-and-a-clip)

### From 0.9.10

- **More responsive viewing.** If the video falls behind, the player tests another connection to the shared stream while keeping the original one visible. **Camera options → Diagnostics → All live cameras** shows the resolution, audio and recent buffering on this device. Camera clocks can differ from the recorder clock. When a new recording is still being saved, the player waits briefly and retries.
- **Manage local AI.** Downloading a second model keeps the first. In **Settings → Local AI**, switch models or remove an unused one to free disk space. Detection and descriptions run on the recorder. [How it works](LOCAL-AI.md)
- **Mac preview.** Run the recorder and viewer together on a Mac without a container or separate media tools.

### From 0.9.9

- **Live view, Activity and Recordings** share one dashboard. Open **Recordings** to go back two minutes, then choose a date and time. Select **Live** to return. From an event, choose **See all at this time** to review the same moment on the current camera page.
- **More room for video.** On desktop the navigation bar starts at the top. Use the button beside the logo to open the sidebar with saved layouts and camera shortcuts. On a phone or tablet, use the bottom bar. The web viewer works with a compatible recorder.
- **Local descriptions in your language.** See a sample, select a region, review the space and memory requirements, then opt in. The recorder keeps existing captions and recordings. [Choose a model](LOCAL-AI.md#add-descriptions)

### From 0.9.8

**Skip 0.9.1 and 0.9.2.** Both previews were withdrawn after recording interruptions. Update directly from 0.9.7, 0.9.6, 0.9.5, 0.9.4, 0.9.3 or 0.9.0 in **Settings → Updates**. The recorder restarts briefly. Check the latest recording on each camera after the restart.

- **Locked out of VeoVeo?** A Synology administrator with terminal access to the web container can [reset your VeoVeo password](SYNOLOGY-PACKAGE.md#recover-through-dsm) without your downloaded recovery file. The recorder keeps running.
- **Passkeys on Synology.** [Enable private HTTPS](TAILSCALE.md#sign-in-with-a-passkey) on the built-in Tailscale node and register your device. You can use its screen lock, Touch ID or Face ID on the same HTTPS address. Read the certificate privacy notice first.

### From 0.9.7

- **Smoother live video.** When the recorder has switched to packet arrival time, the shared WebRTC feed smooths short timing variations in video and audio. The camera profile and recorded files stay unchanged.
- **Finding missing video.** [Compare RTSP](TROUBLESHOOTING.md#compare-the-camera-with-the-recorder) now counts gaps in a separate video-only connection and shows which feed received a shorter part of a keyframe. The report contains counts only.

### From 0.9.6

- **Consecutive damaged keyframes.** If video packets keep arriving and the decoder stops, VeoVeo can keep the current view and a backup decoder ready through a second keyframe interval. This avoids an extra reconnect when a good frame arrives. Frames missing from the camera stream can still cause a pause and cannot be restored.

### From 0.9.5

- **Live recovery.** When packets arrive but decoding stalls, the viewer can try another decoder on the same shared feed. It keeps the first view that resumes with moving video and the requested audio. A damaged keyframe can still cause a brief pause.
- **Compare RTSP.** Local administrators can compare a second camera stream with the recorder feed for one minute in **Camera options → Diagnostics**. Only counts appear in the report. [What the results mean](TROUBLESHOOTING.md#compare-the-camera-with-the-recorder)
- **People.** Weaker detections now need a change near the person. Strong detections can qualify even when someone stands still. When possible, Gemma gets a clear view of the person away from the edge of the frame. [How it works](LOCAL-AI.md#people)

### From 0.9.4

- **Live video.** If an H.264 keyframe is damaged, a connected viewer gives the decoder time to show the next complete keyframe. If playback stays frozen, the viewer can reconnect while fallback video loads. The camera keeps its recording settings.
- **Input diagnostics.** Open **Camera options → Diagnostics** to compare missing RTP packets at the recorder with frame delivery in your browser. [How to check a freeze](TROUBLESHOOTING.md)
- **Parked cars.** The detector checks for displacement and remembers stable vehicle positions for up to 24 hours in memory. Gemma receives a crop of the subject. This reduces background mentions in new events. Existing labels and recordings stay unchanged. [How the filter works](LOCAL-AI.md)

### From 0.9.3

- **Recording continuity.** VeoVeo checks for new frames after a slow file close and retries brief disconnections sooner. If recent files show repeated timestamps followed by jumps and overlapping segments, it can use the recorder's packet arrival times for that camera on the next connection. Existing files stay untouched.
- **Camera recovery.** The recorder gets priority while a camera reconnects. Open **Camera options → Diagnostics → Check recording** to check for gaps and sample the latest saved video and audio.
- **Moving vehicles.** VeoVeo compares snapshots to limit alerts for parked cars. Clips can include up to 20 seconds of footage after motion ends to account for a delayed main stream.
- **Saved descriptions.** Gemma can pause during recording delays and resume when recording recovers. **Settings → Local AI** shows the time spent on a description, queued work and how many descriptions were saved. Open **Events → With description** to review the results.

### From 0.9.0

- **Local labels.** YOLOX-Nano checks a few snapshots from new motion events. Find detections in **Recent activity** and filter **Activity** by category. The recorder keeps your chosen video resolution and audio settings.
- **Optional descriptions and face matching.** Gemma 4 E2B can describe a scene in Spanish. With consent, you can register people and see possible matches. A description can suggest a delivery. Check the video before relying on a label, name or description.
- **Recording takes priority.** The analysis process can pause or skip events when the recorder is busy. Turn on **Alerts on this device** for brief notices while **Live view** is open. [Local AI guide](LOCAL-AI.md)

### From 0.8.20

- **Live recovery.** VeoVeo watches for stalled video frames and audio packets. It reconnects the affected camera and keeps your selected stream and audio focus. If it needs the recorder relay, it checks for moving video and a live audio track when configured before returning to the shared feed.
- **Recording.** A camera clock reset or delayed disk check is less likely to cause an unnecessary restart. After a verified recording stops, the recorder retries promptly and backs off if the camera stays offline.
- **Camera options → Diagnostics.** The recorder's reconnect count is cumulative. New interruptions show the time of the last attempt and how long it took to resume writing. **Last WebRTC recovery** measures the gap between displayed frames on this device. [How to test recovery](VALIDATION.md#0820-recording-and-live-recovery)

### From 0.8.19

- **Update notices.** VeoVeo checks your release channel every six hours, even when the dashboard is closed. The administrator sees a notice in the dashboard when a newer version is available.
- **You choose when to restart.** Select **Install now** to review the version and confirm installation. **Later** reminds you in 24 hours in this browser. You can still install from Settings at any time. [How update notices work](UPDATES.md#update-notices)

### From 0.8.18

- **Faster live view.** Up to four cameras start together as soon as you sign in. Recent activity and the timeline load separately. Open **Camera options → Diagnostics → First frame** to check loading time for each camera.
- **Quicker reconnections.** If one live feed stops sending video, VeoVeo checks it and reconnects that camera independently. If the network returns while the viewer is using HLS, the automatic setting can retry WebRTC right away. [How we tested startup and recovery](VALIDATION.md#0818-live-view-startup-and-recovery)

### From 0.8.17

- **Playback of older recordings.** Some fragmented MP4 files tell the player to hold the first frame too long. One camera can look frozen while the others move ahead. VeoVeo corrects that timing as it reads the recording. The saved file stays unchanged.
- **Try the same time again.** Open the grid in **Live view**, choose **Find recording** and select the affected date and time. Press **Play** to compare all four views. [How to check the fix](VALIDATION.md#0817-first-frame-timing)

### From 0.8.16

- **Seeking in Safari.** Choose a date and time in **Live view** and press **Play**. VeoVeo prepares short, seekable windows in flat MP4 format using the original video and any recorded audio. Your saved recordings stay unchanged.
- **Automatic recovery.** If one picture freezes while the clock keeps moving, VeoVeo reloads that camera at the shared playback time. The other three views stay open. [How to test playback](VALIDATION.md#0816-safari-playback-and-stalled-video)

### From 0.8.15

- **Four-camera playback.** Open **Live view**, choose the grid and click the timeline or use **Find recording** to pick a date and time. Press **Play** to watch the cameras together. Each tile reads its recording independently, even while a clip is being exported.
- **Recovery during playback.** A camera retries a temporary read failure even while paused. A time with no indexed recording has its own message. The other cameras continue playing.

### From 0.8.14

- **Automatic tsnet updates.** When remote access is active, VeoVeo verifies new stable components and waits for two minutes without remote traffic before switching. If the new component fails to start, VeoVeo restores the previous version. Local viewing and recording continue.
- **Update controls.** The local administrator can see the installed version and last check under **Settings → Remote access → Tailscale updates**. With automatic updates off, **Check for updates** only checks availability. Turn automatic updates back on to install. [How updates work](UPDATES.md#optional-tailscale-component)

### From 0.8.13

- **Private remote viewing.** The Synology recorder can join your Tailscale network as a separate device. Access starts off. Your Tailscale rules control which devices can reach it, and your VeoVeo account still controls sign-in.
- **Four-camera playback.** In a local WebKit test, four simulated 1520p cameras streamed together through two isolated Tailscale nodes. The target is less than one second of delay. Actual performance depends on your cameras, home upload, connection path and phone. [Test details](VALIDATION.md#0813-remote-access-on-synology)

### From 0.8.12

- **Synology installer.** One SPK includes the runtime, detects a single private LAN automatically and creates your account in the DSM wizard.
- **Full screen.** Move the pointer or tap to reveal **Fit** and **Fill**. The selected option stays highlighted. **Fit** shows the entire frame and puts shared margins outside the grid. **Fill** covers the display and keeps the top-left timestamp visible, cropping the right or bottom edge when needed. Switching views preserves the live connections and leaves recordings unchanged. Press **Esc** or choose **Exit** to return.

[Release notes](https://github.com/galdo320/VeoVeo/releases/tag/v0.9.20) · [Troubleshooting](TROUBLESHOOTING.md) · [Roadmap](../ROADMAP.md)
