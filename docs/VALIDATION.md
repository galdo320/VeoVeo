# VeoVeo preview validation

## 0.9.26 Joining a live camera

Use the 0.9.22 dashboard for the upgrade and rollback check. The application update keeps the existing recorder base and dependencies.

* Repeat cold starts and returns from the background. Time the first moving picture on each tile and the last tile to start. Measure receiver buffering separately. Neither measurement determines the time from a real-world event to its appearance on screen.
* On the recorder, exercise clean groups larger than the normal queue, slow readers, stale data and damaged groups. Verify that the extra allowance ends when the initial queue drains.
* For the separate Apple TV test build, use four 2688 × 1520 feeds with audio. Check single-camera and grid playback in Picture in Picture, including audio on the Home screen and the return to full screen. Watch for freezes, recovery notices, missing audio and incomplete frames.
* Verify that a failed worker restores the previous application and that the administrator session, camera settings and recordings survive a manual rollback.

## 0.9.22 Camera timing, motion alerts and mobile viewing

This preview includes the changes from the 0.9.21 source tag. Use the 0.9.20 recorder as the previous published version for upgrade and rollback tests.

- Check the indexed start and the next file after a late close. Simulate two regular minutes followed by 15 on-time keyframes and 15 delayed by 1.8 seconds. Add 800 ms at file close. Verify that the late group does not set the clock. Repeat with a known delay that drains by 85 to 100 ms between short files.
- Run `python3 -m unittest testlab.test_motion_fallback`. Check a moving object above four low-contrast rows, changes confined to a damaged strip, recovery of the strip and an excluded motion zone. A damaged picture can be unsuitable as a thumbnail while still containing useful motion above the damaged area.
- With four synthetic senders, start video and audio clocks near their wrap points and compare the recorded pictures, audio and segment boundaries on both sides. Keep packet cadence unchanged and use a different tone for each source.

### Recorder and viewer checks

Use generated sources with visible frame numbers and a different test tone per camera. A small gap between files does not prove that the cameras captured the same instant.

1. Run `python3 -m unittest testlab.test_frame_time testlab.test_arrival_clock testlab.test_playback testlab.test_workers testlab.test_protection` and `node --test testlab/event_video.test.js`. Use FFmpeg with H.264 and AAC support.
2. Compare four independent 2688 × 1520 streams at 12, 15, 20 and 25 fps. Build up about two seconds of transport delay, hold the backlog across minute boundaries and then drain it. Check the start of the first displayed frame against the sender reference, continuity across files and audible tones separately. Repeat with a real gap, a clock reset and a reconnect. Run continuously through a 90 kHz video timestamp rollover.
3. Exercise thin and broad smears, low light, fences, missing pictures and busy decoders. Compare the recovered frame against the correct camera and event. A seek must stop before a gap even when a later filmstrip frame is cached. Check the original file after recovery. Run `python3 -m testlab.browser_ai` in Chromium and with `VEOVEO_TEST_WEBKIT=1` in WebKit. Confirm that a late photo can appear without reloading the video.
4. In the separate native mobile preview, check pairing, revocation, rotation, the four-camera grid, sound selection, review speeds, pause and MP4 export in iPhone and iPad simulators. Read visible counters rather than trusting the player rate. Physical-device playback, hardware audio and cross-brand capture timing require separate checks.
5. Interrupt video after the recording tap twice for all four live cameras in one group. Keep audio running. Read the visible frame numbers in WebKit, Chromium and the Apple viewers. Measure gaps and backward jumps when the primary stream returns. Run `node --test testlab/rtc_picture.test.js` to check recovery with and without a decoded keyframe count. Verify that simultaneous recovery uses only the existing camera connections. Repeat with a constrained CPU or memory budget and with a recording that has stopped writing. The extra decoders should stay off under pressure.
6. Rename **My home** on the recorder, reload, then clear the name. Check the name on a linked screen, active recording in red, live sound during the change and the read-only access of linked viewers.
7. Send four detailed 1520p scenes with keyframes that span more than 700 RTP packets. Check packet loss at the recorder input, reader drops at the WebRTC relay, displayed frame intervals and decoded tones separately. Test the bundled relay and the previous relay configuration retained by an in-app update.

The recorder cannot reconstruct missing pictures or infer the absolute capture time of a camera that supplies no reliable timing reference. These checks cover the recorder and its viewers. They do not certify the clocks inside individual cameras.

## 0.9.20 Activity pictures and playback boundaries

Run `python3 -m unittest testlab.test_playback testlab.test_arrival_clock testlab.test_motion_fallback` with FFmpeg and ffprobe. Exercise a repeated bottom row at three heights, a dark flat surface and a truncated JPEG. Check original bytes, authenticated byte ranges, the chosen event millisecond, a missing recording and a recorded gap. Compare audio and video lengths on exports starting before, inside and after a nested segment. Test default sample durations independently on both tracks. Use generated media only.

## 0.9.19 Synchronized playback and local descriptions

Use a disposable recorder and generated sources on loopback. Keep independent clocks on the input, at the recorder, and at the screen. A camera's whole-second overlay cannot resolve a frame difference. Record frame rate, peak and median visible spread, unavailable views, longest hold, and the duration of the trial. Separate the results for each platform and transport.

