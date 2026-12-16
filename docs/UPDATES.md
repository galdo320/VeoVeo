# Updating VeoVeo

## On the recorder

These steps apply to compatible 0.8 installations, including the [Synology SPK](SYNOLOGY-PACKAGE.md). Leave the installed DSM package in place. The dashboard updates the application separately from the DSM package build number.

1. Sign in as the administrator. Open **Settings → Updates → Check for updates**. The preview kits are already linked to the official publisher.
2. Review the version. Allow a brief pause in recording while services restart. Choose **Install** and confirm **Install now** when you are ready.
3. Reopen the dashboard if needed. Verify the version, camera status and a new recording. After a successful install, **Return to** offers the previous compatible version.

The panel never asks for a DSM or GitHub password. Compatible updates require outbound HTTPS from the updater to GitHub. They require neither an SSH session nor a manual package upload. Checking for an update does not install it. An operator must confirm installation.

The 0.8 preview uses runtime **2**. Application updates cover the dashboard and compatible worker code. The base image, updater, supervisor, Docker configuration and media services belong to the installation kit. A new runtime requires a new kit. See [the 0.7 migration procedure](MIGRATION.md).

## Optional Tailscale component

On a compatible x86-64 Synology SPK, updating to **0.8.13** adds **Settings → Remote access**. Installing this update alone leaves remote access off. To opt in, follow the [iPhone guide](TAILSCALE.md) on the recorder's LAN. The recorder joins your private network as a separate device. The NAS Tailscale package, if installed, keeps its own settings and update cycle.

VeoVeo maintains this integration independently using Tailscale's official [tsnet Go library](https://tailscale.com/docs/features/tsnet). The [module manifest](../remote/go.mod) pins version 1.106.7. Use of the library does not imply endorsement by Tailscale.

The signed VeoVeo app pins SHA-256 digests for both the compressed download and the extracted component. On first use, the recorder automatically downloads the component from GitHub and checks both digests before launch. A matching local copy can be reused. Component changes are delivered through signed VeoVeo releases. If verification fails, keep the recorder local and check for a compatible update.

## What the recorder checks

The preview channel reads recent public [GitHub releases](https://docs.github.com/en/rest/releases/releases) from `galdo320/VeoVeo`. It accepts numeric tags from v0.8.0 onward, including prereleases. The stable channel uses the latest stable release. Drafts are ignored. A newer version can be installed only after all five current application workers report ready.

The public key fingerprint is the SHA-256 digest of the exact public PEM file for the **VeoVeo application publisher**. It is independent of your browser account and GitHub credentials.

~~~
cba60f9dbf626463dd968e754eaaa20691e325cf6bab7219b836c2c65e4a17c5
~~~

The updater verifies the pinned public key and the RSA/SHA-256 signature over the application ZIP. It checks the manifest, runtime, version, paths and file sizes before activation. It only commits a version after all five replacement workers report ready. A timeout returns the workers to the committed version. A readiness signal does not prove that a physical camera has reconnected.

Before a switch, the application snapshots the database and matching camera key in `/config/update-backups`. It keeps three snapshots. **Footage is separate.** A rollback switches application code and leaves recordings and settings in place. Maintain independent backups of both. A failed snapshot blocks installation.

## For maintainers

Build and test the exact commit used for the release. Use numerical tags such as `v0.8.0`, and mark previews as prereleases. Never replace a published version. Preserve backward compatibility with the last working database schema while rollback is available.

~~~sh
python3 -B tools/release.py
python3 -B tools/build_github_release.py --key /path/outside/project/release.pem --output outputs/signed
~~~

The second command is for a publisher with an external RSA signing key. A fork must use its own publisher and fingerprint, set before the first installation. Keep signing keys and passphrases out of the source tree, logs and build artifacts. Release checks use these application assets, with the exact version in each name.

| File | Purpose |
| --- | --- |
| `VeoVeo-App-0.8.13.zip` | Application code for the dashboard updater |
| `VeoVeo-App-0.8.13.zip.sig` | Detached signature over the exact ZIP bytes |
| `VeoVeo-App-0.8.13.pub.pem` | Public verification key |

The separate platform ZIPs are first-install kits. The app signature covers the app ZIP only. Compare the kit's SHA-256 digest with the release checksums to catch damaged or incomplete downloads.

For remote access, publish `VeoVeo-Tailscale-0.8.13-linux-amd64.gz` and `VeoVeo-Tailscale-Notices.txt` with the same release. The [build script](../remote/build.sh) produces the compressed Linux binary. Confirm that both SHA-256 digests match the [values pinned by the app](../nvr/tailnet.py) before signing the app ZIP. Users do not need to install either file manually.
