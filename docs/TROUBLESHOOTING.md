# Troubleshooting

## My camera does not appear

Confirm that the camera offers local ONVIF or RTSP access. Turn on the camera's local streaming feature and check its own local credentials. A cloud account may have different credentials. Use **Add camera → Discover** on the camera's LAN. A router, guest Wi-Fi or Docker Desktop may isolate multicast traffic. **Manual setup** accepts a local RTSP or RTSPS address and optional secondary stream. RTSP alone does not guarantee an automatic device announcement.

If a selection expires, VeoVeo tries to match the same device and profiles again. If the identity or available profiles changed, review the new list before saving. Select a recording stream and an optional secondary stream by measured resolution. Keep camera passwords out of issue reports.

## A resolution or audio is missing

Select the quality control on the tile. **Main · Recording** follows the recording profile, even in a large grid. **Maximum** follows the largest profile by pixel count. A previous selection on this browser takes precedence. A camera may offer 360p, 720p, 1080p and 1520p, or higher profiles such as 4K or 8K. VeoVeo cannot synthesize profiles that the camera does not supply. Actual playback depends on codecs, bandwidth and decoder support. Use the main stream for audio. Alternate live profiles use video-only HLS.

Under **Cameras → Change streams**, choose **Refresh streams** when available. This checks the selected camera and keeps its recording and secondary streams in place. If an older ONVIF camera has no saved service address, select it again in the wizard to find newly advertised profiles. Manual RTSP can recheck known URLs only. Use the manufacturer's stream addresses for additional channels. If the camera is busy, close other preview apps and retry.

## Check a recording

Select **Diagnostics → Check recording** from the camera menu. The report counts indexed files and gaps of at least three seconds between them over the last 24 hours. Recorder interruptions are recorded separately. Maintenance or retention may explain gaps. Compare the last gap with overlaps on either side. A similar overlap can indicate a clock problem. To check for actual loss, compare the camera's own on-screen timestamps and frame progression in both neighboring files and inside each clip. An index gap alone cannot establish what was lost.

If the timeline shows a gap, opens the wrong moment or appears to extend into the future, check **Files with corrected playback times**. The count covers the last 24 hours. After an update the recorder reviews suspect files in small batches while it is free. It adjusts the index only when the original file identity, sample timing and last write support the correction. Playback, thumbnails and exports use the corrected times. The original files stay intact. Existing holds still cover the original interval.

When connecting to an H.264 camera, VeoVeo checks recent recording times. It looks for a matching overlap and gap or for a video clock that squeezed many frames together while an audio packet lasted seconds or minutes. It verifies the file before switching that camera to the recorder's clock. **Recording clock** then shows **Recorder · packet arrival**. The shared live view smooths small timing variations and keeps audio on a regular clock. This cannot replace missing video or repair damaged pictures.

Check the latest time against the recorder clock and play back any period of interest. The diagnostic sample decodes a limited number of frames and counts audio packets from the latest closed file. Play the clip with sound to check its audio.

If your browser reports a decoding error in **Recordings**, VeoVeo checks a short section for damaged pictures. When it finds a clear frame after the damage, that camera waits for its turn on the timeline and joins the others there. The original recording and exported footage can still contain damaged frames. When paused, press play to move past the damaged interval.

## The tile shows a still picture or falls back to HLS

Choose **Settings → Live video on this device → Automatic · WebRTC first** and select the main H.264 profile. The grid starts up to four connections together while recent activity loads separately. Keep the tab visible. A preview can appear before the first moving frame. For a per-camera measurement, open **Camera options → Diagnostics** and check **First frame**. This includes time in the viewer queue. Camera keyframes, network conditions and decoding speed affect how soon video appears.

If the viewer switches to HLS, it keeps playing while VeoVeo checks for WebRTC in the background. The first retry becomes eligible after 1.2 seconds. Repeated failures increase the wait up to a minute. When the network comes back, the viewer can retry immediately. Manually selected HLS, playback and extra profiles stay on their chosen paths.

Check **Diagnostics → WebRTC · Current → Source**. **Shared live feed** takes the recording stream before segmentation. **Direct camera** opens a separate reader if sharing is unavailable. **Recorder relay** uses completed segments for recovery and adds delay. HLS is the last fallback. **Camera options → Reconnect viewer** in Live view requests a fresh stream without restarting the recording. **Cameras → Reconnect** restarts the camera connection and can interrupt recording.

If ICE is connected and packets arrive but decoded frames stay at zero, check the keyframe, loss and retransmission counters. Increasing packet loss or repeated freezes can point to delivery problems. A zero keyframe count means the decoder has yet to produce a complete keyframe. The previous failure stays visible after recovery. Counters alone do not locate a lost packet.

For H.264 over RTSP/TCP, check **Recorder → Missing input RTP packets · total** and **Last input RTP gap** at the time of a freeze. These count sequence gaps reported at the recorder input, including audio. **Input queue last filled** flags a delay draining incoming data. Compare with the WebRTC counters for the same period. Save the time and play a completed recording across that point. Damage in both paths can predate the browser. A damaged source frame can arrive with continuous packet numbers, so a zero counter cannot rule it out.

The viewer allows time for a fresh keyframe before replacing a connected stream. With a two-second keyframe interval, one damaged keyframe can still cause about two seconds of frozen video. Missing picture data cannot be recreated by the viewer.

To measure delay, point a test camera at a running millisecond clock and photograph the clock beside the live tile in one shot. Compare the two times across several samples after startup. Network round trip, jitter buffer and first-frame time each measure a different part of the playback path.

