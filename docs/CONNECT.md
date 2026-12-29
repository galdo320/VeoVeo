# Connect another screen

Open VeoVeo on the recorder first. On Synology, choose **Package Center → VeoVeo → Open**. Sign in with your VeoVeo account and keep your recovery file somewhere private. At home, connect both devices to the same trusted network and allow local network access when prompted.

## Choose the recorder

| Device | What to do |
| --- | --- |
| iPhone, iPad or desktop browser | [Open VeoVeo on this network](http://veoveo.local:8099/) or scan the address code under **Settings → Link a device** on the recorder. |
| Mac app | Select **Other recorder**, choose the recorder you recognize and click **Connect**. You can also enter the NAS address. |
| Apple TV with the separate test build | Choose your recorder with the remote. If it does not appear, search again or enter its address and select **Get code**. |

On iPhone and iPad, open the recorder in Safari. Testers with the native viewer can select a discovered recorder or enter its address, then approve the screen as described below. The iPhone, iPad and Apple TV test builds are separate from the recorder downloads.

If several recorders appear, compare the address with the one in **Settings → Link a device**. If discovery fails, enter that full address, including any custom port. The short name requires Bonjour support, an available name and the default port. Away from home, use the private HTTPS address from [remote access](TAILSCALE.md).

## Name your home

In Live, select the pencil beside **My home** or open **Settings → Home name**. Save a name to show on this recorder and its linked screens. Clear the field and save to return to the default in each screen’s language. Linked viewers can read the name but cannot change it.

A red dot marks a camera that is recording. The count shows how many cameras are currently recording.

## Approve a viewer

1. Choose **Use another device** on the new screen. On Apple TV, choosing the recorder brings up a code.
2. Scan the QR code beside the eight digits with your phone. Sign in to VeoVeo if needed. Alternatively, open **Settings → Link a device** as the recorder administrator and enter the eight digits.
3. Check that the device type and digits match. Choose how long the screen may connect, then select **Allow access**. Reject requests you do not recognize. The code expires in three minutes and works once.
4. Open **Live view** and choose a camera to listen to it. Open **Recordings** to choose a date and time.

The address QR code opens the recorder. The QR code beside the digits starts an approval request. Keep both codes private and use your VeoVeo credentials. Keep your DSM password separate.

A linked viewer can see and hear cameras, review activity and save available clips. It cannot administer the recorder. Access can last from 15 minutes to 30 days. On shared televisions, check whether the app keeps the session. To revoke access, select the linked screen under **Settings → Link a device** and choose **Remove**. Copies already saved to that device remain there.

## Add cameras as the administrator

1. Choose **Add camera → Discover**. Pick your camera and enter its own credentials.
2. If it is missing, check power and ONVIF or RTSP support. Choose **Manual setup** to enter the video address supplied by the manufacturer.
3. Check video and audio if the camera has a microphone. After the first minute is saved, play it in **Recordings**.

## Discovery and privacy

A compatible recorder advertises its address on the local network after account setup. Switch off local discovery under **Settings → Link a device** to hide it. Devices may remember its address for a minute. Existing sessions keep their access. Use local HTTP only on a trusted network and keep the recorder port off the public internet.

Viewers discover recorders. A recorder searches for cameras when you add them. The recorder bundled with the [Mac app](../macos/README.md) is accessible only on that Mac. Select **Other recorder** to watch your Synology.

[Installation](INSTALL.md) · [Troubleshooting](TROUBLESHOOTING.md) · [Downloads](../README.md#downloads)
