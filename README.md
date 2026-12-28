<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="web/veoveo.svg">
    <img alt="VeoVeo" src="web/veoveo-ink.svg" width="252">
  </picture>
</h1>

<p align="center"><strong>A local video recorder for ONVIF and RTSP cameras</strong><br>
Watch live, rewind to a motion event and save the clip you need. Your recordings stay on your NAS or computer.</p>

## Installation

**[Download VeoVeo for Synology · 0.9.20 preview](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-0044-x86_64.spk)**
One `.spk` file for a new installation on an Intel or AMD **x86-64** NAS. Keep the file intact.

**Already using the VeoVeo package?** Use **Settings → Updates → Check for updates → Install → Install now**. Keep your existing installation in place. Recording pauses briefly while the services restart. [Update and rollback guide](docs/UPDATES.md) · [Moving from 0.7](docs/MIGRATION.md)

### Synology NAS

You need DSM **7.2.1-69057** or later, **Container Manager 20.10.23-1432** or later, space for recordings and a trusted private LAN. Reserve TCP 8099 and UDP 8189 on the NAS. This SPK supports x86-64 only.

1. **Get ready.** Sign in to DSM as a local administrator. In **Package Center**, install or start **Container Manager**. To check the downloaded package, open the [offline verifier](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/Verify-VeoVeo.html) on your computer and select the SPK. Look for **Signature verified**.
2. **Install one file.** In **Package Center → Manual Install**, select `VeoVeo-0.9.20-0044-x86_64.spk`. Review the third-party notice and choose a volume with space for your video.
3. **Create your VeoVeo account.** Enter a username and a separate password of at least 12 characters. Confirm it. Leave **NAS IPv4 address** blank on a single private LAN. Keep **Run after installation** enabled and finish.
4. **Open VeoVeo** from Package Center and sign in. Save your recovery file in **Settings**, then [add your first camera](#add-a-camera-and-verify-recording). Other devices on the same subnet can use the NAS address with port 8099.

The package includes the dashboard, recording and motion services, discovery, storage manager, updater and WebRTC. It loads both images locally and creates the project for you. You can skip the ZIP, terminal, setup code and network files.

**¿Lo vas a instalar en tu Synology?** Para una instalación nueva, descarga solo el [instalador para DSM](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-0044-x86_64.spk). En un NAS x86-64 con DSM 7.2.1 o posterior, abre **Centro de paquetes**, instala **Container Manager** y elige **Instalación manual**. Selecciona el `.spk` sin descomprimirlo. Crea tu cuenta de VeoVeo y abre la app. Si ya estás grabando, usa **Ajustes → Actualizaciones** en VeoVeo. Conserva tu instalación actual.

### Connect another screen

- **From your phone, tablet or computer**, try [Open VeoVeo on this network](http://veoveo.local:8099/) after setting up the recorder. If the link does not work, open **Settings → Link a device → Open on a phone or tablet** on the recorder and scan its QR code. The recorder address also works directly.
- **On Mac**, choose **Other recorder** and select the address you recognize. **On a paired test build for Apple TV**, choose the recorder with the remote. Allow local network access. You can also enter just the NAS IP on your home network.
- **To sign in without typing a password on the new screen**, select **Use another device** or choose the recorder on Apple TV. Scan the code with your phone, or enter its eight digits in **Settings → Link a device** on a signed-in administrator's screen. Compare both codes, select the access period under **Allow access for**, then choose **Allow viewing**. You can revoke a screen there at any time.
- **To add cameras**, use the administrator dashboard. Open **Add camera → Discover** and pick a camera. Use **Manual setup** if it does not appear. [Step-by-step guide in Spanish](docs/CONECTAR.md)

Only use local HTTP on a network you trust. Discovery works on compatible local networks and does not sign you in. A linked screen can see and listen to live video, view activity and save clips. Choose 15 minutes, 1 hour, 12 hours, 1 day, 7 days or 30 days. The default is 30 days. Clips already saved on that screen stay there when access ends. It cannot manage cameras, users, updates or storage.

[Compatibility and troubleshooting](docs/SYNOLOGY-PACKAGE.md) · [What was tested](docs/VALIDATION.md) · [Optional manual project for Container Manager](docs/SYNOLOGY.md)

### Watch from your iPhone away from home

**Optional on compatible Synology SPK installations.** Remote access starts off. Installing VeoVeo does not connect your recorder to Tailscale. To enable it, start on the recorder's local network.

1. [Install Tailscale on the iPhone](https://tailscale.com/docs/install/ios) and connect to your private network.
2. In VeoVeo, sign in as the administrator. Choose **Settings → Remote access → Enable Tailscale**. The recorder downloads and verifies the component from GitHub. Select **Sign in to Tailscale** and authorize **veoveo** on the same network as the iPhone.
3. Choose **Copy address** and open that address in Safari with Tailscale connected. **VeoVeo has its own private address.** Your existing NAS Tailscale installation stays unchanged. Keep router port forwarding off.
4. Sign in to VeoVeo and open **Live view**. For four 1520p cameras with sound, use each camera's 1520p H.264 main stream with audio. The grid starts muted. Tap a speaker to listen to one camera at a time.

Once connected, leave **Automatic updates** on under **Settings → Remote access**. VeoVeo checks daily for compatible stable versions of tsnet. Only the remote component restarts during these updates. Recording continues.

[iPhone setup and troubleshooting](docs/TAILSCALE.md) · [Local latency measurements and limits](docs/VALIDATION.md#0813-remote-access-on-synology)

### Mac app · 0.9.20 preview

This preview targets **macOS 12 Monterey or later** on Intel and Apple silicon. The app is signed locally for testing. Apple distribution signing, notarization and a performance check on a 2015 Intel Mac are pending. If macOS blocks the download, keep your security settings in place. The Docker kits below remain available.

1. Download and unzip **[VeoVeo-0.9.20-macOS-universal.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-universal.zip)** and open **VeoVeo.app**. It includes the recorder, viewer, media tools and local AI engine. You can skip Docker, Terminal and the developer source archive.
2. Choose **This Mac → Test this Mac with 4 cameras** to check performance with built-in test signals. Keep the window visible. The test uses a temporary account and deletes its own recordings afterward.
3. Choose **This Mac → Open recorder** to create a local account and add your cameras. Keep the app running to record. The local recorder is accessible only on this Mac. To watch an existing VeoVeo installation, choose **Other recorder** and enter the address you use in Safari. That recorder keeps its own version, videos and models.

[Guía de instalación, prueba y modelos en español](macos/README.md) · [Developer build instructions](macos/BUILD.md) · [Media sources](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-media-sources.zip)

### Docker downloads for Mac and Windows · 0.9.20

| Recorder | Download | Install first |
| --- | --- | --- |
| Mac | [VeoVeo-Mac-0.9.20.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Mac-0.9.20.zip) | [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/) |
| Windows | [VeoVeo-Windows-0.9.20.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Windows-0.9.20.zip) | [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) |

The first desktop build needs internet access and can take several minutes. Only the computer that records your cameras needs the ZIP.

1. Install and open **Docker Desktop**. Wait for the engine to start. On Windows, use Linux containers.
2. Extract your ZIP to a private folder with enough disk space. Open the extracted `VeoVeo` folder. Keep it in place.
3. On **Mac**, double-click **Start VeoVeo.command**. On **Windows**, double-click **Start VeoVeo.cmd**. Leave the window open while the project builds. The launcher opens the browser and selects the setup file.
4. Continue with [first sign-in for ZIP installations](#first-sign-in-for-zip-installations). Reopen the dashboard on the same computer at [127.0.0.1:8099](http://127.0.0.1:8099/). Keep the computer awake and Docker Desktop running to record. [Desktop troubleshooting](docs/DESKTOP.md#if-startup-stops)

### First sign-in for ZIP installations

These steps apply to the Docker downloads. The native Mac preview creates the account in its own window.

The first start of a new ZIP installation creates **setup/VeoVeo-Setup.txt** inside the project folder. Open it in File Station on the NAS, Finder on Mac or File Explorer on Windows. Copy the one-time code into the welcome screen and choose a VeoVeo password with at least 12 characters. Setup signs you in automatically. Use **admin** for subsequent sign-ins. You can change both fields later in **Settings → Username and password**. If the dashboard offers a recovery file, keep it private.

### Add a camera and verify recording

1. Enable RTSP or ONVIF on the camera. Choose **Add camera → Discover** and select the camera. Use the camera's local streaming credentials. If discovery finds nothing, use **Manual setup** with its RTSP or RTSPS address.
2. For WebRTC with sound, use a main H.264 stream with audio and select **Record audio when available**. A lower-resolution secondary stream is optional for motion detection and snapshots.
   - **ONVIF or Aqara** — Choose **Detect streams**, select the recording profile, name the camera and click **Verify & add**.
   - **Manual RTSP or RTSPS** — Enter the main stream URL and name. Click **Test connection**, then **Add camera**. If you entered additional live streams, choose the recording profile and click **Verify & add**.
3. In **Live view**, check the resolution on the camera tile. Tap its speaker to listen. For automatic WebRTC recovery, keep **Settings → Live video on this device → Automatic · WebRTC first** selected.
4. Once a recording file closes, open that camera's **… → Diagnostics → Check recording**. Play a recent minute with sound. Check the recorder clock and adjust the free-space reserve under **Storage**.

### Find people, vehicles and animals with local AI

**Optional and off by default.** Install VeoVeo as usual. You can start with object detection alone. The recorder runs the models locally and needs internet access to download them.

1. On the local network, sign in as the VeoVeo administrator. In **Live view → … → Camera settings**, check **Motion detection** on each camera you want to use.
2. Go to **Settings → Local AI → Download detection tools**. Wait for **Ready**, then turn on **Object detection**. This uses up to 103 MB of downloads. Changing AI settings requires no recorder restart.
3. After new motion ends, open **Activity** and choose **People**, **Vehicles** or **Animals**. Open a clip to check the result. Existing recordings stay as they are.

For optional descriptions, choose **Gemma 4 E2B** (about 3.91 GB) or **E4B** (about 6.15 GB) on a compatible Linux x86-64 recorder or in the native Mac preview. Pick English or Spanish, choose your region and save. Downloading another model keeps both. In 0.9.20, **Settings → Local AI** shows how much space each uses and lets you delete an inactive model. **Face matching** is separate and requires consent from each person you register. [Setup, privacy, hardware requirements and limits](docs/LOCAL-AI.md)

<details>
<summary>Which other files are on the release page?</summary>

- **VeoVeo-App** files are for the built-in updater. **SHA256SUMS.txt** lists checksums. The SPK signature and public key are also available for independent checks.
- **VeoVeo-GemmaRuntime** is the optional program that generates descriptions. The dashboard handles downloads. The [runtime notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-GemmaRuntime-Notices.txt) list its dependencies.
- **VeoVeo-Tailscale** and **VeoVeo-TSVerify** files include the optional remote component, its update verifier and their dependency notices. VeoVeo downloads what it needs automatically. The separate `tsnet-stable-1` prerelease supplies updates to the recorder. For a first installation, download the SPK above. [Component notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Tailscale-Notices.txt) · [Verifier notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-TSVerify-Notices.txt)
- **VeoVeo-Synology-Setup.html** belongs to the optional manual [Synology ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Synology-0.9.20.zip).
- The [Synology Sources archive](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Synology-Sources-0.9.20.tar) contains third-party sources and notices. GitHub's **Source code** links contain the VeoVeo project. These are optional developer downloads.

</details>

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
- **Better recovery from a stalled camera.** An optional verified Linux recording component and the bundled Mac media tools can finish writing complete frames during a reconnect. Lost input cannot be reconstructed. [Update details](docs/UPDATES.md#recording-through-a-disconnect)

### From 0.9.11

- **A wider view of each detection.** Open a car, person or animal alert in **Activity**. The clip now includes up to 20 seconds before detection, even for older alerts when that video still exists. New alerts on Synology can show the photo chosen by the detector while the dashboard keeps read-only access to recordings.
- **Find the photo in the recording.** Watch at your own pace or choose **Find photo** on supported devices for a faster search. Use **Pause on match** to inspect the recorded frame, **Replay moment** to watch the movement or **See all at this time** to check the other cameras. A visual match is approximate. [Photo and video guide](docs/LOCAL-AI.md#compare-a-photo-and-a-clip)

### From 0.9.10

- **More responsive viewing.** If the video falls behind, the player tests another connection to the shared stream while keeping the original one visible. **Camera options → Diagnostics → All live cameras** shows the resolution, audio and recent buffering on this device. Camera clocks can differ from the recorder clock. When a new recording is still being saved, the player waits briefly and retries.
- **Manage local AI.** Downloading a second model keeps the first. In **Settings → Local AI**, switch models or remove an unused one to free disk space. Detection and descriptions run on the recorder. [How it works](docs/LOCAL-AI.md)
- **Mac preview.** Run the recorder and viewer together on a Mac without a container or separate media tools.

### From 0.9.9

- **Live view, Activity and Recordings** share one dashboard. Open **Recordings** to go back two minutes, then choose a date and time. Select **Live** to return. From an event, choose **See all at this time** to review the same moment on the current camera page.
- **More room for video.** On desktop the navigation bar starts at the top. Use the button beside the logo to open the sidebar with saved layouts and camera shortcuts. On a phone or tablet, use the bottom bar. The web viewer works with a compatible recorder.
- **Local descriptions in your language.** See a sample, select a region, review the space and memory requirements, then opt in. The recorder keeps existing captions and recordings. [Choose a model](docs/LOCAL-AI.md#add-descriptions)

### From 0.9.8

**Skip 0.9.1 and 0.9.2.** Both previews were withdrawn after recording interruptions. Update directly from 0.9.7, 0.9.6, 0.9.5, 0.9.4, 0.9.3 or 0.9.0 in **Settings → Updates**. The recorder restarts briefly. Check the latest recording on each camera after the restart.

- **Locked out of VeoVeo?** A Synology administrator with terminal access to the web container can [reset your VeoVeo password](docs/SYNOLOGY-PACKAGE.md#recover-through-dsm) without your downloaded recovery file. The recorder keeps running.
- **Passkeys on Synology.** [Enable private HTTPS](docs/TAILSCALE.md#sign-in-with-a-passkey) on the built-in Tailscale node and register your device. You can use its screen lock, Touch ID or Face ID on the same HTTPS address. Read the certificate privacy notice first.

### From 0.9.7

- **Smoother live video.** When the recorder has switched to packet arrival time, the shared WebRTC feed smooths short timing variations in video and audio. The camera profile and recorded files stay unchanged.
- **Finding missing video.** [Compare RTSP](docs/TROUBLESHOOTING.md#compare-the-camera-with-the-recorder) now counts gaps in a separate video-only connection and shows which feed received a shorter part of a keyframe. The report contains counts only.

### From 0.9.6

- **Consecutive damaged keyframes.** If video packets keep arriving and the decoder stops, VeoVeo can keep the current view and a backup decoder ready through a second keyframe interval. This avoids an extra reconnect when a good frame arrives. Frames missing from the camera stream can still cause a pause and cannot be restored.

### From 0.9.5

- **Live recovery.** When packets arrive but decoding stalls, the viewer can try another decoder on the same shared feed. It keeps the first view that resumes with moving video and the requested audio. A damaged keyframe can still cause a brief pause.
- **Compare RTSP.** Local administrators can compare a second camera stream with the recorder feed for one minute in **Camera options → Diagnostics**. Only counts appear in the report. [What the results mean](docs/TROUBLESHOOTING.md#compare-the-camera-with-the-recorder)
- **People.** Weaker detections now need a change near the person. Strong detections can qualify even when someone stands still. When possible, Gemma gets a clear view of the person away from the edge of the frame. [How it works](docs/LOCAL-AI.md#people)

### From 0.9.4

- **Live video.** If an H.264 keyframe is damaged, a connected viewer gives the decoder time to show the next complete keyframe. If playback stays frozen, the viewer can reconnect while fallback video loads. The camera keeps its recording settings.
- **Input diagnostics.** Open **Camera options → Diagnostics** to compare missing RTP packets at the recorder with frame delivery in your browser. [How to check a freeze](docs/TROUBLESHOOTING.md)
- **Parked cars.** The detector checks for displacement and remembers stable vehicle positions for up to 24 hours in memory. Gemma receives a crop of the subject. This reduces background mentions in new events. Existing labels and recordings stay unchanged. [How the filter works](docs/LOCAL-AI.md)

### From 0.9.3

- **Recording continuity.** VeoVeo checks for new frames after a slow file close and retries brief disconnections sooner. If recent files show repeated timestamps followed by jumps and overlapping segments, it can use the recorder's packet arrival times for that camera on the next connection. Existing files stay untouched.
- **Camera recovery.** The recorder gets priority while a camera reconnects. Open **Camera options → Diagnostics → Check recording** to check for gaps and sample the latest saved video and audio.
- **Moving vehicles.** VeoVeo compares snapshots to limit alerts for parked cars. Clips can include up to 20 seconds of footage after motion ends to account for a delayed main stream.
- **Saved descriptions.** Gemma can pause during recording delays and resume when recording recovers. **Settings → Local AI** shows the time spent on a description, queued work and how many descriptions were saved. Open **Events → With description** to review the results.

### From 0.9.0

- **Local labels.** YOLOX-Nano checks a few snapshots from new motion events. Find detections in **Recent activity** and filter **Activity** by category. The recorder keeps your chosen video resolution and audio settings.
- **Optional descriptions and face matching.** Gemma 4 E2B can describe a scene in Spanish. With consent, you can register people and see possible matches. A description can suggest a delivery. Check the video before relying on a label, name or description.
- **Recording takes priority.** The analysis process can pause or skip events when the recorder is busy. Turn on **Alerts on this device** for brief notices while **Live view** is open. [Local AI guide](docs/LOCAL-AI.md)

### From 0.8.20

- **Live recovery.** VeoVeo watches for stalled video frames and audio packets. It reconnects the affected camera and keeps your selected stream and audio focus. If it needs the recorder relay, it checks for moving video and a live audio track when configured before returning to the shared feed.
- **Recording.** A camera clock reset or delayed disk check is less likely to cause an unnecessary restart. After a verified recording stops, the recorder retries promptly and backs off if the camera stays offline.
- **Camera options → Diagnostics.** The recorder's reconnect count is cumulative. New interruptions show the time of the last attempt and how long it took to resume writing. **Last WebRTC recovery** measures the gap between displayed frames on this device. [How to test recovery](docs/VALIDATION.md#0820-recording-and-live-recovery)

### From 0.8.19

- **Update notices.** VeoVeo checks your release channel every six hours, even when the dashboard is closed. The administrator sees a notice in the dashboard when a newer version is available.
- **You choose when to restart.** Select **Install now** to review the version and confirm installation. **Later** reminds you in 24 hours in this browser. You can still install from Settings at any time. [How update notices work](docs/UPDATES.md#update-notices)

### From 0.8.18

- **Faster live view.** Up to four cameras start together as soon as you sign in. Recent activity and the timeline load separately. Open **Camera options → Diagnostics → First frame** to check loading time for each camera.
- **Quicker reconnections.** If one live feed stops sending video, VeoVeo checks it and reconnects that camera independently. If the network returns while the viewer is using HLS, the automatic setting can retry WebRTC right away. [How we tested startup and recovery](docs/VALIDATION.md#0818-live-view-startup-and-recovery)

### From 0.8.17

- **Playback of older recordings.** Some fragmented MP4 files tell the player to hold the first frame too long. One camera can look frozen while the others move ahead. VeoVeo corrects that timing as it reads the recording. The saved file stays unchanged.
- **Try the same time again.** Open the grid in **Live view**, choose **Find recording** and select the affected date and time. Press **Play** to compare all four views. [How to check the fix](docs/VALIDATION.md#0817-first-frame-timing)

### From 0.8.16

- **Seeking in Safari.** Choose a date and time in **Live view** and press **Play**. VeoVeo prepares short, seekable windows in flat MP4 format using the original video and any recorded audio. Your saved recordings stay unchanged.
- **Automatic recovery.** If one picture freezes while the clock keeps moving, VeoVeo reloads that camera at the shared playback time. The other three views stay open. [How to test playback](docs/VALIDATION.md#0816-safari-playback-and-stalled-video)

### From 0.8.15

- **Four-camera playback.** Open **Live view**, choose the grid and click the timeline or use **Find recording** to pick a date and time. Press **Play** to watch the cameras together. Each tile reads its recording independently, even while a clip is being exported.
- **Recovery during playback.** A camera retries a temporary read failure even while paused. A time with no indexed recording has its own message. The other cameras continue playing.

### From 0.8.14

- **Automatic tsnet updates.** When remote access is active, VeoVeo verifies new stable components and waits for two minutes without remote traffic before switching. If the new component fails to start, VeoVeo restores the previous version. Local viewing and recording continue.
- **Update controls.** The local administrator can see the installed version and last check under **Settings → Remote access → Tailscale updates**. With automatic updates off, **Check for updates** only checks availability. Turn automatic updates back on to install. [How updates work](docs/UPDATES.md#optional-tailscale-component)

### From 0.8.13

- **Private remote viewing.** The Synology recorder can join your Tailscale network as a separate device. Access starts off. Your Tailscale rules control which devices can reach it, and your VeoVeo account still controls sign-in.
- **Four-camera playback.** In a local WebKit test, four simulated 1520p cameras streamed together through two isolated Tailscale nodes. The target is less than one second of delay. Actual performance depends on your cameras, home upload, connection path and phone. [Test details](docs/VALIDATION.md#0813-remote-access-on-synology)

### From 0.8.12

- **Synology installer.** One SPK includes the runtime, detects a single private LAN automatically and creates your account in the DSM wizard.
- **Full screen.** Move the pointer or tap to reveal **Fit** and **Fill**. The selected option stays highlighted. **Fit** shows the entire frame and puts shared margins outside the grid. **Fill** covers the display and keeps the top-left timestamp visible, cropping the right or bottom edge when needed. Switching views preserves the live connections and leaves recordings unchanged. Press **Esc** or choose **Exit** to return.

[Release notes](https://github.com/galdo320/VeoVeo/releases/tag/v0.9.20) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Roadmap](ROADMAP.md)

## Explore VeoVeo

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/light.jpg">
  <img alt="VeoVeo live view with four sample cameras, recent activity and a recording timeline" src="docs/screenshots/live.jpg" width="100%">
</picture>

**Try it without cameras.** [Download the demo HTML file](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Demo.html) and open it in a browser. Switch layouts, scrub the timeline and change themes offline. The screenshots and demo use sample pictures and simulated detections. Only an installed recorder can run [local AI](docs/LOCAL-AI.md).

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

Pick a day in **Activity** or jump straight from recent activity to playback. Grouping starts automatically at 30 results unless you choose a different view. Hours follow the recorder’s time zone. The archive shows up to 500 matches. Narrow a busy day by camera or use the timeline to reach earlier recordings. Drag along the timeline to preview a recording before releasing. The viewer remembers the selected camera's audio when you jump between recordings and return to live.

![Events grouped by recorder day in gallery view](docs/screenshots/events.jpg)

Choose **Export clip**, set the start and duration, then select **Prepare MP4 → Download MP4**. Each clip can cover up to 15 continuous minutes and ends at a recording gap. Keep a separate copy of anything important.

### Check cameras and storage

| Cameras | Storage |
| --- | --- |
| [![Camera cards with live status and profile details](docs/screenshots/cameras.jpg)](docs/screenshots/cameras.jpg) | [![Volume use, recording estimates and retention settings](docs/screenshots/storage.jpg)](docs/screenshots/storage.jpg) |
| Inspect stream profiles, check the last completed file and export a CSV inventory. | Review volume usage and daily estimates. Choose a cleanup policy and protect important events. |

## Under the hood

Python, SQLite, FFmpeg and NumPy handle recording, motion and storage. MediaMTX and a local UDP relay start with the project. The browser interface uses HTML, CSS and JavaScript and supports English and Spanish. GitHub hosts the downloads and answers update checks.

The optional remote component uses Tailscale's official [tsnet Go library](https://tailscale.com/docs/features/tsnet). VeoVeo builds and tests the integration independently and distributes [signed component updates](docs/UPDATES.md#optional-tailscale-component) separately from application updates. Use of the library does not imply endorsement by Tailscale.

[Architecture](docs/ARCHITECTURE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Validation and limits](docs/VALIDATION.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

[![Verify VeoVeo](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml)

Third-party notices cover [HLS.js](web/vendor/hls-LICENSE.txt), [Inter](web/vendor/inter-LICENSE.txt) and [Lucide](web/vendor/lucide-LICENSE.txt). A license for the original project code has yet to be selected.
