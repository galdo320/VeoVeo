# Local AI in VeoVeo

Local AI helps you find a moment to review. **All features start off.** Start with object detection to find people, vehicles and animals. Add descriptions or face matching only if you need them. You can record, watch and play back video with all three off.

## Check the recorder first

The models run on the recorder's CPU. Your phone or browser only displays results. The [Mac app](../macos/README.md) embeds OpenCV and the offline Gemma runtime for Intel and Apple silicon. Model downloads are optional. The [Synology SPK](SYNOLOGY-PACKAGE.md) supports x86-64 only. For Docker, use the memory available to the Linux environment.

| Feature | Recorder requirements | Approximate download |
| --- | --- | --- |
| Object detection and optional face matching | Mac app or Linux x86-64 or ARM64. Analysis pauses below 1 GiB of available memory. | Mac 43 MB. Linux 103 MB on x86-64 or 78 MB on ARM64 |
| Gemma 4 E2B | Mac app or Linux x86-64 with SSE4.2. 6 GiB of free memory | 3.91 GB extra |
| Gemma 4 E4B | Mac app or Linux x86-64 with SSE4.2. 10 GiB of free memory | 6.15 GB extra |

**Available memory** is what remains after the operating system, containers and other services take their share. A recorder with 6 GiB installed may never have enough free for a caption. The captioning program uses a single CPU thread and needs no GPU. Older CPUs can take minutes to describe an event.

Allow room for the downloads on the volume containing the recorder configuration. VeoVeo checks for an additional 2 GiB of free space before each file and respects the configured recording reserve when it applies to that same volume. Keep extra space for incoming video.

## Turn on detection

1. Confirm that recording works. In **Live view**, use each camera's **… → Diagnostics → Check recording**. Play a recent minute and listen for audio if enabled.
2. Under **… → Camera settings**, enable **Motion detection** for the cameras you want analyzed. The AI settings apply to all enabled cameras with motion detection.
3. Sign in as the administrator on the recorder's local network. Open **Settings → Local AI → Download detection tools**. Wait for **Ready**, then turn on **Object detection**. The recorder needs internet access to download the files. No terminal, separate AI server or restart is required.
4. Let a new motion event finish. Open **Activity** and filter by **People**, **Vehicles** or **Animals**. Open a clip to see all its labels. Check the video itself before acting on a result.

The vehicle labels cover cars, trucks, buses, bicycles and motorcycles. Animal labels include cats, dogs, birds, horses, sheep, cows and bears. The detector has no dedicated parcel label. Movement can still appear as **Motion** if the detector found nothing or skipped a sample.

### People

YOLOX checks the motion snapshots. Below a confidence score of 0.65, VeoVeo looks for a local change around the detection in either neighboring snapshot. It discounts changes in brightness across the scene. A single brief sighting needs a stronger change than a repeated one. A score of at least 0.65 can qualify even if the person is still. The check reuses the existing thumbnails in memory.

When two detections have similar scores, VeoVeo prefers the one farther from the frame edge for the optional Gemma description. Check the original recording if details matter. A partially hidden person or a still person with a low score can be missed. Only new events use these checks.

### Moving vehicles

VeoVeo checks for movement in the vehicle's own area across at least two distinct snapshots of a new event. It compares positions and changes in the image, including arrivals and departures. A pedestrian passing a parked car can still trigger **People**. When a vehicle stays in place, the AI worker can remember up to 24 positions per camera in RAM for 24 hours after the last stable observation. This helps reject a temporary obstruction or a missed detection. Actual displacement can still qualify at a known spot. Restarting the worker clears these positions. Existing events and recordings stay unchanged.

The worker checks up to 32 distinct snapshots per event in overlapping groups of 12. It only sees samples taken during motion events. It cannot establish how long a car has been parked between events. It can miss a distant vehicle, a very slow departure, a short event with only one image, or movement after the last sample. Shadows, reflections and moving cameras can still produce false positives.

The motion preview and the recorded video can arrive at different times. VeoVeo requests up to 20 seconds of available video after the end of motion for playback and export, subject to the 15-minute clip limit. New event protections also cover the extra 20 seconds. This margin cannot restore missing video. If an event just ended, wait for the recorder to finish the segment and reopen the clip.

**Alerts on this device** shows brief notices for recent detections and possible matches while the live dashboard is visible. This preference belongs to the current browser. Closing the dashboard stops these notices. The recorder can keep analyzing events in the background.