1. Run `python3 -m testlab.path_sync archive` with the packaged writer, then repeat with `VEO_PATH_CLOCK=queued`. Also run `VEO_PATH_CLOCK=queued python3 -m testlab.path_sync archive --segments 4`. In the short files check for both overlaps and gaps. Try a repeated keyframe and an isolated delay in the final write. The recorder must reject a second ambiguous interval and preserve genuine outages. Exercise the four generated feeds with distinct keyframe positions, queueing, a restart and separate audio. Check the first and last picture, the recorded cadence and both sides of every file boundary. Run through a full RTP timestamp wrap. Count lost, repeated and out-of-order pictures even if the recording status stays green.
2. Repeat with `rtc`, `hls` and `mixed` in place of `archive`. Read the visible counters simultaneously. Disconnect one feed. Healthy cameras must continue and the late one must show its state until it rejoins. Try an unverified clock, a backward jump, a real gap and a newly added camera. Measure absolute capture delay separately with a physical clock in view.
3. Run `python3 -m testlab.browser_sync` with `VEO_TEST_FULL_SIZE=1` and `VEO_TEST_WALL` set to 4 and 9. Repeat in WebKit and Chromium with `VEO_TEST_SWITCH=1`. Compare every visible counter at pause, during playback and after switching audio. Include a continuous run, a held seek near a file change, and playback at 0.5× through 16×. Verify the chosen sound against the picture through 4× and silence at 8× and 16×. Repeat on the native clients with the same numbered sources.
4. Compare the original recording, the grid, timeline preview, Activity and the exported clip using packet contents and presentation times. Test old files with and without verified timestamps. Reject corrections when the evidence is ambiguous or the file changed. Preserve gaps and verify the source hashes after playback.
5. Review night scenes locally with and without brake lights. Use independently verified paint colors. Keep missing labels separate from correct ones. Include a genuinely red vehicle, stationary lights, glare, grayscale video and a scene with several vehicles. Repeat while recording and viewing all four feeds, then interrupt audio and verify recovery.
6. Test each screen access duration, including 12 hours, with an isolated clock. Check expiration at the recorder, revocation, restart and the previous client. Confirm the duration shown before granting access. Verify the signed update from 0.9.18, rollback and privacy checks on every artifact. Exclude local media, pairing information and private lab reports from the package.

## 0.9.18 Live recovery, input loss and reconnects

1. Use four H.264 sources with audio and a browser that can show all four streams. Compare the same damaged keyframes with and without 250 ms of input jitter. Delay the browser timer past a queued frame and repeat with a busy recovery decoder. Measure distinct pictures on screen, time on the primary track and sound separately. Verify that stale pictures disappear on a seek, profile change or return to normal playback. Inspect the original files independently.
    During playback, delay the last presentation before a damaged keyframe by a quarter second. Confirm that a single late frame uncovers the video immediately, a second pause uses the same request and the preview stays aligned with audio. Check pause, seek and speed changes as well as normal playback.
2. Set VEO_TEST_WRITER to the recording helper under test. Run python3 -m unittest -v testlab.test_rtsp_bursts with FFmpeg and x264 available. Exercise both Linux architectures and the Mac build. An out-of-order fragment and duplicates across sequence wrap must reproduce the source slice hashes. The unmodified queue is a negative control. Check a permanently missing fragment, a late packet and an audio-only gap separately.
3. Run python3 -m unittest -v testlab.test_recorder_recovery testlab.test_live_recovery. In a separate integration run, let a high-rate source stabilize and then leave its TCP connection open without sending data. Compare the first new input, first verified file and actual recording gap against the previous release. Keep the other three cameras recording. Repeat with a clean disconnect. Watch for unnecessary retries on a low-rate source or a blocked output.
    After a verified session, reject new connections for intervals ranging from one second to over two minutes. Count attempts and time the return of actual video and sound from when the source accepts connections again. Confirm that retries are fast for brief outages, slow down gradually during a restart and return to normal backoff if the camera stays offline. Between 45 seconds and two minutes, allow up to six seconds between attempts, excluding handshake time. Include slow handshakes, rejected credentials and an unavailable recording folder.
    On an audio-enabled RTSP input, start a new recording while the first decodable picture is still pending. Measure the first complete picture separately from continuous playback. Compare adjacent file times with the actual input when keyframes share identical top rows or the MP4 contains composition offsets. Count matching access units and confirm audio continuity. Clock matching must ignore repeated or incomplete pictures and leave the saved bytes intact.
    Request a stop during a fragmented keyframe and a predicted picture. Compare the saved slices with the input when the last packets arrive shortly after the request. Repeat with a permanent cut. Decode the entire saved prefix with sound, check for a single incomplete closing picture in diagnostics and verify the recorder does not invent a missing packet count. With video silent and audio still arriving, make sure the faster timeout cannot shift the last file to the reconnect time.
    Restart only the packet counter at a complete keyframe while retaining the media clock, both with and without a change of source ID. Match every saved picture with the control. An unrelated packet and a counter wrap must leave the session alone. Then switch the video source and move its clock forward and backward by 80 seconds at a keyframe. Keep sending after the change. Check that the old file never absorbs the new timestamps, the recorder opens at most one replacement connection, and sound and pictures resume. Count missing pictures against the source separately from gaps in the index.
4. While local descriptions are running, verify that an interrupted job can resume, all four recordings retain audio, and one offline camera cannot stall the others. Check the recorder with the optional helper unavailable as well.
    Give two distinct motion pictures the same file timestamp. Both should reach the detector. An older picture or a second copy of either picture must add no votes. At startup, replace a test model with different bytes of the same length while reporting the same file metadata. The full check must reject it. Replace a test runtime archive after verification and confirm that only the verified copy is unpacked. Repeat on Linux and macOS.
5. After updating, inspect the running version, saved clips and per-connection counters. Compare connection time with any change in counters. A new connection starts a new sample. Keep private footage and connection details out of release reports.
6. In a disposable four-stream lab, withhold two consecutive renewal responses per tile while incoming video continues. Check that the moving tracks stay attached. End the local publishers separately while leaving the recorder running, including when the playlist is unavailable. Time the last and first presented pictures, the return of audio and the return of the primary video. Confirm that an expired or revoked viewer loses access.
    Hold the first renewal for 21 seconds while audio and video continue. Verify that the viewer retries before its 25-second lease expires. Repeat with a response that sends only headers. Trigger a stall check 16 ms before a scheduled renewal and verify that both checks share one retry. A frozen picture must not earn another grace period. Repeat while recovery pictures advance, while the page is hidden and when returning just before expiry.
