# VeoVeo 0.9.20 for Mac

Unzip [VeoVeo for macOS](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-universal.zip), move **VeoVeo.app** to **Applications** and open it. The same app runs on Intel and Apple silicon. It includes the recorder, viewer, media tools and local AI engine. Camera recording works without downloading models or installing Docker.

**Preview signing** · This build is signed locally for testing. Developer ID distribution signing and Apple notarization are pending. If macOS blocks the download, keep your security settings in place. You can wait for a notarized build or use the [Docker kit](../docs/DESKTOP.md). The media source archive is for developers.

## Test the Mac

Use macOS 12 Monterey or later. Hardware capabilities and supported macOS versions can vary even among Macs of the same year.

1. Open **This Mac → Test this Mac with 4 cameras**.
2. Choose **Test video and audio**. Keep the window visible. The test shows four 2688 × 1520 video patterns at 20 frames per second. Playback stays muted.
3. Read the results. VeoVeo measures live playback, checks the audio track of each file and opens four recordings together. It removes its temporary test folder at the end. Your cameras and recordings stay separate.
4. If the model is already on this Mac, choose **Include Gemma** to time a sample description during four-camera viewing and recording. This can take several minutes. If memory runs low, try E2B or turn off descriptions.

This short test helps you choose a setup. Before relying on continuous recording, test your cameras, connection and disk capacity.

## Choose where to record

### Record on this Mac

1. Choose **This Mac → Open recorder**. Create a password of at least 12 characters for the initial `admin` account. Save the recovery file privately. This account is independent of your NAS.
2. Allow local network access when macOS asks. Connect the Mac and cameras to the same network. Add each camera with its own credentials. If supported, select the 1520p H.264 main stream with audio.
3. In **Live view**, choose the grid. Check that each camera indicates recording. Select a speaker to listen. Switching cameras keeps recording active.
4. After the first minute is saved, use **Recordings** to review an earlier time. Check picture and sound on each camera. Select **Live view** to return.
5. In **Storage**, review available space and retention. Four cameras recording at 2.5 Mb/s each use about 108 GB of video a day, plus audio and supporting files. A fresh installation aims to keep 20 GiB free and removes the oldest unprotected footage first when needed. Back up important video separately.

**To keep recording**, keep the Mac awake and powered, with the lid open on a laptop. You can close the window. Stopping the recorder, quitting the app, sleep or shutdown interrupts recording. Reopen the app and choose **Open recorder** to start again.

**Open recorder folder** shows `~/Library/Application Support/VeoVeo DVR` in Finder. The account, models and recordings live there. Preserve that folder when updating the app. The local recorder accepts connections only from this Mac.

### View a Synology or another recorder

Select **Other recorder** and choose a known recorder or enter its address. Sign in with your VeoVeo account or [approve a linked screen](../docs/CONNECT.md). Check the code on both devices and choose an access period. A linked viewer can see, hear and save clips. Use the administrator account to manage settings.

The original recorder continues recording. Opening its dashboard on the Mac leaves the recorder version, account, cameras, footage and models on the original device.

## Review faster

Select the speed beside the playback controls in **Recordings**, or open an alert in **Activity** and use **Speed**. Choose 0.5×, 1×, 1.5×, 2×, 2.5×, 3× or 4×, even while paused. The recording grid also supports silent 8× and 16× preview steps. Return to 1× to inspect motion and listen to a camera. Stored video and exports retain their original timing. Returning to **Live view** resets playback to 1×.

## Add local descriptions

Open **Settings → Local AI**. Opening the panel leaves downloads under your control.

1. Download the detection tools, about 43 MB on Mac, and enable detection for people, animals and moving vehicles.
2. Choose a model. Start with E2B on a 16 GB Mac. Memory estimates refer to what remains available after starting macOS and the recorder.

   | Gemma 4 | Approximate disk space | Available memory to start |
   | --- | ---: | ---: |
   | E2B | 3.91 GB | 6 GiB |
   | E4B | 6.15 GB | 10 GiB |

3. Click **Download**. VeoVeo verifies the files. Select the model, save your language and region and enable Gemma descriptions. Existing descriptions keep their original text.
4. **On disk** shows the space used by both models. Keeping both uses about 10.05 GB. To free space, keep your preferred model active, select the other and confirm model removal. Disable descriptions before removing the only active model. Saved video and descriptions remain available. Switching models can discard pending descriptions.

The detector classifies objects. Gemma describes a selected picture on the recorder. Downloads require internet access. Images stay on the recorder for analysis. Recording takes priority when the system is busy.

## Compare an alert with its video

Open an alert in **Activity** and switch between the photo and the video. If a picture is damaged, VeoVeo tries to recover a frame from the same event. A clip can include up to five seconds before the event and 20 seconds after it. Gaps can shorten that interval.

If a similar picture is found, **Replay moment** jumps to just before the match. **See all at this time** compares the other cameras. Matching is approximate. Leave the alert open for about a minute if a recording is still being saved, then choose **Retry video** if necessary. Check the footage to confirm what happened.

[Local AI](../docs/LOCAL-AI.md) · [Build instructions](BUILD.md) · [Validation and limits](../docs/VALIDATION.md)