## Add descriptions

1. At first sign-up, choose **Set up Gemma after sign-up** or open **Settings → Local AI** later from the local network. Opening this screen starts no downloads. Enable detection first.
2. Start with **Gemma 4 E2B** while recording. **E4B** is a larger option that can take considerably longer per event. Review available memory, disk space and the remaining download before choosing **Download**. If a different model is already selected, wait until the new one is ready and choose **Use this model**. Changing models restarts active analysis. Queued jobs may be lost. The recorder stays running. Both downloads remain on disk.
3. Select the language and region and check the example. Choose **Save language and region**. On first activation, VeoVeo saves the suggested choice if you have not already saved one. Turn on **Gemma descriptions**. Use **Activity** to review new events.
4. The browser suggests a language and region using its settings, without asking for GPS. The recorder uses the saved preference for everyone. Changing the viewer language, traveling or opening another browser leaves it alone. Existing installations without a saved preference keep Spanish, with Puerto Rican vocabulary in the Puerto Rico time zone. Earlier descriptions stay as saved.

Spanish for Puerto Rico uses *carro*, Spain uses *coche*, and Argentina uses *auto*. English also follows regional wording, such as *gray* and *grey*. The model can still make language or factual mistakes.

YOLOX-Nano supplies the labels. Gemma receives a cropped image for a short description. People take priority, followed by animals and moving vehicles. For a moving vehicle, Gemma is asked for the type and, when clear, the body color. It is instructed to ignore brake lights and reflections. A text check rejects common references to parked vehicles and vehicle mentions when the subject is a person or animal. A rejected description leaves the event labels intact. A caption may suggest a delivery. It cannot confirm that a package arrived or establish someone's occupation or intentions. It may miss details or invent them. Labels can appear before the caption.

**Why a car may have no color in its description.** Bright lights, tinted infrared footage, reflections and glare can make a silver car look red at night. The recorder looks inside the vehicle before adding padding to the image for Gemma. It checks for red on more than a narrow strip or bright spots and looks for the same pattern in another nearby view on the motion track. Without that support, a proposed red label becomes “Car” or, in Spanish for Puerto Rico, “Carro”. A small or dark subject may lose its color label entirely. This check can miss real red vehicles and can still mistake broad reflections for paint. Review the video when color matters.

The check shares frames already decoded for detection. It runs locally when captions are enabled, keeps only a temporary signal with the event and requests a single description as before. It does not change the recording, alert category, thumbnail or playback time. It only affects new descriptions.

## Manage model storage in 0.9.20

Open **Settings → Local AI** on the recorder or its trusted local network. **On disk** shows actual sizes. Downloading E4B keeps E2B available. Together they need about 10.05 GB for the weights and vision projectors. To reclaim space, activate the model you want to keep or turn descriptions off. Pick the unused model, click **Delete** and confirm **Delete model**. Removal is unavailable during downloads. This keeps recordings, the shared runtime, other models, detection tools and saved descriptions.

## Compare a photo and a clip

Open an alert in **Activity**. The clip can include up to 20 seconds before a detection and 20 seconds after motion ends. This helps when a car passes before the preview arrives. Motion-only clips normally start five seconds early. New 60-day holds cover the available lead-in. Earlier holds keep their original time limits. Missing recordings and known gaps limit what VeoVeo can show.

On Synology, the dashboard can read recordings but cannot change them. For a new detection, the local worker offers one picture to the motion service using the private live volume. The motion service checks the event and updates its thumbnail. The handoff uses up to 16 photos at 512 KiB each. Unclaimed photos expire after two minutes. If the service cannot save the selected picture, the initial motion photo stays available. Older photos and original video files stay intact.

Choose **Alert photo** to see the still. Choose **Back to video** to watch the recording. On supported devices, **Find photo** speeds up the playing video and pauses near a similar frame. **Stop search** restores the previous speed. You can also watch at normal speed and use **Pause on match** or **Replay moment** when they appear. The comparison runs on the device where you opened the video. A similar frame is an estimate. Check the moving video before relying on the alert or its description.

## Register or remove a person

Face matching works independently of Gemma. **Get the person's consent before registering them.** Anyone who can see the relevant events may see their name. Use a short display name that the person is comfortable sharing.

