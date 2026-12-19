# Install VeoVeo on Synology

**[Download VeoVeo-0.8.15-0018-x86_64.spk](https://github.com/galdo320/VeoVeo/releases/download/v0.8.15/VeoVeo-0.8.15-0018-x86_64.spk)** · Preview for first installations

**Already recording?** Keep your current installation and use the [dashboard updater](UPDATES.md) for compatible 0.8 releases. This SPK starts a new recorder and cannot import an existing project. See the [0.7 migration guide](MIGRATION.md) for older systems.

## Before you start

- Check your model for an Intel or AMD x86-64 processor. ARM models cannot run this SPK. You need DSM 7.2.1-69057 or later and a local DSM administrator account.
- Open **Package Center**. Install or start **Container Manager** version 20.10.23-1432 or later. Choose a volume with room for the container images and recordings.
- Use a trusted private IPv4 LAN with a subnet prefix from /16 through /30. The dashboard uses TCP 8099 and WebRTC uses UDP 8189. Leave both available on the NAS. Keep router port forwarding off.
- Allow time to upload the file, import the two bundled Linux images and start nine services. The package handles these steps locally. [Validation details](VALIDATION.md)

## Install

1. Download the SPK above and keep it intact. To check it, download [Verify-VeoVeo.html](https://github.com/galdo320/VeoVeo/releases/download/v0.8.15/Verify-VeoVeo.html), open it on your computer and select the SPK. The verifier runs offline. Look for **Signature verified**. The signature identifies the VeoVeo publisher. DSM checks third-party packages separately. If verification fails or DSM rejects the file, stop and keep your trust settings unchanged.
2. In DSM, select **Package Center → Manual Install → Browse**, choose the SPK and continue. Review the third-party notice and select a volume if prompted.
3. Under **Create your VeoVeo administrator**, choose a username with 3–32 ASCII letters, digits, dots, underscores or hyphens. Start with a letter or digit. Choose a separate password of 12–128 characters without leading or trailing spaces. Confirm it.
4. Leave **NAS IPv4 address** blank for automatic setup. If several private addresses are active, enter the private address you use for DSM. Keep **Run after installation** enabled and finish.
5. Open **VeoVeo** in Package Center. Sign in with your new account. There is no setup code. Choose **Settings → Download recovery file** and confirm your password. Keep `VeoVeo-Recovery.txt` private and outside the NAS. Anyone with it can reset your account.

The package selects the address at installation. Keep it stable. From another device on that same subnet, use the NAS address with port 8099, for example `http://192.168.1.20:8099`. Leave the optional project ZIP and its HTML setup assistant out of this installation.

## Check a camera

Choose **Add camera → Discover**, enter the camera credentials, select an H.264 profile with audio and choose **Verify & add**. Manual RTSP setup is also available.

Leave **Settings → Live video on this device → Automatic · WebRTC first** selected. For sound, choose **Main · Recording** on that camera and tap its speaker. **Maximum** can select a video-only profile when the largest resolution differs from your main stream. Check the active transport, displayed resolution and audio traffic in **Camera options → Diagnostics**. Play a recent recording on the timeline.

## Optional remote access on iPhone

Remote access starts off. The SPK handles local viewing and recording without Tailscale. If you already have a compatible SPK, install **0.8.15** from the dashboard for the playback fix and automatic updates to the remote component. The app update restarts recorder services briefly. The version in VeoVeo Settings can differ from the package version shown in DSM.

1. Install [Tailscale for iOS](https://tailscale.com/docs/install/ios) and connect the iPhone to your private network.
2. On the recorder's LAN, sign in to VeoVeo as administrator. Choose **Settings → Remote access → Enable Tailscale**. The recorder needs internet access to download and verify the component from GitHub. Choose **Sign in to Tailscale** and authorize the new **veoveo** device on the same network.
3. Choose **Copy address**. Open this address in Safari while connected to Tailscale and sign in to VeoVeo. The address belongs to VeoVeo. Any Tailscale package already installed on your NAS keeps its own address and settings.

Once you have enabled remote access, **Automatic updates** is on by default under **Settings → Remote access → Tailscale updates**. VeoVeo checks every 24 hours and waits for two minutes without remote traffic before installing a verified stable component. Only the remote component restarts. Recording continues. [Component update guide](UPDATES.md#optional-tailscale-component)

The private network needs TCP 8099 for the dashboard and UDP 8189 for WebRTC. Keep router port forwarding off. See the [iPhone guide](TAILSCALE.md) for four-camera playback, sound, troubleshooting and disabling access.

## Manage your account

- **Settings → Username and password** lets you change either or both. Confirm your current password. Leave both new password fields blank to change only the username. Your recovery file remains valid.
- **Forgot password?** accepts your saved recovery file. Enter a username and new password, then choose **Save new details**. Sign in and download a new file. The previous file is now invalid.

Both actions sign you out on all devices and preserve cameras and recordings.

## Updates and troubleshooting

Use **Settings → Updates → Check for updates** for compatible signed application releases. Choose **Install now** when ready for a brief restart. Package or base image changes require a compatible SPK.

DSM displays **VeoVeo** under package ID `VeoVeoNVR`. Data lives under `/var/packages/VeoVeoNVR/var/recorder`. If setup reports existing data or a port conflict, cancel and keep files and services intact. Check port mappings in **Container Manager → Container**, including stopped containers. For startup errors, review **Container Manager → Project → veoveo-nvr** logs.

## Verify the download independently

The release includes the SPK, a detached RSA signature, the publisher's public key and SHA-256 checksums. The [offline verifier](https://github.com/galdo320/VeoVeo/releases/download/v0.8.15/Verify-VeoVeo.html) includes instructions for an optional OpenSSL check.

- SPK SHA-256 `02eb40e74d907a2de75b6100605b03638f97dc7083f8db70bc7c5b8a24517fde`
- Public key file SHA-256 `cba60f9dbf626463dd968e754eaaa20691e325cf6bab7219b836c2c65e4a17c5`

The optional [third-party archive](https://github.com/galdo320/VeoVeo/releases/download/v0.8.15/VeoVeo-Synology-Sources-0.8.15.tar) contains Debian source packages, CPython, NumPy, MediaMTX, hls.js and notices. See the included README and manifests for build references, versions and upstream links.