1. Check the recording timeline and open a recent clip. A healthy recording can coexist with a failed live session.
2. In the camera menu, check live format, resolution and connection status. Select the main H.264 stream for WebRTC. Enable **Automatic · WebRTC first** in settings.
3. On Synology, compare the configured NAS address and mask with DSM. Use the same private subnet. Verify that **realtime** and **localmedia** are running and UDP 8189 is available there. On desktop open the loopback address on the recording computer.
4. If your camera limits connections, close extra viewers and try **Standard · HLS**. If only a lighter profile works, check Wi-Fi throughput, camera limits and browser codec support. **Maximum** picks the largest known profile. It cannot create detail beyond the source.

## The speaker is silent

Confirm that the selected profile has an audio track and audio is enabled for the camera. Tap the speaker to allow playback in the browser. Skipping between clips keeps sound on for the same camera. Muting the tile keeps it silent across jumps. If your browser blocks playback after a jump or after the device wakes up, tap **Tap to restore sound** on that tile. Test a saved clip to separate a camera issue from a live playback issue. WebRTC converts supported source audio to Opus. HLS compatibility depends on the track and browser.

## Understand a freeze

First play the saved video from a few seconds before the pause. If the recording is smooth, check the live player and the connection to your screen. If the recording pauses too, open the camera details. On supported recording connections, the current connection shows separate counts for video and sound.

- **Video packets put back in order** counts pieces recovered in time. They can still be used in the saved video.
- **Video packets missing** counts gaps seen at the recorder after waiting briefly for late pieces. A gap can start in the camera or on the way to the recorder. This count alone cannot identify where it happened.
- **Incomplete keyframes** counts recognized breaks in fragmented H.264 pictures that other frames depend on. A completely absent picture may leave no fragment to count. A zero here does not rule out a damaged picture.
- **Missing audio packets** can affect sound even when the picture is fine.

These counts restart when the camera reconnects. The total input counter can cover more than one connection. If the extra recording helper is unavailable the detailed counts may be absent. Live recovery pictures are only a viewing aid. They cannot restore missing footage.

## Consecutive damaged keyframes

A viewer may have to wait about four seconds for a usable picture if two successive keyframes are damaged on a stream with two-second spacing. When WebRTC is connected and another sample confirms incoming video without decoding progress, the player allows up to 4.75 seconds from the last displayed frame before falling back. It can resume earlier on the original or the parallel decoder. This limit applies to the wait before fallback. Reconnecting can take additional time. The player cannot restore missing video or repair saved footage.

## Compare the camera with the recorder

1. On the local network, sign in as the administrator. Check that the main H.264 stream is recording over RTSP/TCP and the camera can accept one extra connection.
2. Open **Camera options → Diagnostics → Compare RTSP**. Leave the report open for 60 seconds. Only one test runs at a time. A recorder restart or loss of recording health ends the test. Wait 20 seconds before trying again.
3. The recorder compares a separate RTSP connection with its shared feed before browser playback. It compares the overlapping H.264 video slices in order, skipping headers. One frame can have several slices. IDR slices belong to keyframes. No comparison clips or fingerprints are saved.
4. **Missing RTP · video probe** counts sequence gaps in the temporary video-only connection. The recorder counter can include audio. These are packet counts over the test, including startup. They may cover slightly different time ranges.
5. For an unmatched interval between identical slices, the report looks for one IDR slice of at least 512 bytes on each side. A shorter slice must share the same first 256 bytes. If the last 256 bytes also match, some data may be missing inside the slice. A different ending can indicate a truncated tail. Missing, ambiguous or unrelated slices can leave the interval inconclusive. The report cannot tell which copy decodes correctly.
6. If both samples match, both may still contain the same damaged frame. If they differ, check the timestamp of missing input RTP packets and play the saved minute. The two connections can deliver different data. A comparison alone cannot locate loss on a cable or inside the camera. The recorder's RTP counter includes audio and video and may update slightly later. An unaligned result means there was too little unique common video for a comparison.

## Recording gaps or a full drive

Open **Camera options → Diagnostics → Check recording**. Compare the most recent gap with the last reconnect time. A missing audio track can delay video writes. Version 0.9.6 limits how long the recorder buffers other packets while waiting for audio. Check the camera's own stream and network if video still stops arriving. VeoVeo cannot reconstruct frames lost at the source.

While a writer is recovering, the viewer can temporarily lose its direct camera option. The recorder gets the available connection first. Under **Settings → Local AI**, check whether Gemma is paused for recording or is waiting for memory. A new description requires a qualifying event and 6 GiB available to the recorder. Use **Events → With description** to see saved results.

Check the recorder status, free space and whether the recordings folder is available. Verify newly saved segments after reconnecting. An MP4 export stops at the first gap. Select a shorter interval if a clip ends early. Protection prevents automatic cleanup of protected material. Export important footage before changing retention. Keep a reserve large enough for the other services on the volume.

## The time looks wrong

Compare the recorder clock and time zone with DSM. On desktops set `VEOVEO_TZ` before the first build. If only the timestamp printed inside the picture is wrong, check the camera's own clock. A browser in another time zone still uses recorder time for playback.

## An update stalls

Check the project for stopped services and confirm that the updater can reach GitHub. A missing asset or unexpected signing key blocks activation. Preserve the trusted fingerprint. If a worker fails to start, allow the automatic fallback to complete, then verify the version, saved settings and new recordings. See [Updates](UPDATES.md) for backup scope.
