# Install VeoVeo

[VeoVeo](../README.md) · [Downloads](../README.md#downloads) · [Español](ES.md)

**[Download VeoVeo for Synology · 0.9.20 preview](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-0044-x86_64.spk)**
One `.spk` file for a new installation on an Intel or AMD **x86-64** NAS. Keep the file intact.

**Already using the VeoVeo package?** Use **Settings → Updates → Check for updates → Install → Install now**. Keep your existing installation in place. Recording pauses briefly while the services restart. [Update and rollback guide](UPDATES.md) · [Moving from 0.7](MIGRATION.md)

## Synology NAS

You need DSM **7.2.1-69057** or later, **Container Manager 20.10.23-1432** or later, space for recordings and a trusted private LAN. Reserve TCP 8099 and UDP 8189 on the NAS. This SPK supports x86-64 only.

1. **Get ready.** Sign in to DSM as a local administrator. In **Package Center**, install or start **Container Manager**. To check the downloaded package, open the [offline verifier](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/Verify-VeoVeo.html) on your computer and select the SPK. Look for **Signature verified**.
2. **Install one file.** In **Package Center → Manual Install**, select `VeoVeo-0.9.20-0044-x86_64.spk`. Review the third-party notice and choose a volume with space for your video.
3. **Create your VeoVeo account.** Enter a username and a separate password of at least 12 characters. Confirm it. Leave **NAS IPv4 address** blank on a single private LAN. Keep **Run after installation** enabled and finish.
4. **Open VeoVeo** from Package Center and sign in. Save your recovery file in **Settings**, then [add your first camera](#add-a-camera-and-verify-recording). Other devices on the same subnet can use the NAS address with port 8099.

The package includes the dashboard, recording and motion services, discovery, storage manager, updater and WebRTC. It loads both images locally and creates the project for you. You can skip the ZIP, terminal, setup code and network files.

**¿Lo vas a instalar en tu Synology?** Para una instalación nueva, descarga solo el [instalador para DSM](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-0044-x86_64.spk). En un NAS x86-64 con DSM 7.2.1 o posterior, abre **Centro de paquetes**, instala **Container Manager** y elige **Instalación manual**. Selecciona el `.spk` sin descomprimirlo. Crea tu cuenta de VeoVeo y abre la app. Si ya estás grabando, usa **Ajustes → Actualizaciones** en VeoVeo. Conserva tu instalación actual.

## Connect another screen

- **From your phone, tablet or computer**, try [Open VeoVeo on this network](http://veoveo.local:8099/) after setting up the recorder. If the link does not work, open **Settings → Link a device → Open on a phone or tablet** on the recorder and scan its QR code. The recorder address also works directly.
- **On Mac**, choose **Other recorder** and select the address you recognize. **On a paired test build for Apple TV**, choose the recorder with the remote. Allow local network access. You can also enter just the NAS IP on your home network.
- **To sign in without typing a password on the new screen**, select **Use another device** or choose the recorder on Apple TV. Scan the code with your phone, or enter its eight digits in **Settings → Link a device** on a signed-in administrator's screen. Compare both codes, select the access period under **Allow access for**, then choose **Allow viewing**. You can revoke a screen there at any time.
- **To add cameras**, use the administrator dashboard. Open **Add camera → Discover** and pick a camera. Use **Manual setup** if it does not appear. [Step-by-step guide in Spanish](CONECTAR.md)

Only use local HTTP on a network you trust. Discovery works on compatible local networks and does not sign you in. A linked screen can see and listen to live video, view activity and save clips. Choose 15 minutes, 1 hour, 12 hours, 1 day, 7 days or 30 days. The default is 30 days. Clips already saved on that screen stay there when access ends. It cannot manage cameras, users, updates or storage.

[Compatibility and troubleshooting](SYNOLOGY-PACKAGE.md) · [What was tested](VALIDATION.md) · [Optional manual project for Container Manager](SYNOLOGY.md)

## Watch from your iPhone away from home

**Optional on compatible Synology SPK installations.** Remote access starts off. Installing VeoVeo does not connect your recorder to Tailscale. To enable it, start on the recorder's local network.

1. [Install Tailscale on the iPhone](https://tailscale.com/docs/install/ios) and connect to your private network.
2. In VeoVeo, sign in as the administrator. Choose **Settings → Remote access → Enable Tailscale**. The recorder downloads and verifies the component from GitHub. Select **Sign in to Tailscale** and authorize **veoveo** on the same network as the iPhone.
3. Choose **Copy address** and open that address in Safari with Tailscale connected. **VeoVeo has its own private address.** Your existing NAS Tailscale installation stays unchanged. Keep router port forwarding off.
4. Sign in to VeoVeo and open **Live view**. For four 1520p cameras with sound, use each camera's 1520p H.264 main stream with audio. The grid starts muted. Tap a speaker to listen to one camera at a time.

Once connected, leave **Automatic updates** on under **Settings → Remote access**. VeoVeo checks daily for compatible stable versions of tsnet. Only the remote component restarts during these updates. Recording continues.

[iPhone setup and troubleshooting](TAILSCALE.md) · [Local latency measurements and limits](VALIDATION.md#0813-remote-access-on-synology)

## Mac app · 0.9.20 preview

This preview targets **macOS 12 Monterey or later** on Intel and Apple silicon. The app is signed locally for testing. Apple distribution signing, notarization and a performance check on a 2015 Intel Mac are pending. If macOS blocks the download, keep your security settings in place. The Docker kits below remain available.

1. Download and unzip **[VeoVeo-0.9.20-macOS-universal.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-universal.zip)** and open **VeoVeo.app**. It includes the recorder, viewer, media tools and local AI engine. You can skip Docker, Terminal and the developer source archive.
2. Choose **This Mac → Test this Mac with 4 cameras** to check performance with built-in test signals. Keep the window visible. The test uses a temporary account and deletes its own recordings afterward.
3. Choose **This Mac → Open recorder** to create a local account and add your cameras. Keep the app running to record. The local recorder is accessible only on this Mac. To watch an existing VeoVeo installation, choose **Other recorder** and enter the address you use in Safari. That recorder keeps its own version, videos and models.

[Guía de instalación, prueba y modelos en español](../macos/README.md) · [Developer build instructions](../macos/BUILD.md) · [Media sources](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-media-sources.zip)

## Docker downloads for Mac and Windows · 0.9.20

| Recorder | Download | Install first |
| --- | --- | --- |
| Mac | [VeoVeo-Mac-0.9.20.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Mac-0.9.20.zip) | [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/) |
| Windows | [VeoVeo-Windows-0.9.20.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Windows-0.9.20.zip) | [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) |

The first desktop build needs internet access and can take several minutes. Only the computer that records your cameras needs the ZIP.

1. Install and open **Docker Desktop**. Wait for the engine to start. On Windows, use Linux containers.
2. Extract your ZIP to a private folder with enough disk space. Open the extracted `VeoVeo` folder. Keep it in place.
3. On **Mac**, double-click **Start VeoVeo.command**. On **Windows**, double-click **Start VeoVeo.cmd**. Leave the window open while the project builds. The launcher opens the browser and selects the setup file.
4. Continue with [first sign-in for ZIP installations](#first-sign-in-for-zip-installations). Reopen the dashboard on the same computer at [127.0.0.1:8099](http://127.0.0.1:8099/). Keep the computer awake and Docker Desktop running to record. [Desktop troubleshooting](DESKTOP.md#if-startup-stops)

## First sign-in for ZIP installations

These steps apply to the Docker downloads. The native Mac preview creates the account in its own window.

The first start of a new ZIP installation creates **setup/VeoVeo-Setup.txt** inside the project folder. Open it in File Station on the NAS, Finder on Mac or File Explorer on Windows. Copy the one-time code into the welcome screen and choose a VeoVeo password with at least 12 characters. Setup signs you in automatically. Use **admin** for subsequent sign-ins. You can change both fields later in **Settings → Username and password**. If the dashboard offers a recovery file, keep it private.

## Add a camera and verify recording

1. Enable RTSP or ONVIF on the camera. Choose **Add camera → Discover** and select the camera. Use the camera's local streaming credentials. If discovery finds nothing, use **Manual setup** with its RTSP or RTSPS address.
2. For WebRTC with sound, use a main H.264 stream with audio and select **Record audio when available**. A lower-resolution secondary stream is optional for motion detection and snapshots.
   - **ONVIF or Aqara** — Choose **Detect streams**, select the recording profile, name the camera and click **Verify & add**.
   - **Manual RTSP or RTSPS** — Enter the main stream URL and name. Click **Test connection**, then **Add camera**. If you entered additional live streams, choose the recording profile and click **Verify & add**.
3. In **Live view**, check the resolution on the camera tile. Tap its speaker to listen. For automatic WebRTC recovery, keep **Settings → Live video on this device → Automatic · WebRTC first** selected.
4. Once a recording file closes, open that camera's **… → Diagnostics → Check recording**. Play a recent minute with sound. Check the recorder clock and adjust the free-space reserve under **Storage**.

## Find people, vehicles and animals with local AI

**Optional and off by default.** Install VeoVeo as usual. You can start with object detection alone. The recorder runs the models locally and needs internet access to download them.

1. On the local network, sign in as the VeoVeo administrator. In **Live view → … → Camera settings**, check **Motion detection** on each camera you want to use.
2. Go to **Settings → Local AI → Download detection tools**. Wait for **Ready**, then turn on **Object detection**. This uses up to 103 MB of downloads. Changing AI settings requires no recorder restart.
3. After new motion ends, open **Activity** and choose **People**, **Vehicles** or **Animals**. Open a clip to check the result. Existing recordings stay as they are.

For optional descriptions, choose **Gemma 4 E2B** (about 3.91 GB) or **E4B** (about 6.15 GB) on a compatible Linux x86-64 recorder or in the native Mac preview. Pick English or Spanish, choose your region and save. Downloading another model keeps both. In 0.9.20, **Settings → Local AI** shows how much space each uses and lets you delete an inactive model. **Face matching** is separate and requires consent from each person you register. [Setup, privacy, hardware requirements and limits](LOCAL-AI.md)

<details>
<summary>Which other files are on the release page?</summary>

- **VeoVeo-App** files are for the built-in updater. **SHA256SUMS.txt** lists checksums. The SPK signature and public key are also available for independent checks.
- **VeoVeo-GemmaRuntime** is the optional program that generates descriptions. The dashboard handles downloads. The [runtime notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-GemmaRuntime-Notices.txt) list its dependencies.
- **VeoVeo-Tailscale** and **VeoVeo-TSVerify** files include the optional remote component, its update verifier and their dependency notices. VeoVeo downloads what it needs automatically. The separate `tsnet-stable-1` prerelease supplies updates to the recorder. For a first installation, download the SPK above. [Component notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Tailscale-Notices.txt) · [Verifier notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-TSVerify-Notices.txt)
- **VeoVeo-Synology-Setup.html** belongs to the optional manual [Synology ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Synology-0.9.20.zip).
- The [Synology Sources archive](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Synology-Sources-0.9.20.tar) contains third-party sources and notices. GitHub's **Source code** links contain the VeoVeo project. These are optional developer downloads.

</details>