7. Simulate a late wakeup with a writable reader and repeat with a blocked one. Verify packet order and the time and size limits on each queue. Check the independent recording files in a separate end-to-end run. Keep any host stalls or missing input visible in the test results.

## 0.9.17 Late pictures during live recovery

1. Replay a damaged keyframe at full resolution in a four-camera grid. Compare an on-time source and the same source with a 115 ms delivery delay beginning on the damaged frame. Count distinct visible pictures and measure the longest interval between them. Record the original video pause separately.
2. Check that a late decoder can show current pictures, skips its reference frame and rejects stale output. Verify that the primary video takes over immediately and that playback, sound and session checks are unchanged. Repeat with a short first read, two damaged keyframes, concurrent viewers and local descriptions enabled.
3. Check upgrade from 0.9.16, automatic rollback and the signed package. Keep field results separate from controlled delays in a local replay.
4. Test a long first frame alongside a brief gap in AAC and a missing video frame later in the recording. Check that the audio timing, missing frame and encoded packets stay intact. Reject short, ambiguous or conflicting corrections.
5. Reproduce overlapping interruptions in three live tiles. Keep the two-decoder limit. A busy response can trigger one more attempt within the same deadline. Check cancellation on resume, dismissal, visibility changes and lease expiry. Include one late presentation before a stall and a separate low-rate feed.

## 0.9.16 Recovery and the first frame

1. Compare the same damaged stream in both releases. Include an empty first read, a slow decoder and two damaged keyframes in a row. Check the video, sound, temporary pictures and the return to normal playback separately. Confirm that no retry survives a closed viewer or an expired session.
2. Test a short hold at the beginning of a recording with independent audio. Check for false corrections when both tracks agree. Compare every packet before and after a virtual correction. A dropped frame later in the recording must remain visible in the timing.
3. Check the same clip in a four-camera grid, including a segment boundary. Verify recent index corrections against two file closes from the same writer. Repeat the scan and confirm the original files and their identities are unchanged.
4. Split a live stream across short reads. Delay closing the file when sound runs behind. Compare the timeline with six or more unique matching pictures spread across the same recording. Repeat with a different writer, repeated pictures, mismatched times and a missing live stream. These cases must fall back to the ordinary timing checks. The matching data must stay in memory.
5. Repeat with a group of pictures too large for the live join buffer. Check a damaged keyframe later in a file with a verified opening hold. Compare the recovered pictures against numbered source frames at all supported playback speeds. Reject ambiguous repairs, a changed file, and requests at or beyond the corrected end.
6. Test the signed upgrade from 0.9.15 and automatic rollback. Repeat the checks below with four full-resolution sources and local descriptions enabled.

## 0.9.15 Live continuity and recording time

1. Run four 2688 × 1520 cameras with distinct audio and visible clocks. Measure source to display, receive to display, and longest interval between visible frames separately. Inspect missing video and decoder errors even when the player remains connected. Run local descriptions during the test.
2. Feed a damaged keyframe and two successive damaged keyframes to WebKit. Compare visible updates with an unchanged viewer using the same source in Live and Recordings. Allow local object URLs in the test browser. Check the original sound, resolution, return to a clean picture and cancellation during navigation, a pause, a seek or a speed change. Count distinct updates separately from native decoder stalls. Confirm that the recording preview uses each frame's own timestamp and skips late frames.
3. Compare the same moving subject in overlapping camera views and compare common audio. Exercise slowly drifting clocks, a delayed close, a fresh writer, real missing media and a protected item. Check existing and new recordings, playback across file boundaries, event clips and exports. Compare original file hashes.
4. Check a signed update from 0.9.14, a failed start and recovery. Check viewer access, revocation and load limits. Keep personal footage, diagnostic identifiers and model weights out of releases.

## 0.9.14 Recording speed

1. Test 0.5×, 1×, 1.5×, 2×, 2.5×, 3× and 4× in Recordings. Verify that a paused cursor stays fixed, changing speed does not replace a healthy player, the active camera retains audio and the recording time advances at the requested rate. Run across segment boundaries at 1520p and compare the displayed frames across four cameras.
2. In Activity, try playback, photo comparison, jumping to a match, changing speed during a search and opening all cameras at the same moment. Verify the chosen speed returns when the automatic search stops. Confirm a missing video never enables playback controls.
3. Check large and small viewports, linked screens, keyboard navigation and touch. Return to Live and verify the live transport and the recording process do not receive the chosen archive rate. Test a fresh install, an update from 0.9.13 and recovery from a failed start.

Run `VEO_TEST_FULL_SIZE=1 python3 -B -m testlab.browser_speed` in the browser lab and repeat with `VEOVEO_TEST_WEBKIT=1`. The check reads the counters in each 1520p picture and in the Activity video. It also measures the longest interval between visible changes. A media clock alone cannot detect keyframe-only playback. For audio, run `python3 -B -m testlab.browser_seek_audio` in the same lab.

## 0.9.13 Live video timing under load

1. Run the live tap and real-time tests on FFmpeg 5.1 and a current Mac build. Copy a 20 fps stream in bursts. Check that consecutive video packets can be less than 50 ms apart and that reordered pictures keep their composition offsets. Test with and without audio, a one-tick timing difference, and a real gap.
2. Feed four 2688 × 1520 H.264 sources with independent audio into the recorder. Try sources running at 94%, 100%, 101% and 106% of their nominal speed. After warmup, compare the outgoing video and audio clocks with elapsed time over at least 50 seconds. Check for accumulating skew and verify that recording and fallback outputs retain their own time bases.
3. Repeat the rendered-frame and recording checks below. Include a long viewing session and a new viewer joining a running recorder. Distinguish an input stall from player delay. Report scene-to-display delay only for a readable reference clock in the scene.

## 0.9.12 Connections, playback delay and recovery

Use isolated accounts, test media and throwaway recording folders. Keep all private camera data outside source control.

