# VeoVeo 0.8.0 preview validation

This is a functional review of the recorder, packaging and update path. All local data was disposable. The preview still requires field testing on real hardware.

## Reproduced locally

| Area | Evidence |
| --- | --- |
| Application | 173 automated tests passed, including worker recovery, recording continuity, storage rules, camera setup, updates and platform kits. |
| Setup assistant | Chrome and WebKit each generated four valid project files, rejected 13 invalid inputs and exercised five viewport sizes with external requests blocked. |
| First account and camera setup | Chrome and WebKit covered first use, login, language switching, expiry while saving, mixed camera profiles, mobile editing and CSV export. |
| Mobile controls | Touch navigation, double tap, up to 8× zoom, pan, minimap, rotation, four and nine tiles per page, and retaining a focused player. |
| Management | Recorder time across a different client time zone, saved layouts, RTSP profile changes and zone overlays while waiting for a stream. Toggling overlays preserves the player. |
| Migration | Eleven tests exercised copied databases, WAL recovery, a mismatched camera key, incomplete archives, interrupted imports and concurrent worker startup. |
| Updates | A throwaway key and simulated GitHub responses drove five live worker processes through install, rollback and a worker that failed readiness. The lab version 0.8.1 was synthetic. |
| Distribution | Platform ZIPs were extracted and compared to the source file inventory. Compose configuration was parsed for desktop and a generated DSM project. |

## WebRTC experiment

A synthetic H.264 source at 2688 × 1520 and 20 frames per second carried a timing pattern. A local MediaMTX process and UDP relay passed frames to a browser on the same computer. Each run measured 40 generation-to-display samples with a 10 ms source clock.

| Browser engine | Median | 95th percentile |
| --- | ---: | ---: |
| Chrome | 120 ms | 160 ms |
| WebKit | 110 ms | 130 ms |

An audio meter detected the test tone before enlargement, while enlarged and after returning to the grid. Stopping the media path triggered HLS recovery at full resolution while the same recorder process continued. Chrome exposed the recovered audio to a meter. WebKit's recovered AAC buffer was decoded separately. This test did not measure speaker output, a physical camera's encoder, Wi-Fi, Docker Desktop networking or NAS latency.

## Release checks

The [initial preview run](https://github.com/galdo320/VeoVeo/actions/runs/49432526724) passed all four jobs. Ubuntu ran the 173 tests, started the eight services in Docker, checked five worker signals and verified account setup, RTSP, WHEP and UDP forwarding. It also exercised signed updates and fallback. Eight desktop checks passed on macOS and ten command scenarios passed on Windows. An additional browser check caught a player restart on zone visibility changes. A follow-up fix updates the overlay in place.

[GitHub Actions](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml) runs the recorder tests, the update lab, a disposable Linux Compose project and launcher scenarios on macOS and Windows. The launcher scenarios substitute Docker and browser commands to test application decisions. The Linux job uses a real container engine. The workflow has read-only repository access and does not publish releases.

## Before relying on this recorder

- Validate Container Manager on the intended DSM version and first installs with Docker Desktop on both operating systems. Confirm folder permissions, startup after reboot, login and camera discovery.
- Compare the old and new recording indexes on a private copy. Check the oldest and newest recordings, event protection, clock and retention. Time the maintenance window before moving a large library.
- Test multiple real vendors and simultaneous camera streams. Measure end-to-end delay on the actual LAN, confirm audio on physical phones and watch recording continuity under load.
- Verify a complete restore, long-running disk usage, update recovery and an independent review of the trust and data handling model before a stable deployment.

The 0.8 work replaced the installation and onboarding flow and changed the update and streaming integration. It retains the existing recording format, motion detector, playback components and camera adapters for compatibility.
