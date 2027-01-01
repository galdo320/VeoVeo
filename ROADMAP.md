# VeoVeo roadmap

VeoVeo is in preview. [Downloads](https://github.com/galdo320/VeoVeo/releases) lists available installers. [Validation notes](docs/VALIDATION.md) describe what has been tested and where more evidence is needed.

## Current preview

**0.9.26 · Faster live view startup**

When a viewer joins a high-bitrate camera, the recorder can send a larger recent group of clean frames immediately. The extra buffer applies only while that viewer joins. Existing recorders can use **Settings → Updates**. New installations start with the [current platform kits](docs/INSTALL.md).

The separate Apple TV test build prepares the camera grid earlier and distinguishes a pending first picture from a lost connection. It is distributed separately through Xcode. The public recorder update does not install Apple TV software.

The iPhone and iPad project has simulator coverage for live audio, synchronized review and clip export. Use Safari on your phone or tablet for the public preview.

## Planned

| Milestone | Focus | How we will check it |
| --- | --- | --- |
| **Next feature preview** | Notifications, widgets and family access | Verify per-camera permissions, revocation and what appears on a locked screen. |
| **Mac performance** | Intel and Apple silicon | Compare recording continuity, CPU and memory on both hardware families. |
| **Reliability** | Security, recovery and extended testing | Exercise updates, restarts, interrupted connections, low disk space and backup restoration. |
| **1.0** | First stable release | Publish a supported device matrix after extended tests with multiple camera brands, accessibility checks and independent review. |

## Recent previews

| Milestone | Work delivered |
| --- | --- |
| **0.9.22** | Recording time accuracy, motion alerts and recovery of activity pictures from matching footage. |
| **0.9.20** | Activity picture checks and playback fixes. The wider interface redesign continues across devices. |
| **0.9.19** | Shared playback timing and local AI descriptions, including checks for brake lights at night. |
| **0.9.18** | Recovery from frozen video, damaged H.264 frames and reconnects. |

Milestones can change as testing uncovers problems. To report a timing issue, include the platform, camera model, codec, playback speed and whether it also happens live. Leave out addresses, account details and private footage.