1. Keep **Object detection** on. Enable **Face matching** and select **Register a person**.
2. Enter a name of up to 40 characters and choose a clear, well-lit, front-facing photo of that person alone. Use JPEG, PNG or WebP up to 12 MB.
3. Confirm consent for that person and photo. Select **Save person**. You can register up to 32 people.
4. Filter **Activity** by **Possible matches**. VeoVeo compares faces in person detections against the registered list and requires a match in at least two distinct snapshots. Poor lighting, distance and similar faces can cause missed or incorrect matches. Review the clip to check the result.
5. To withdraw a registration, select the trash icon next to the name and confirm. This removes the template and related matches from the current event index. Recordings, motion thumbnails, descriptions and existing backups remain.

The browser resizes and re-encodes the photo before sending it to the local recorder. VeoVeo saves the name and a numerical face template in an encrypted registry. It does not keep the enrollment photo or create entries for unknown faces. Treat that registry, the recorder's key, event history and backups as private. Switching matching off keeps existing registrations.

## What happens during recording

The low-priority analysis process reuses snapshots from the motion service, up to 12 different images per event. These are typically 640 pixels wide at one image per second. Analysis opens no additional camera stream and leaves the selected video resolution and audio settings unchanged. A 1520p recording can contain much more detail than the snapshot the model sees.

Motion exclusion zones affect what triggers an event. They do not obscure parts of a snapshot. Once motion triggers an event, analysis can see the full image. Earlier recordings are never scanned retroactively.

VeoVeo pauses analysis across cameras when CPU use exceeds 80%, a recording camera goes more than six seconds without a write, or a recording health check fails. Gemma can resume the same job when all recording cameras recover and CPU use allows. If available memory drops below 1 GiB, VeoVeo cancels the running job and clears pending work. These safeguards reduce competition for resources. Check for gaps on each recorder, especially if a camera keeps reconnecting.

Gemma processes one event at a time, with at most four waiting. Queued images expire after fifteen minutes. A caption has up to five minutes of processing and up to five additional minutes of pauses. Some events may have no description. The recorder can continue detecting objects while a description is pending.

**Settings → Local AI** shows the current Gemma status, queued jobs, saved descriptions this session and the time spent on the latest attempt. Timing includes pauses after the job starts and excludes time waiting in the queue. Only a saved description counts as a success. A pause or cancellation can reflect the health of another camera.

## Check a problem

| What you see | What to check |
| --- | --- |
| **Waiting for activity** | Check motion detection, the minimum motion duration, cooldown and exclusion zones. Trigger new motion after turning AI on. |
| **Paused to prioritize recording** | Check each recording camera in **Diagnostics**, then check processor load and available memory. The analysis process retries automatically. |
| **Download or verification failed** | Check free space and outbound HTTPS to the download services below. Retry from **Local AI**. |
| **Unavailable on this recorder** | Check the operating system and processor architecture of the recorder container. |
| Labels appear but descriptions are missing | Check **Event descriptions** and the available memory. Busy recorders can skip or time out a caption. |
| Recording or viewing slows down | Turn off **Event descriptions** first. If needed, turn off **Object detection** to stop all AI analysis. Check recent recordings from each camera again. |

**Images analyzed** counts snapshots during the current analysis session. It can reset when you change settings. For a four-camera check, verify the resolution and incoming audio for each feed, then play back the same interval on all four cameras. A detection count alone cannot verify recording continuity.

## Download sources and storage

The recorder downloads only requested components and verifies their sizes and SHA-256 digests. Inference runs locally. The download requests contain no camera frames, names or face templates. Download services receive ordinary network requests, including the source IP address.

- **Vision** uses [YOLOX-Nano, YuNet and SFace](../nvr/ai_vision.py) from GitHub. The Mac app includes OpenCV. Linux recorders also download [OpenCV 4.13.0.92](../nvr/ai_assets.py) from Python's package hosting service. The face models ship with the vision download. Using them requires turning on face matching.
- **Descriptions** use [Gemma 4 E2B or E4B with the matching vision projector](../nvr/ai_gemma.py) from Hugging Face. The Mac app includes llama.cpp b9430. The Linux x86-64 recorder downloads the [runtime for 0.9.20](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-GemmaRuntime-0.9.20-linux-amd64.gz) from GitHub. [Runtime notices](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-GemmaRuntime-Notices.txt) list the upstream software.

The recorder keeps the models and encrypted face registry in its configuration volume under `local-ai`. The event database stores labels, match IDs and descriptions. Deleting an event removes its analysis from the live database. See [application updates and rollback](UPDATES.md#optional-local-ai-components) for what happens to this data when versions change.