1. Run `python3 -B -m unittest discover -s testlab` and `node --test testlab/*.test.js`. Exercise the DNS-SD records, competing names, first launch, opt-out and lease expiry. Test the address fallback with multicast off. A recorder must be selected explicitly.
2. Request a code on a new screen. Use an administrator in a separate browser profile to check it. Test denial, an expired code, wrong origin, repeated approval and a second attempt to redeem. Verify live, audio and recordings after approval. Try changing settings as the viewer, revoke the screen from the original session and check that playback and further requests stop.
3. Play four independent 2688 × 1520 H.264 streams with audio. Compare a time marker at the source and on rendered frames using a common clock. Record median, 95th percentile, maximum, audio packets and freezes for each stream. Repeat with clock drift and local AI. Do not substitute first-frame time, the camera's whole-second display or the player's queue for end-to-end latency.
4. Stop video mid-recording with audio still arriving. Check the last complete keyframes against the input and verify the reconnected segment. A healthy slow source must stay connected. Repeat on Linux and Mac, with an unavailable writer and with a rejected download. Confirm unsupported inputs use the existing media tools.
5. Run the signed upgrade and rollback tests. Recheck recording and new event photos independently after the update. Verify that changing how a viewer plays a live feed leaves recorded timestamps unchanged.

## 0.9.11 Alert timing and independent picture writer

1. Use separate web and motion services with the same scratch volume. Keep recordings read-only on web. In the disposable CI projects, check that the selected JPEG and its timestamp arrive through the motion service. Run `python3 -B -m unittest testlab.test_protection` for stale events, low space, invalid packets and file boundaries.
2. Capture a passing vehicle in a local test recording. Place alerts 9 to 15 seconds after the crossing. Compare the old five-second lead-in with the new available 20 seconds. Test a known interruption before the alert. Protect an event and verify that cleanup preserves the earlier segment.
3. In both WebKit and Chromium, compare the actual paused frame with the motion photo and independently decoded video. Try **Find photo**, cancellation, replay and opening the same time on the grid. Repeat with an empty photo. If a match cannot be confirmed, keep the full recording accessible.
4. Check a delayed thumbnail update on its own poll, after the label and description have already arrived. Verify the dashboard, archive and open alert without resetting playback.

## 0.9.10 Live video, alert photos and local AI

Run `node --test testlab/*.test.js` and `python3 -B -m unittest discover -s testlab`. Use disposable local recordings and accounts throughout. Keep camera images and diagnostics outside the source tree and downloads.

1. Point `VEO_TEST_MEDIAMTX` at a local MediaMTX binary. Run `python3 -B -m testlab.browser_rtc_grid` with `VEOVEO_TEST_WEBKIT=1` and again in Chromium. Check four distinct decoded tones, moving 2688 × 1520 video, audio focus and unchanged recording processes after losing all four publishers. Check all four rows under **Diagnostics → All live cameras**.
2. Run `python3 -B -m testlab.browser_realtime` with `VEO_TEST_TAP=1 VEO_STRESS=1`. Repeat with `VEO_TEST_FROZEN_PEER=1` and `VEO_TEST_BUFFER_RECOVERY=1` separately. The former stops presentation callbacks. The latter inflates only the original viewer's buffer counters. Check that a new peer receives video and audio before handoff. Measure an optical timestamp separately from browser buffer time.
3. Record a vehicle crossing. Let the detector finish, open its alert and play the clip. Compare the wide alert photo with **Pause on match**, then **Replay moment**. Check that the vehicle appears in the actual video and **See all at this time** follows the video time. Repeat across a file boundary and test a missing segment. A still image or an AI label alone cannot verify recorded video.
4. Install the local models in an isolated recorder and run detection and descriptions with external access blocked. Verify that removing an inactive model leaves the active model, camera settings and recordings intact. Follow the [Mac checks](../macos/BUILD.md) for the native preview.
5. Run `python3 -B -m unittest testlab.test_collapsed_clock` with FFmpeg and ffprobe. The fixture compresses most picture times to one tick and holds an AAC packet for more than a minute. Verify the player can seek into a previously missing interval, export with sound, read partial byte ranges and preserve all original media data. Check protected recordings and reject files replaced after indexing.

## 0.9.8 Synology recovery and passkeys

Run `python3 -B -m unittest testlab.test_access testlab.test_dsm_account` with a disposable database. Linux exercises the kernel peer credentials for the private socket. Other Unix test hosts simulate that identity check. Exercise the DSM help and HTTPS confirmation dialogs with `testlab.browser_dsm_account` and `testlab.browser_tailscale` in WebKit.

Run `go test ./...` and `go build -o /tmp/veoveo-test-helper .` in `remote/`. From the project root run `VEO_TEST_ACCESS_HELPER=/tmp/veoveo-test-helper python3 -B -m testlab.browser_passkeys` with Playwright and Chrome. The browser uses a virtual authenticator, a synthetic origin and the real Unix handler. This does not exercise an actual Tailscale certificate, DSM login or biometric sensor. On a test Synology, verify recording progress during recovery and confirm the HTTPS name before requesting a certificate.

## 0.9.7 Live timing and input comparison

Run `python3 -B -m unittest testlab.test_realtime testlab.test_record_check` and `node --test testlab/monitor.test.js`. Feed the shared live publisher a sequence of unevenly timed H.264 frames with AAC, including a real interruption. Check frame count, packet spacing and audio drift. Repeat with the camera clock, a silent camera and the segmented relay. Only the arrival-clock tap should select the timing correction.

Compare two H.264 streams with missing data inside one IDR slice and then at its end. Swap sides and repeat with unrelated or ambiguous slices. Confirm the test requests only video on the temporary session, reports the two RTP counters separately and closes both diagnostic readers when the recorder needs priority. Repeat the four-camera load, audio, local AI and recovery exercises below.

## 0.9.6 Recovery across two keyframes

