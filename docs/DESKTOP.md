# Run VeoVeo with Docker Desktop

Choose the [Windows ZIP](https://github.com/galdo320/VeoVeo/releases/download/v0.9.22-downloads/VeoVeo-0.9.22-Windows-Docker.zip) or the [optional Mac Docker kit](https://github.com/galdo320/VeoVeo/releases/download/v0.9.22/VeoVeo-Mac-0.9.22.zip). Most Mac users can install the [native Mac app](INSTALL.md#mac) without Docker.

Install [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/) or [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/). Open Docker Desktop and wait for the engine to start. Use Linux containers and the included Docker Compose V2 command.

1. Extract the whole download into a private local folder with room for recordings. Keep the folder in place.
2. Double-click **Start VeoVeo.command** on Mac or **Start VeoVeo.cmd** on Windows. The first build needs internet access and may take several minutes.
3. When the browser opens, Finder or File Explorer also selects **setup/VeoVeo-Setup.txt** on a new installation. Open the file, copy the one-time code into the setup page and create an administrator password of at least 12 characters. Keep the code private. VeoVeo invalidates it when you create the account.
4. Sign in as **admin**. You can close the launcher window and browser. Keep Docker Desktop running and your computer awake to continue recording.

## Open it again

Use the same launcher in the same folder, or open [VeoVeo on this computer](http://127.0.0.1:8099/) while it is running. The launcher resumes existing containers and preserves settings, recordings and updates installed through the panel. Use **Settings → Updates** for compatible releases.

Recordings live in the **recordings** folder. Docker volumes hold configuration and installed updates. Back up both. To pause recording, stop the **veoveo** project in Docker Desktop and leave its containers and volumes in place.

## If startup stops

- **A different folder owns the project** means another copy is already installed. Use the original folder. If only Docker volumes remain, preserve them and recover the original project before starting another installation.
- **Port in use** means another service may be using web port 8099 or WebRTC UDP port 8189. Before the first build, you can choose a free web port by setting `VEOVEO_PORT=8100` in the folder's `.env` file. The launcher opens the selected address.
- **Web interface not ready** means the launcher could not verify the local page. Check the **web** container logs and folder sharing in Docker Desktop. If the page is already asking for a password, sign in with your existing account.

Desktop mode binds both ports to loopback. It is intended for use on the same computer. Use the network deployment instructions for access from other devices.
