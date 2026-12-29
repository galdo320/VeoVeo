# VeoVeo roadmap

VeoVeo is in preview. [Downloads](https://github.com/galdo320/VeoVeo/releases) lists available installers. [Validation notes](docs/VALIDATION.md) describe what has been tested and where more evidence is needed.

## Current preview

**0.9.21 · Recording accuracy and mobile viewing**

The recorder keeps a shared timeline through brief transport delays. Activity can recover a damaged picture from the matching event when footage is available. The native iPhone and iPad project has simulator coverage for live audio, synchronized review and clip export. It is a separate test build. Use Safari on your phone or tablet for the public preview.

## Planned

| Milestone | Focus | How we will check it |
| --- | --- | --- |
| **0.9.22** | Notifications, widgets and family access | Verify per-camera permissions, revocation and what appears on a locked screen. |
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