Run `node --test testlab/*.test.js` and repeat the 0.9.5 checks. Replay a 20 fps source with two consecutive damaged IDRs two seconds apart in both WebKit and Chromium. Measure time between displayed pictures, player replacements and the return of audio. Compare with a single damaged IDR, an intact feed and a complete loss of packets. Only renewed evidence of incoming video without decoder progress can extend the wait into a second interval. A stalled peer must still fall back after the bounded wait.

## 0.9.5 RTSP comparison, live recovery and people

Run the checks below for 0.9.4 as well as `python3 -B -m unittest testlab.test_live_tap`. During a four-camera run, compare a stable H.264 source with its recorder feed for a minute. Verify matching slices in the shared interval, continuous recording, active audio and no reconnection. Check different sample offsets, a truncated slice, reordered or insufficient data, a busy reader and interruption on writer restart.

Test a pause with packets still arriving and decoding stopped. Verify that the original player can recover without replacement and that an alternate peer must show moving video and receive the requested audio before taking over. Check that established viewers keep receiving data after a gap while the replay buffer waits for a new keyframe.

Test a brief crossing, a still person, a weak static detection, camera exposure changes and a person beside a parked car. Confirm the selected caption subject and check the four-camera recording and local AI exercises below.

## 0.9.4 Damaged keyframes and parked vehicles

Use four loopback streams with distinct audio, 20 fps and two-second keyframe spacing. Compare a clean run with a damaged IDR in an established stream. Check the time between presented frames in WebKit and Chromium. An advancing audio clock alone cannot prove that pictures resumed. Verify that one bad IDR can recover on the same peer and that a sustained stall still triggers recovery. Run the four-camera AI checks below as well.

For an H.264 input over RTSP/TCP, compare elementary payloads from the publisher and MP4. Test a source that supplies an incomplete keyframe with consecutive packet numbers and a source that skips packet numbers. Both can damage video. Only the latter should increment the input gap counter. Repeat with an audio gap and confirm that the recorder continues writing video.

Run `python3 -B -m unittest testlab.test_vehicle_motion testlab.test_ai testlab.test_ai_vision testlab.test_ai_gemma testlab.test_recorder_recovery testlab.test_record_check` and `node --test testlab/*.test.js`. Check repeated parking, obstruction, changes in lighting, a pedestrian near a parked car and displacement after a long stop. Confirm that only the selected subject is cropped for a caption and that rejected captions leave labels intact.

## 0.9.3 Recovery during local analysis

The 0.9.1 and 0.9.2 previews were withdrawn after recording interruptions. Exercise an RTSP disconnect after a working session and a delayed file close while frames continue. Check that a true stall is still detected, the other cameras keep recording, and no reconnection occurs for the delayed close alone. Compare the embedded frame sequence and audio counts with each source. Test both a stable clock and one with a long sample followed by compressed timestamps. An overlap must never be deducted from a gap in the diagnostic report.

The recovery checks now include initial zero-frame reports, audio timestamps before video, a first video frame at timestamp zero, and genuine stalls. The recorder must keep its initial startup window and still detect an input that never delivers video.

Run `python3 -B -m unittest testlab.test_caption_health testlab.test_ai_gemma testlab.test_vehicle_motion testlab.test_record_continuity testlab.test_recorder_recovery testlab.test_realtime`. The fixtures cover camera interruptions, missing audio, delayed database writes, expired work and parked vehicles. Use `node --test testlab/*.test.js` for the viewer and `python3 -B -m testlab.browser_ai` for the bilingual controls.

Set up the four-camera lab below. Test once with all cameras running. Then use each of these options separately in WebKit and Chromium.

- `VEO_TEST_AI_PAUSE=1 python3 -B -m testlab.browser_ai_grid` injects an eight-second recording alarm only in the AI worker. The same job must resume and all four recordings must stay continuous.
- `VEO_TEST_AI_OUTAGE=1 python3 -B -m testlab.browser_ai_grid` stops one loopback RTSP source during a caption and starts it again. The three unaffected recorders must keep writing. The interrupted channel must report the gap, recover and record a fresh segment. Check for four saved descriptions, four distinct audio tones and moving 1520p video.

On a working recorder, leave the cameras connected. Record each reconnect counter and the time of the last gap. After the update restart, compare those readings across a complete description in **Settings → Local AI**. Verify the result in **Events → With description** and check the latest closed recording on each camera. A successful test covers the observed interval only.

## 0.9.0 Local AI and recorder continuity

Run `python3 -B -m unittest testlab.test_ai testlab.test_ai_vision testlab.test_ai_gemma`. These tests use temporary databases and check permissions, registration, forgetting, duplicate frames, recording pressure, cancellation and file verification. Run `python3 -B -m testlab.browser_ai` to exercise the panel with simulated responses.

For the [four-camera lab](../testlab/browser_ai_grid.py), use only the public fixture named there. Point `VEO_TEST_AI_VISION` and `VEO_TEST_AI_GEMMA` at the verified model directories and `VEO_TEST_MEDIAMTX` at MediaMTX. Put the local llama-mtmd-cli on PATH. Run `python3 -B -m testlab.browser_ai_grid` in Chromium, then repeat with `VEOVEO_TEST_WEBKIT=1`. The lab checks four simultaneous synthetic 2688 × 1520 H.264 feeds, separate audio tones, closed recording segments, motion, matches and descriptions. It does not measure accuracy on household cameras.

On the recorder, check live audio packets, video dimensions, reconnect counts and recent indexed H.264 and AAC samples before and after enabling analysis. Allow time for a full new segment. Disable descriptions if recording progress slows. Check multi-camera playback independently. Keep footage, names, profiles, recordings and logs out of releases.

## 0.8.20 Recording and live recovery

Use test cameras and a temporary recorder. Run `python3 -B -m unittest testlab.test_recorder_recovery testlab.test_realtime` and `node --test testlab/live_quality.test.js testlab/rtc_tracks.test.js`. These cover timestamp resets, slow disk checks, retry timing, loss of incoming audio packets and video stalls while WebRTC is still connected.

