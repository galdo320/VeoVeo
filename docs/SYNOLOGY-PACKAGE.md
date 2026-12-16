# Install VeoVeo on Synology

**[Download VeoVeo-0.8.12-0015-x86_64.spk](https://github.com/galdo320/VeoVeo/releases/download/v0.8.12/VeoVeo-0.8.12-0015-x86_64.spk)** · 269 MiB · Preview for first installations

**Already recording?** Keep your current installation and use the [dashboard updater](UPDATES.md) for compatible 0.8 releases. This SPK starts a new recorder and cannot import an existing project. See the [0.7 migration guide](MIGRATION.md) for older systems.

## Before you start

- Check your model for an Intel or AMD x86-64 processor. ARM models cannot run this SPK. You need DSM 7.2.1-69057 or later and a local DSM administrator account.
- Open **Package Center**. Install or start **Container Manager** version 20.10.23-1432 or later. Choose a volume with room for the container images and recordings.
- Use a trusted private IPv4 LAN with a subnet prefix from /16 through /30. The dashboard uses TCP 8099 and WebRTC uses UDP 8189. Leave both available on the NAS. Keep router port forwarding off.
- Allow time to upload the file, import the two bundled Linux images and start nine services. The package handles these steps locally. [Validation details](VALIDATION.md)

## Install

1. Download the SPK above and keep it intact. To check it, download [Verify-VeoVeo.html](https://github.com/galdo320/VeoVeo/releases/download/v0.8.12/Verify-VeoVeo.html), open it on your computer and select the SPK. The verifier runs offline. Look for **Signature verified**. The signature identifies the VeoVeo publisher. DSM checks third-party packages separately. If verification fails or DSM rejects the file, stop and keep your trust settings unchanged.
2. In DSM, select **Package Center → Manual Install → Browse**, choose the SPK and continue. Review the third-party notice and select a volume if prompted.
3. Under **Create your VeoVeo administrator**, choose a username with 3–32 ASCII letters, digits, dots, underscores or hyphens. Start with a letter or digit. Choose a separate password of 12–128 characters without leading or trailing spaces. Confirm it.
4. Leave **NAS IPv4 address** blank for automatic setup. If several private addresses are active, enter the private address you use for DSM. Keep **Run after installation** enabled and finish.
5. Open **VeoVeo** in Package Center. Sign in with your new account. There is no setup code. Choose **Settings → Download recovery file** and confirm your password. Keep `VeoVeo-Recovery.txt` private and outside the NAS. Anyone with it can reset your account.

The package selects the address at installation. Keep it stable. From another device on that same subnet, use the NAS address with port 8099, for example `http://192.168.1.20:8099`. Leave the optional project ZIP and its HTML setup assistant out of this installation.

## Check a camera

Choose **Add camera → Discover**, enter the camera credentials, select an H.264 profile with audio and choose **Verify & add**. Manual RTSP setup is also available.

Select **Maximum** and **Automatic · WebRTC first**. Enable sound and check the active transport, resolution and audio traffic in **Camera options → Diagnostics**. Play a recent recording on the timeline.

## Manage your account

- **Settings → Username and password** lets you change either or both. Confirm your current password. Leave both new password fields blank to change only the username. Your recovery file remains valid.
- **Forgot password?** accepts your saved recovery file. Enter a username and new password, then choose **Save new details**. Sign in and download a new file. The previous file is now invalid.

Both actions sign you out on all devices and preserve cameras and recordings.

## Updates and troubleshooting

Use **Settings → Updates → Check for updates** for compatible signed application releases. Choose **Install now** when ready for a brief restart. Package or base image changes require a compatible SPK.

DSM displays **VeoVeo** under package ID `VeoVeoNVR`. Data lives under `/var/packages/VeoVeoNVR/var/recorder`. If setup reports existing data or a port conflict, cancel and keep files and services intact. Check port mappings in **Container Manager → Container**, including stopped containers. For startup errors, review **Container Manager → Project → veoveo-nvr** logs.


## Verify the download independently

The release includes the SPK, a detached RSA signature, the publisher's public key and SHA-256 checksums. The [offline verifier](https://github.com/galdo320/VeoVeo/releases/download/v0.8.12/Verify-VeoVeo.html) includes instructions for an optional OpenSSL check.

- SPK SHA-256 `d6158833af2aa4e0aac92297fdb036fc70c7e48ca765243cbc08b73cfee719fe`
- Public key file SHA-256 `cba60f9dbf626463dd968e754eaaa20691e325cf6bab7219b836c2c65e4a17c5`

The optional [third-party archive](https://github.com/galdo320/VeoVeo/releases/download/v0.8.12/VeoVeo-Synology-Sources-0.8.12.tar) contains Debian source packages, CPython, NumPy, MediaMTX, hls.js and notices. See the included README and manifests for build references, versions and upstream links.
