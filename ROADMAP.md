# VeoVeo roadmap

The milestones below describe the intended order of work. This source tree covers the 0.9 preview series. The 1.0 validation work is still in progress. Dates and hardware support depend on testing.

| Milestone | What changes for the user | Evidence needed |
| --- | --- | --- |
| **0.8 · Preview** | One project per installation, integrated WebRTC and HLS, browser updates, desktop launchers and a Synology setup assistant | Repeated first installs and migrations on real DSM, macOS and Windows systems. Verify local playback, audio, updates and recovery. |
| **0.9 · Local AI and hardware acceleration** | Optional on-device detection and supported hardware decoding. Keep recording when the detector stops. | Compare accuracy and false alarms on consented samples. Measure CPU, memory, dropped frames and thermals. Prove CPU fallback and model disablement. |
| **1.0 · Stable recorder** | Supported platform matrix, predictable upgrades and documented backup restoration | Long-running tests across camera vendors, reboot and disk pressure recovery, verified restores, accessibility checks and independent review. |
| **1.1 · Native mobile clients** | iOS and Android apps for viewing, events and clip export | A versioned client API, private pairing, device-specific session revocation and tests on physical phones and tablets. |

## Design priorities

Recording takes priority over live viewing, thumbnails and analysis. Future detection workers should consume bounded samples, release resources under pressure and record model provenance with each event. Hardware acceleration should be opt-in until fallback is proven. Browser access remains available as native apps are developed.

Useful field reports include the platform, camera model, codec, number of active streams, browser, playback mode and whether a failure also affected recordings. Omit camera URLs, addresses, logins and footage.