Set `VEO_TEST_MEDIAMTX` to a local MediaMTX executable. For WebKit set `VEOVEO_TEST_WEBKIT=1`.

- Run `python3 -B -m testlab.browser_rtc_grid`. It interrupts one publisher and then all four together. It checks 2688 × 1520 video, decodes a different tone on each Opus track and checks that the original recorder processes survive. The simultaneous timer stops when each replacement shows video and has a live audio track. The tone checks follow separately.
- Run `VEO_TEST_TAP=1 VEO_TEST_GOP=40 VEO_TEST_FROZEN_PEER=1 python3 -B -m testlab.browser_realtime` to simulate a frozen picture while audio and the connection continue. The player must recover through the recorder relay and then return to the shared feed with audio.

In **Camera options → Diagnostics**, compare the recorder's cumulative reconnect count before and after a test. An interruption of the viewer alone should leave that count unchanged. Recorder recovery measures time from detecting a writer exit until recording resumes. WebRTC recovery measures the foreground gap between the last displayed frame and the first replacement WebRTC frame, including any time on HLS. A manual viewer restart has its own **First frame** measurement. These times depend on the camera, keyframe interval, browser and network.

## 0.8.19 Update notices

Run `python3 -B -m unittest testlab.test_update_notices` to check scheduling, retries and administrator visibility. With a local test recorder, `VEO_CHANNEL=preview python3 -B -m testlab.update_lab` checks for a release notice before any manual check or installation. It uses a simulated release feed and a temporary signing key. Repeat with `--fail-worker` to test automatic recovery.

Run `python3 -B -m testlab.browser_update_notice` with Chrome and repeat with `VEOVEO_TEST_WEBKIT=1` for mobile WebKit. This test checks both languages, the 24-hour reminder, a newer release during a deferral and a stale notice. It verifies that cancelling sends no installation request and that a confirmed installation submits only the reviewed version.

## 0.8.18 Live view startup and recovery

With four synthetic H.264 cameras at 2688 × 1520, 20 fps and two seconds between keyframes, local WebKit tests showed all four videos within 1.3 to 1.4 seconds of sign-in in three consecutive runs. A single interrupted publisher recovered in 3.1 to 4.1 seconds. Network conditions, keyframe size and timing, recorder load and browser performance can change these times.

To repeat the tests, set `VEO_TEST_MEDIAMTX` to a local MediaMTX executable. Use Chrome or set `VEOVEO_TEST_WEBKIT=1` for Playwright WebKit.

- Run `python3 -m testlab.browser_live_start` to delay activity, timeline and the first camera response until all four offers arrive. The test measures presented frames after sign-in, stops one publisher and checks that only that viewer reconnects. It checks for active audio tracks and verifies that the recording processes stay running.
- Run `python3 -m testlab.browser_rtc_grid` to check four different audio frequencies and the return from HLS to WebRTC. Run `VEO_TEST_TAP=1 VEO_TEST_GOP=40 VEO_TEST_FROZEN_PEER=1 python3 -m testlab.browser_realtime` to check progress when the connection stays open but video stops.

The recorder keeps up to 960 KiB of compressed live data per shared feed in memory. It discards the buffer after 2.5 seconds from the keyframe, after half a second without packets or when the next data would exceed the size limit. New viewers then wait for a fresh keyframe.

## 0.8.17 First-frame timing

An unusually long duration assigned to the first video frame in a fragmented MP4 can leave a camera showing the same picture while the playback clock advances. VeoVeo corrects the affected timing during playback. It leaves the original recording on disk intact.

The public playback tests use synthetic recordings. To check this case, compare a generated sequence with a copy that holds the first frame too long. Start playback near the beginning and seek farther into both copies. Check the picture against the expected frame time, then compare the saved files’ checksums with their values before playback. The normal sequence should keep its original timing.

For a local check, open **Live view → Find recording**, choose a time when all four cameras recorded and press **Play**. Check that each picture advances as the grid crosses into the next recording. A timing correction cannot recover missing frames. Keep camera footage, addresses and diagnostic logs private.

## 0.8.16 Safari playback and stalled video

Safari playback uses short, non-fragmented MP4 windows. The recorder copies the original video and available audio into each temporary window without re-encoding. Run `python3 -m unittest testlab.test_playback` with FFmpeg and FFprobe installed. The [API tests](../testlab/test_playback.py) compare the first decoded frame with the requested time between keyframes, check audio and byte ranges, and exercise resource limits and cleanup after a disconnect.

Run `VEOVEO_TEST_WEBKIT=1 python3 -m testlab.browser_past_grid` with Playwright and its WebKit browser installed. The [four-camera lab](../testlab/browser_past_grid.py) freezes one picture without a browser error. It checks that the affected camera automatically resumes at the shared playback time while the other three keep their video elements. The test reads timestamps from the video frames to detect a frozen picture even if the media clock advances.

These checks use synthetic recordings. To verify Safari on a recorder, choose an interval with recordings on all four cameras, seek to a previous day and press **Play**. Watch the timestamps on all four pictures through a file change.

## 0.8.15 Recorded camera grid

Run `python3 -m testlab.browser_past_grid` with Playwright, Chrome and FFmpeg installed. Set `VEOVEO_TEST_WEBKIT=1` to use WebKit or `VEO_TEST_FULL_SIZE=1` for four 2688 × 1520 feeds at 20 fps.

The [playback lab](../testlab/browser_past_grid.py) uses four synthetic H.264/AAC recordings, a temporary recorder and a browser in a different time zone. With the export worker held busy, Chromium and WebKit displayed the correct camera and date markers on all four tiles. The test checks a paused seek, a change to the previous date, a temporary read error on one tile, staggered file boundaries and rapid changes of position. No camera footage is included.

The [audio lab](../testlab/browser_seek_audio.py) checks that the selected camera keeps audio focus through seeks and file changes. The [API tests](../testlab/test_playback.py) cover authentication, concurrent byte ranges, file identity, retention and missing intervals. These local checks cannot establish whether a particular recorder retained a particular interval.

