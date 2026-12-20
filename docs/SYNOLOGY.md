# Manual Synology project (ZIP)

**For a new x86-64 installation, [use the single SPK](SYNOLOGY-PACKAGE.md).** The instructions below apply only to the [optional project ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.8.18/VeoVeo-Synology-0.8.18.zip). Choose one installation method.

**Looking for [Tailscale remote access](TAILSCALE.md)?** The 0.8.18 preview supports remote access and automatic tsnet updates on compatible Synology SPK installations only. This manual ZIP uses the LAN setup below. If you already run the SPK, update VeoVeo through **Settings → Updates** and leave your recorder in place.

Use a NAS that supports [Container Manager projects](https://kb.synology.com/en-global/DSM/help/ContainerManager/docker_project) and 64-bit Linux containers. The first build downloads images and packages. Allow extra time for that build. The setup assistant itself works offline.

**Already recording with 0.7?** Read [the migration guide](MIGRATION.md) before starting. The preview requires a separate project with its own storage. Installing a signed app bundle on the old runtime cannot add the new media services.

## Prepare the project

1. Install Container Manager from Package Center. In File Station choose a private folder on a volume with room for recordings. Restrict access to the people managing the recorder.
2. Extract the entire Synology ZIP on your computer. Use File Station to upload the entire VeoVeo folder to the NAS. Locate the uploaded folder containing `Dockerfile`, `deploy`, `setup`, `web` and `nvr`. Keep hidden files, including `.dockerignore`. Keep the extracted project in place.
3. On a computer open **Synology Setup.html** from the kit in a browser. In DSM, find your NAS address and subnet mask in **Control Panel → Network → Network Interface**. Enter the NAS IPv4 address and matching mask in the assistant. Reserve the NAS address on your router so it stays the same.
4. Keep web port 8099 if free. WebRTC also needs UDP 8189 free on that NAS address. Click **Download docker-compose.yml**. Keep the local address the assistant shows.

## Start the recorder

1. In **Container Manager → Project → Create**, enter `veoveo`, select the folder containing `Dockerfile` and choose **Upload** for the Compose file generated above. Leave Web Station off. Build and start the project. Check the build log if it stops.
2. Open the displayed address from a trusted device on the same LAN. For example, use `http://192.168.1.20:8099` if that is the address you chose. Keep both ports off the public internet. Restrict access to trusted clients on the NAS and network. The default HTTP connection has no browser-to-server encryption.
3. For an empty project, open **setup/VeoVeo-Setup.txt** in File Station. Enter the one-time code on the welcome screen and choose a new VeoVeo administrator password of at least 12 characters. Sign in as **admin**. A migrated project uses your existing recorder login. Never enter your DSM password in VeoVeo.
4. Use **Add camera** and choose a detected device or supply an RTSP address. Check playback, audio, clock and storage before relying on the recorder. See **Settings → Updates** for compatible application releases.

## If it does not start

- Confirm that the project folder and its case match the extracted files. A missing Dockerfile usually means the parent folder was selected.
- Check **Project → veoveo** and inspect the first failing service. Verify the NAS IP, free space, folder permissions and available ports. Retain volumes when stopping the project.
- If live video falls back to HLS, confirm that your device is on the selected subnet and that the private LAN permits UDP 8189. HLS playback has more delay. Your recording path is independent.
- If discovery is empty, enable ONVIF on the camera if available. Try the RTSP address supplied by its manufacturer. Multicast discovery can be limited across networks.
- The NAS supplies local time through a read-only mount. Check the DSM time zone and clock first if the timeline looks wrong. An embedded camera timestamp comes from that camera.

Keep a separate, verified backup of configuration and recordings. Stop the whole project for a consistent filesystem copy. Keep `config/secret.key` with its matching database and protect both. Do not share the setup folder, database, key, footage or unredacted logs.
