# VeoVeo

Signed application updates for VeoVeo, previously called NasCam. VeoVeo is a local network video recorder for ONVIF and RTSP cameras. Its browser interface is available in English and Spanish.

This repository is the **update channel for existing installations**. The source archives that GitHub generates from this repository contain channel information only. Use the update panel on your recorder to install a release.

## Connect the channel once

1. Sign in to your recorder as an administrator and open **Settings → Updates**.
2. Enter the repository and fingerprint below. Compare the fingerprint against the value supplied directly by the publisher before trusting the source.
3. Select **Review source → Trust and check**. The recorder verifies the public key before saving the source.
4. Review the available version. Choose **Install** and then **Install now** when a brief interruption to live video and recording is acceptable. Keep the recorder powered on until the panel reconnects.

**Repository**

```text
galdo320/VeoVeo
```

**SHA-256 of the public signing key file**

```text
cba60f9dbf626463dd968e754eaaa20691e325cf6bab7219b836c2c65e4a17c5
```

## Future updates

Use **Settings → Updates → Check for updates**. Review and confirm each installation. A compatible update preserves the recorder configuration and existing footage. Keep separate backups of your configuration, camera key and important recordings.

The [latest stable release](https://github.com/galdo320/VeoVeo/releases/latest) contains the application ZIP, its detached RSA signature and the public signing key. The filenames retain the original `NasCam-App-` prefix for compatibility with installed version 0.6.0. The release is intended for an existing runtime with the built-in updater.

## Live view

Select **Maximum** in a camera's quality menu to use the highest-resolution saved profile and reconnect to it automatically. Select **Auto** for adaptive playback. Changing the viewer quality leaves the recording stream unchanged. Camera codec support and network conditions affect playback.