## 0.8.14 Automatic tsnet updates on Synology

The [first signed channel build](https://github.com/galdo320/VeoVeo/actions/runs/49933953125) published Tailscale 1.106.7. Local verification accepted the published manifest and rejected a modified copy. A separate two-node lab test with WebKit, four synthetic 2688 × 1520 H.264 feeds and Opus audio kept all four recorders running. The remote helper declined all 20 restart requests during active viewing.

The [recording continuity test](../testlab/test_ts_continuity.py) used a real FFmpeg process with synthetic media and simulated remote component releases. The same writer produced ten consecutive playable H.264/AAC files across a successful change and a failed change with rollback. This test does not measure a future Tailscale release on physical DSM.

Build 0017 is the first-install SPK. Existing compatible recorders can [update the app](UPDATES.md) from the dashboard. Installing the app restarts the recording services briefly. Subsequent updates to the optional Tailscale component affect only the remote process.

The [browser test](../testlab/browser_tailscale.py) passed in WebKit with touch controls and in Chromium using simulated responses. It covered English and Spanish layouts at widths from 320 to 1366 pixels, explicit opt-in, local administrator access, the default automatic switch, checking with updates paused, waiting for remote activity to stop, installing, the version change, rollback and error messages. Remote sessions exposed no controls or enrollment links. This test simulates the service and exercises the interface. It does not establish recording continuity during a real component update.

For an independent check on a test recorder, open **Settings → Remote access** locally, note the displayed tsnet version and keep a remote viewer active while a verified newer component is pending. Confirm the version stays unchanged until remote traffic stops for two minutes. Check the new version, reconnect remotely, then play a recording spanning the change and check file continuity under **… → Diagnostics → Check recording**. A full app update follows a different restart path.

## 0.8.13 Remote access on Synology

The 0.8.13 preview added [opt-in Tailscale access](TAILSCALE.md) to compatible x86-64 Synology SPK installations. Build 0016 was the first-install package for that release. The results below describe an isolated local test. A fresh installation of this build on physical DSM, a physical iPhone and a connection over the public internet were outside that test.

The lab ran two independent Go `tsnet` nodes with the release build tags, local Tailscale `testcontrol` coordination and local STUN and DERP services. Playwright ran WebKit with its iPhone 14 Pro profile. The harness checked that VeoVeo offered the recorder's private address and UDP 8189 for each WebRTC connection, then bridged the browser's loopback traffic into the viewer node. The test used no personal tailnet or external identity provider.

| Check | Local result |
| --- | --- |
| Four simultaneous main streams | WebKit decoded four synthetic H.264 feeds at 2688 × 1520 and 20 fps. A two-second sample of each recorded video stream measured about 2.60 Mb/s. |
| Audio | The browser detected a distinct Opus tone on each track. All tiles started muted. Tapping each speaker in turn selected one audio track at a time while the four videos continued. The test muted the physical output. |
| Playback delay | The generator embedded a clock in the pixels. The browser read 40 distinct frames per source against the same machine clock. The 95th percentile ranged from 250 to 280 ms across the four feeds. The highest observed value was 290 ms. |
| Recovery | When one WebRTC publisher stopped, its tile continued via 1520p HLS and retained audio selection through a failed retry. After the test restored availability, the tile returned to WebRTC in 16.6 seconds. The three other players stayed connected. |
| Settings | With simulated status responses, WebKit and Chromium covered explicit opt-in, login, approval, copying the address, offline retry, disabling, restricted remote controls and administrator-only visibility. English and Spanish layouts were checked at widths from 320 to 1366 pixels. |

The timing measures generated frames through browser playback. It excludes physical camera capture and screen hardware. A relay, limited home upload, mobile coverage, phone decoding or camera buffering can add delay. A real connection needs its own [four-camera playback check](TAILSCALE.md#verify-four-cameras-and-sound) to establish whether it meets the one-second target.

## 0.8.12 Synology installer and full screen

- Build 0015 contains two Linux amd64 images. Offline checks compared all 76 application files with the release tree and checked ten layer digests. The publisher signature was verified. Altered package and signature samples failed verification.
- Local tests simulated DSM installation and ran the packaged application code on macOS. They covered automatic address selection, administrator enrollment, English and Spanish sign-in, the updater, readiness checks, TCP and UDP forwarding, and account continuity after restart.
- The Linux container test in [GitHub Actions](https://github.com/galdo320/VeoVeo/actions/workflows/synology.yml) checks the signed download on an isolated Ubuntu runner. It simulates the DSM volume layout. See the run for its result.
- The local upgrade lab tested 0.8.11 to 0.8.12, rollback and recovery after a worker missed readiness. Full-screen tests covered four equal feeds, fit and fill selection, touch controls and layouts of up to 32 simulated cameras.
- A fresh Package Center installation of this exact build on physical DSM remains unverified. A dashboard update on an existing recorder exercises a different path. Initial install time depends on the NAS and volume.

## 0.8.11 Four-camera live view and recovery

The local lab used four generated H.264 video feeds at 2688 × 1520 and 20 fps with distinct audio tones. A loopback MediaMTX instance served WebRTC to WebKit and Brave. These results describe the test setup. Recovery time on a recorder depends on the camera, network and retry timing.

- All four receivers decoded video and their individual audio tones before and after recovery. A transient renewal failure left the existing players connected.
- The test stopped one publisher and rejected WebRTC retries. The affected tile switched to 1520p HLS and retained the playing element and audio selection through a failed retry. After the block was lifted, the tile returned to WebRTC automatically in 16.4 seconds in WebKit and 18.7 seconds in Brave. The other three peers and all four recording processes stayed in place.
- A separate frozen video test in WebKit recovered through the recorder over WebRTC with Opus audio.
- Wall tests covered four cameras on a laptop display, automatic edge-to-edge fill, switching back to the complete frame and restoring the preference. Other layouts were checked with up to 32 simulated tiles.

## 0.8.10 Camera wall, camera order and grouped events

The candidate passed 229 Python tests and 25 JavaScript tests. The UI checks used Playwright Chromium and WebKit with local fixtures.

| Area | What was verified |
| --- | --- |
| Full screen | Tested layouts with 1, 2, 3, 4, 5, 6, 7, 9, 10, 20, 25 and 32 simulated tiles. Checked for overlapping or clipped images, rotation, hidden controls, Fit and Fill, Escape, returning to playback, native exit in Chromium and the viewport fallback. Six generated HLS feeds exercised real player reuse and audio selection on entry and exit. |
| Reordering | Twenty test entries across pages, drag and drop, keyboard and touch controls, cancellation, reloading, favorites and changes in camera inventory. |
| Events | Tested a 218-event fixture, the 500-result notice, camera filtering, protection, opening individual clips, time zone differences and a repeated daylight saving hour. |
| Dialogs | Outside clicks and taps preserved the camera search, fields, chosen profiles and open settings. Tested desktop and phone sizes, light and dark themes, English and Spanish. |
| Camera previews | Tested fresh, stale and broken local HLS inputs. A generated H.264 recording with a missing main playlist yielded a snapshot via the local video-only playlist without another camera connection. |
| Updates | A disposable 0.8.9 recorder applied the candidate with a test signature and rolled back. The session, settings, test recording and four camera entries survived. A second test exercised automatic rollback on a failed worker readiness check. |

Tile counts test layout capacity. Actual simultaneous decoding depends on stream profiles, the browser, the network and the recorder. The tests do not establish a guaranteed camera count or a latency target.

## 0.8.9 Live view and appearance

The local checkout passed 227 Python tests and 25 JavaScript tests. The browser and update tests below used disposable recorder data.

| Area | What was verified |
| --- | --- |
| Live view | WebKit kept the same player and audio selection when expanding a feed or the workspace. A paused recording kept its frame through zoom, view changes and Escape. The tests also checked snapshots, transport controls and the return to live video. |
| Appearance | Playwright Chromium and WebKit checked effective colors in desktop and phone layouts, preference persistence, open tabs and changes to the system theme. A synthetic HLS feed kept playing with its audio track enabled. A simulated page color override triggered the warning in Settings and a contrasting logo. Extensions that alter the final image without changing page styles can go undetected. |
| Timeline | Browser tests switched between 15 minutes and an hour and opened the clip export form for the selected camera. |
| Layouts | The offline demo passed six window sizes in English and Spanish. WebKit exercised touch controls at five simulated phone and tablet sizes in portrait and landscape. |
| Updates | A disposable 0.8.8 recorder installed the candidate using a test signature, then rolled back. The session, settings and four camera entries survived. A second test verified automatic fallback when a worker failed its readiness check. |

These tests use simulated cameras and screens. They cannot establish how a particular camera, display filter or physical device will behave.

## 0.8.8 dashboard and signed upgrade

The public candidate passed 227 Python tests and 25 JavaScript tests locally. All recorder tests used disposable data.

| Area | What was verified |
| --- | --- |
| Upgrade | A 0.8.7 test recorder installed the signed 0.8.8 candidate and returned to 0.8.7. Its session, settings and four camera entries survived. A separate run forced a worker to miss its readiness check and verified automatic rollback. |
| Appearance | Chromium opened the self-contained demo offline. The checks covered the default dark theme, light and system preferences, persistence, keyboard controls, AM/PM and six window sizes in English and Spanish. |
| Touch and playback | WebKit exercised portrait and landscape layouts at five simulated screen sizes from 375 × 667 to 1024 × 1366, including saved layouts, rotation, zoom, pan and audio selection. |
| Recorder time | A browser in the Tokyo time zone used a test recorder in Puerto Rico. Checks covered the time display, playback, events, exports, day boundaries and saved 24-hour preferences. |
| Administration | WebKit covered camera setup, retention, motion zones, update confirmation, restart and rollback screens. |

Simulated viewports do not measure performance on physical phones. A successful update in the lab does not establish recording continuity on a particular recorder. After updating, check a completed recording from each camera. The latency numbers below belong to the earlier 0.8.0 lab run.

## Historical results for 0.8.0

This is a functional review of the recorder, packaging and update path. All local data was disposable. The preview still requires field testing on real hardware.

### Reproduced locally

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

### Release checks

The [initial preview run](https://github.com/galdo320/VeoVeo/actions/runs/49432526724) passed all four jobs. Ubuntu ran the 173 tests, started the eight services in Docker, checked five worker signals and verified account setup, RTSP, WHEP and UDP forwarding. It also exercised signed updates and fallback. Eight desktop checks passed on macOS and ten command scenarios passed on Windows. An additional browser check caught a player restart on zone visibility changes. A follow-up fix updates the overlay in place.

[GitHub Actions](https://github.com/galdo320/VeoVeo/actions/workflows/verify.yml) runs the recorder tests, the update lab, a disposable Linux Compose project and launcher scenarios on macOS and Windows. The launcher scenarios substitute Docker and browser commands to test application decisions. The Linux job uses a real container engine. The workflow has read-only repository access and does not publish releases.

## Before relying on this recorder

- Validate Container Manager on the intended DSM version and first installs with Docker Desktop on both operating systems. Confirm folder permissions, startup after reboot, login and camera discovery.
- Compare the old and new recording indexes on a private copy. Check the oldest and newest recordings, event protection, clock and retention. Time the maintenance window before moving a large library.
- Test multiple real vendors and simultaneous camera streams. Measure end-to-end delay on the actual LAN, confirm audio on physical phones and watch recording continuity under load.
- Verify a complete restore, long-running disk usage, update recovery and an independent review of the trust and data handling model before a stable deployment.

The 0.8 work replaced the installation and onboarding flow and changed the update and streaming integration. It retains the existing recording format, motion detector, playback components and camera adapters for compatibility.
