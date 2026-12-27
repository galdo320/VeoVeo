# How VeoVeo works

A single Compose project starts eight services. Each camera supplies its own RTSP streams. The recorder stores the main video, while the browser asks the web service for live video or playback. Camera discovery is optional. Manual setup works when multicast announcements cannot reach the host.

~~~mermaid
flowchart LR
  camera[Camera] -->|RTSP| recorder
  camera -->|Secondary stream| motion
  recorder -->|Live H.264 and audio over a private socket| web
  camera -.->|If sharing is unavailable| web
  recorder --> library[(Recording library)]
  motion --> library
  storage --> library
  library --> web
  web -->|Local RTSP| realtime[MediaMTX]
  realtime <-->|Local UDP| localmedia[UDP relay]
  localmedia <-->|WebRTC| browser[Browser]
  browser <-->|UI, signaling, HLS, playback| web
  discovery -->|Advertisements| web
  web <-->|Local control socket| updater
  updater -->|Release check| github[GitHub Releases]
~~~

| Service | Responsibility |
| --- | --- |
| web | Authenticated dashboard and API, playback, clip export and on-demand streams |
| recorder | Camera connections, main video segments and recording progress |
| motion | Frame differencing, zones, events and thumbnails |
| storage | Retention, recording index and protection rules |
| discovery | ONVIF and DNS-SD advertisements. On DSM this service uses the host network for multicast. |
| updater | Verifies signed application packages, stages changes and coordinates worker readiness |
| realtime | MediaMTX handles local WebRTC signaling and media connections |
| localmedia | Filters and relays UDP for the published address |

## Live video

When a browser requests a compatible H.264 main stream, a shared FFmpeg publisher copies video and converts enabled audio to Opus. The browser negotiates through the authenticated web API. The [MediaMTX](https://mediamtx.org/docs/features/webrtc-specific-features) signaling and RTSP listeners stay on loopback inside the web network namespace. The kits configure no external ICE servers. The only published media port is UDP 8189, forwarded internally to the relay on 18189.

The recorder copies H.264 packets into an isolated, bounded FFmpeg output before HLS segmentation. A worker drains that output independently of the viewer. A new publisher starts on a keyframe over a private Unix socket in the shared live volume. Slow readers get disconnected. The microphone track follows the camera audio setting. The web worker only runs an Opus publisher while viewers need it.

If the socket is missing, a direct RTSP reader may open a second camera connection on a healthy recorder. While the recorder reports a reconnect, WebRTC avoids an extra connection to the camera and gives the writer priority. If a WebRTC publisher fails, a separate publisher can read recent, completed segments from the recorder. This adds delay. The viewer can still recover through HLS. A foreground tab can rejoin WebRTC after the browser suspends its session.

The current pool allows up to nine simultaneous camera publishers and 32 viewer sessions across them. These are software limits. Real capacity depends on camera session limits, network throughput, decoding and available memory. A separate HLS path handles fallback and other profiles. Video compatibility depends on the browser and codec. H.264 is the recommended starting point.

### Interleaved recording input

The dedicated writer can read up to 64 KiB of available TCP data in one call. It serves the original read boundaries from that buffer. Normal in-order packets go straight through. The H.264 receiver can briefly extend the two-packet queue within one timestamp. Each arrival checks the marker, sequence distance, queue depth and the age of the oldest packet. Extension stops at 16 slots or 10 ms of age on an arrival. This is not a deadline timer for a silent socket. Input reports contain only a track type and numeric counters. They distinguish sequence jumps on arrival from gaps remaining at release and track incomplete fragmented IDR pictures. An audio-only gap does not invalidate an intact video picture.

The recorder can shorten the silent-input timeout only after establishing a regular input and output cadence. Fresh video packets or evidence of a blocked output prevent the early retry. With the standard writer it retains the conservative timeout. Live recovery reads complete access units from the private tap on a separate path and resets their timestamps before deciding which pictures are recent enough to display.

## Storage and time

| Data | Desktop | Synology |
| --- | --- | --- |
| SQLite database, camera key, settings backups | Docker volume `config` | Private `config` folder |
| Recordings and thumbnails | Local `recordings` folder | Private `recordings` folder |
| One-time account code | Private `setup` folder | Private `setup` folder |
| Installed app versions and trusted source | Docker volume `releases` | Project volume `releases` |
| Live fragments | Temporary memory volume | Temporary memory volume |

The recorder stores segment times in milliseconds and displays the recorder's time zone. DSM supplies a read-only copy of its zone file to the application services. Desktop uses UTC unless you set `VEOVEO_TZ` before installation. Set an IANA zone such as `America/Puerto_Rico` in the project's `.env` file if needed. A timestamp drawn into the video by a camera is independent.

For a filesystem backup, stop all project services first. Save the mounted configuration, recordings, project files and release volume together. Keep the camera key private. Restore into an isolated project first and test sign-in, playback and protected events. A settings snapshot alone cannot restore video.

## Network scope

The desktop launchers require loopback ports. The Synology SPK limits both dashboard and WebRTC traffic to the selected private subnet. The optional Synology ZIP assistant generates one private IPv4 binding for the web and media ports and supplies the selected subnet to the UDP relay. For the ZIP, the subnet filter applies to UDP media. Restrict the HTTP listener to trusted clients using network controls. Never expose the HTTP dashboard to the public internet. The updater can reach GitHub. It has no recording directory, camera database or host Docker socket mounted.
