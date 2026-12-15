# How VeoVeo works

A single Compose project starts eight services. Each camera supplies its own RTSP streams. The recorder stores the main video, while the browser asks the web service for live video or playback. Camera discovery is optional. Manual setup works when multicast announcements cannot reach the host.

~~~mermaid
flowchart LR
  camera[Camera] -->|RTSP| recorder
  camera -->|Secondary stream| motion
  camera -->|Main stream on demand| web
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

WebRTC can require one more camera connection. The current pool allows up to nine simultaneous camera publishers and 32 viewer sessions across them. These are software limits. Real capacity depends on camera session limits, network throughput, decoding and available memory. A separate HLS path handles fallback and other profiles. Video compatibility depends on the browser and codec. H.264 is the recommended starting point.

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

The desktop launchers require loopback ports. The Synology assistant generates one private IPv4 binding for the web and media ports and supplies the selected subnet to the UDP relay. The subnet filter applies to UDP media. Restrict the HTTP listener to trusted clients using network controls. Never expose the HTTP dashboard to the public internet. The updater can reach GitHub. It has no recording directory, camera database or host Docker socket mounted.
