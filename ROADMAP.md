# VeoVeo roadmap

VeoVeo is in preview. [Downloads](https://github.com/galdo320/VeoVeo/releases) lists available installers. [Validation notes](docs/VALIDATION.md) describe what has been tested and where more evidence is needed.

## Current preview

**0.9.22 · Recording accuracy, motion alerts and mobile viewing**

The recorder checks video arrival times against file boundaries so a slow write does not shift an entire minute. Motion detection can use the clear part of a picture above damaged rows. Activity can recover a picture from the matching event when footage is available.

The separate iPhone and iPad project has simulator coverage for live audio, synchronized review and clip export. Use Safari on your phone or tablet for the public preview.

The 0.9.21 source tag remains available for developers. Its recorder installers were held back for additional timing and motion fixes. If you use 0.9.20, update directly to 0.9.22. The Apple TV preview built with 0.9.21 is compatible.

## Planned

| Milestone | Focus | How we will check it |
| --- | --- | --- |
| **Next feature preview** | Notifications, widgets and family access | Verify per-camera permissions, revocation and what appears on a locked screen. |
| **0.9.23** | Mac performance | Compare recording continuity, CPU and memory on Intel and Apple silicon hardware. |
| **0.9.24** | Security, recovery and extended testing | Exercise updates, restarts, interrupted connections, low disk space and backup restoration. |
| **1.0** | First stable release | Publish a supported device matrix after extended tests with multiple camera brands, accessibility checks and independent review. |

## Recent previews

| Milestone | Work delivered |
| --- | --- |
| **0.9.20** | Activity picture checks and playback fixes. The wider interface redesign continues across devices. |
| **0.9.19** | Shared playback timing and local AI descriptions, including checks for brake lights at night. |
| **0.9.18** | Recovery from frozen video, damaged H.264 frames and reconnects. |

Milestones can change as testing uncovers problems. To report a timing issue, include the platform, camera model, codec, playback speed and whether it also happens live. Leave out addresses, account details and private footage.
