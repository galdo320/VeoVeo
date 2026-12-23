# Watch VeoVeo on your iPhone away from home

VeoVeo can join your private Tailscale network, also called a *tailnet*. Remote access is optional and starts off. **Use the private address shown by VeoVeo.** Even if your NAS already runs Tailscale, VeoVeo joins as a separate device with its own address.

The dashboard and WebRTC media use this private connection. The recorder keeps pulling video from the cameras on its local network. There is no need to join each camera to Tailscale.

## Set up once on the local network

1. Use the [Synology SPK](SYNOLOGY-PACKAGE.md) for **Linux x86-64** on an Intel or AMD NAS. If you already run a compatible SPK, keep it installed and [update the app from the dashboard](UPDATES.md) to 0.8.14 or later. ARM and manual installations are outside this preview.
2. [Install Tailscale on your iPhone](https://tailscale.com/docs/install/ios), sign in and connect. Remember which tailnet you selected.
3. Open VeoVeo on the recorder's local network. Sign in as the VeoVeo administrator and select **Settings → Remote access → Enable Tailscale**. The recorder needs internet access to download and verify a component from GitHub automatically and connect to Tailscale.
4. Choose **Sign in to Tailscale**. In the new tab, authorize the **veoveo** device on the same tailnet as your iPhone. Keep this sign-in link private. If you see **Waiting for approval**, ask your administrator to [approve the new device](https://tailscale.com/docs/features/access-control/device-management/device-approval).
5. Return to **Remote access**. When it says **Remote access is on**, use **Copy address**. Save that address on your phone. It looks like `http://100.64.1.2:8099/`.

You can leave the NAS Tailscale package as it is. No subnet router, terminal commands or router port forwarding are required. If your tailnet restricts access, your administrator must allow the iPhone to reach the **veoveo** device inside the tailnet on **TCP 8099** for the dashboard and **UDP 8189** for WebRTC. Keep both ports closed to the public internet.

## Sign in with a passkey

This optional feature uses the built-in VeoVeo Tailscale node on the Synology x86-64 SPK starting with 0.9.8. The existing local address on port 8099 still accepts a password. A passkey works at its registered HTTPS hostname, so keep using that same address at home and away.

1. Finish connecting VeoVeo above. In Tailscale DNS settings, enable MagicDNS and [HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates). Your tailnet policy must allow TCP 443 to the VeoVeo node and UDP 8189 for WebRTC. Keep router port forwarding off.
2. On the local VeoVeo dashboard, choose **Settings → Remote access**. Read the DNS name shown under **HTTPS and passkeys**. Certificate transparency logs make the full name public, including the tailnet name. Use a neutral name before requesting a certificate. The panel stays on the tailnet. Leave HTTPS off if you do not want to publish the name.
3. Choose **Enable private HTTPS**, confirm the displayed name and wait for the link. Connect your phone or computer to Tailscale and open that link. The first certificate can take a moment. Stop if the browser warns about the certificate.
4. Sign in with your VeoVeo credentials. Choose **Settings → Passkeys and recovery → Add passkey**. Give it a name, confirm your current VeoVeo password and follow the device prompt. Test **Sign in with a passkey** in another window before closing your current session.
5. To revoke a passkey, choose **Remove**, then confirm your password. This signs out all viewers. You can also remove its saved entry in the device password manager. Keep a recovery file offline. If you lose access, use [DSM recovery](SYNOLOGY-PACKAGE.md#recover-through-dsm).

Device verification stays with the authenticator. VeoVeo stores the public credential and your label. The WebAuthn verifier ships with the signed app's pinned Tailscale helper. HTTPS is off by default and requires approval again for a different DNS name. To turn it off, choose **Disable HTTPS** on the local dashboard. This closes HTTPS connections and leaves the certificate transparency record in place.

## Automatic updates for remote access

Starting with **0.8.14**, once you enable remote access, VeoVeo checks daily for verified stable versions of its Tailscale component. **Automatic updates** is on by default. You can close the dashboard. The recorder waits for remote viewers to disconnect before it switches versions. Only the remote component restarts, so local viewing and recording continue. If the new component fails its startup checks, VeoVeo restores the previous version.

To see the installed tsnet version and last check, open **Settings → Remote access → Tailscale updates** as the administrator on the recorder's local network. With **Automatic updates** off, **Check for updates** only checks availability. Turn automatic updates back on to install an available version when remote access is idle. [How component updates work](UPDATES.md#optional-tailscale-component)

## Verify four cameras and sound

1. Turn off Wi-Fi on the iPhone for this test. Keep Tailscale connected over cellular. Open your copied address in Safari, sign in to VeoVeo and select the **Live view** grid.
2. Leave **Settings → Live video on this device → Automatic · WebRTC first** selected. For each camera, choose **Main · Recording**. To see 1520p with audio, the main profile must provide 1520p H.264 and audio, with **Record audio when available** enabled. **Maximum** selects the largest detected profile, which can be video-only if it differs from the recording profile.
3. Video starts muted. Tap a camera's speaker and listen. Tap the next speaker to switch. You can watch all four and listen to **one camera at a time**.
4. Open each tile's **… → Diagnostics**. Under **Live view · This device**, look for **WebRTC · H.264**, the actual **Displayed video** size and an increasing **Received audio packets** count. A 2688 × 1520 source should show that exact size. Under **WebRTC · Current**, check that **Private network** shows **Tailscale**. A packet count alone cannot tell you whether the speaker is audible.

In a [local WebKit test](VALIDATION.md#0813-remote-access-on-synology), four generated 1520p feeds used about **10.4 Mb/s** of video in total before network overhead. Their 95th-percentile delay from frame generation to browser playback ranged from 250 to 280 ms. The test ran on one computer with an iPhone browser profile. Your phone and network need a separate test.

## If playback is slow or unavailable

- **Safari cannot open the dashboard.** Confirm that Tailscale is connected on the iPhone and that both devices belong to the same tailnet. Check the address against **Remote access** on the LAN. If the recorder is offline, check its internet connection and choose **Try again** locally.
- **The dashboard loads but video falls back to HLS.** Check the WebRTC setting and UDP 8189 access inside the tailnet. HLS can add delay.
- **One camera works but four stutter.** Four main streams share the home upload, cellular download and phone decoder. Compare the sum of the cameras' average bitrates in **Diagnostics** with available bandwidth. Leave room for peaks and network overhead. Try a lighter live profile on the other tiles while keeping the one you want to hear on Main. This does not change the recording.
- **You need less than one second of delay.** A [direct Tailscale connection](https://tailscale.com/docs/reference/connection-types) usually offers lower latency and more throughput. Tailscale may use a DERP relay or a peer relay when a direct path is unavailable. WebRTC on screen does not identify the Tailscale path. Neither network round trip nor jitter buffer measures total camera-to-screen delay. Compare a running stopwatch with its image on the phone in a single photo. Subsecond playback depends on the camera, recorder, network and phone.

## Turn remote access off

On the local network, sign in as the VeoVeo administrator and choose **Settings → Remote access → Turn off remote access**. This disconnects remote viewers and retains VeoVeo's Tailscale device identity for later use. Remote access settings are read-only when you connect through Tailscale.

## How this integration is maintained

VeoVeo builds its own component with Tailscale's official [tsnet Go library](https://tailscale.com/docs/features/tsnet). The NAS and iPhone Tailscale clients have their own update schedules. The VeoVeo project maintains this integration independently. Use of the library does not imply endorsement by Tailscale.
