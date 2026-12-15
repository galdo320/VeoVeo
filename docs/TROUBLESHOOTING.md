# Troubleshooting

## My camera does not appear

Confirm that the camera offers local ONVIF or RTSP access. Turn on the camera's local streaming feature and check its own local credentials. A cloud account may have different credentials. Use **Add camera → Discover** on the camera's LAN. A router, guest Wi-Fi or Docker Desktop may isolate multicast traffic. **Manual setup** accepts a local RTSP or RTSPS address and optional secondary stream. RTSP alone does not guarantee an automatic device announcement.

If a selection expires, VeoVeo tries to match the same device and profiles again. If the identity or available profiles changed, review the new list before saving. Select a recording stream and a grid stream by measured resolution. Keep camera passwords out of issue reports.

## The tile shows a still picture or falls back to HLS

1. Check the recording timeline and open a recent clip. A healthy recording can coexist with a failed live session.
2. In the camera menu, check live format, resolution and connection status. Select the main H.264 stream for WebRTC. Enable **Automatic · WebRTC first** in settings.
3. On Synology, compare the configured NAS address and mask with DSM. Use the same private subnet. Verify that **realtime** and **localmedia** are running and UDP 8189 is available there. On desktop open the loopback address on the recording computer.
4. If your camera limits connections, close extra viewers and try **Standard · HLS**. If only a lighter profile works, check Wi-Fi throughput, camera limits and browser codec support. **Maximum** picks the largest known profile. It cannot create detail beyond the source.

## The speaker is silent

Confirm that the selected profile has an audio track and audio is enabled for the camera. Tap the speaker to allow playback in the browser. A browser can require another tap after the device sleeps. Test a saved clip to separate a camera issue from a live playback issue. WebRTC converts supported source audio to Opus. HLS compatibility depends on the track and browser.

## Recording gaps or a full drive

Check the recorder status, free space and whether the recordings folder is available. Verify newly saved segments after reconnecting. An MP4 export stops at the first gap. Select a shorter interval if a clip ends early. Protection prevents automatic cleanup of protected material. Export important footage before changing retention. Keep a reserve large enough for the other services on the volume.

## The time looks wrong

Compare the recorder clock and time zone with DSM. On desktops set `VEOVEO_TZ` before the first build. If only the timestamp printed inside the picture is wrong, check the camera's own clock. A browser in another time zone still uses recorder time for playback.

## An update stalls

Check the project for stopped services and confirm that the updater can reach GitHub. A missing asset or unexpected signing key blocks activation. Preserve the trusted fingerprint. If a worker fails to start, allow the automatic fallback to complete, then verify the version, saved settings and new recordings. See [Updates](UPDATES.md) for backup scope.
