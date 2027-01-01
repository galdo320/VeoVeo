# Updating VeoVeo

## Update the VeoVeo application

These steps apply to compatible 0.8 and 0.9 installations, including the [Synology SPK](SYNOLOGY-PACKAGE.md). Leave the installed DSM package in place. The dashboard updates the application separately from the DSM package build number.

1. Sign in as the administrator. Open **Settings → Updates → Check for updates**. The preview kits are already linked to the official publisher.
2. Review the version. Allow a brief pause in recording while services restart. Choose **Install** and confirm **Install now** when you are ready.
3. Reopen the dashboard if needed. Verify the version, camera status and a new recording. After a successful install, **Return to** offers the previous compatible version.

The panel never asks for a DSM or GitHub password. Compatible updates require outbound HTTPS from the updater to GitHub. They require neither an SSH session nor a manual package upload. The administrator confirms each application update. The [optional Tailscale component](#optional-tailscale-component) has its own automatic updates.

The 0.8 and 0.9 previews use runtime **2**. Application updates cover the dashboard and compatible worker code. The base image, updater, supervisor, Docker configuration and media services belong to the installation kit. A new runtime requires a new kit. See [the 0.7 migration procedure](MIGRATION.md).

## Optional local AI components

Updating between compatible **0.9** releases keeps your local AI choices and downloaded models. On a new installation or when updating from 0.8, local AI starts off. The application update restarts the services once. You can then download models and change AI settings without restarting the recorder. First confirm that your cameras are recording as expected.

On the local network, use **Settings → Local AI → Download detection tools**. When the files are ready, switch on **Object detection**. Face matching and Gemma descriptions each need a separate opt-in. See [Local AI](LOCAL-AI.md) for memory, disk space, consent and compatibility.

The signed app pins specific versions, sizes and SHA-256 digests. The recorder verifies requested downloads before use. AI components follow those pins and have no independent automatic update channel. If a later application changes the required files, check **Local AI** for download status.

Turning off detection stops new analysis. It keeps downloaded files, registered people and existing event results. To remove a person, use the delete button in **Local AI**. A rollback to 0.8 hides the AI controls and leaves that data on disk. The updater's database snapshots can include event results and match IDs. Keep the separate encrypted face registry and any backups private.

## Update notices

If you are using 0.8.18 or earlier, use the manual steps above once to get this feature. Starting with 0.8.19, a recorder with a configured update source checks its release channel in the background every six hours. It can check even with all browsers closed. The check leaves recording and live video running.

The administrator sees the version in a banner on the dashboard. Leave full screen or expanded view to see it. If the dashboard is closed, the notice appears when you return.

- **Install now** opens a review of the exact version offered. Choose **Confirm installation** to start the backup, verification and brief restart. **Cancel** leaves the recorder running.
- **Later** hides the notice for that version for 24 hours in this browser. Another release can show sooner. To install before the reminder, use **Settings → Updates**.

After a temporary network failure during a check, VeoVeo retries in 15 minutes. After a rollback or failed installation it pauses automatic checks for a day so you can review the result. You can still check manually. Application updates always require confirmation. Automatic updates for the optional Tailscale component work separately.

## Optional Tailscale component

On a compatible x86-64 Synology SPK, **0.8.14** adds automatic updates to the remote access feature introduced in 0.8.13. Installing the app update does not enable remote access. To opt in, follow the [iPhone guide](TAILSCALE.md) on the recorder's LAN. The recorder joins your private network as a separate device. The NAS Tailscale package, if installed, keeps its own settings and update cycle.

Sign in as administrator on the local network and open **Settings → Remote access → Tailscale updates** to view the installed tsnet version, last check and status.

- **Automatic updates** is on by default. While remote access is active, VeoVeo checks every 24 hours for a newer compatible component using a stable tsnet release. The dashboard can stay closed.
- **Check for updates** starts a check immediately. With automatic updates off, you can check availability without installing anything. Turn the switch back on to allow installation.
- **Waiting for remote viewers** means VeoVeo needs two minutes without remote requests or media traffic. Close any remote viewing tabs if you want the update to proceed. A constantly active remote viewer can postpone installation.
- **Installing** restarts only the remote component. Local live video and recording continue. VeoVeo retains its Tailscale device identity. If startup fails, VeoVeo restores the previous component.

VeoVeo maintains the component independently using Tailscale's official [tsnet Go library](https://tailscale.com/docs/features/tsnet). The [module manifest](../remote/go.mod) identifies the starting version. The signed application pins SHA-256 digests for the initial component and the verification utility. Later updates come from a separate GitHub release tagged `tsnet-stable-1`. GitHub labels that feed as a prerelease to keep it separate from VeoVeo app releases. Only newer, compatible stable versions of tsnet qualify.

The recorder checks the verification utility against its pinned digest, verifies the Sigstore signature on update metadata from the [VeoVeo workflow](../.github/workflows/tsnet.yml) on `main`, and compares the component digests with the signed values. A failed check leaves the working version in place. If updates stop arriving, check the recorder's internet connection, the workflow and application compatibility. A future tsnet version may require changes to VeoVeo before it can pass the release checks.

## What the recorder checks for an application update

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
| `VeoVeo-App-<version>.zip` | Application code for the dashboard updater |
| `VeoVeo-App-<version>.zip.sig` | Detached signature over the exact ZIP bytes |
| `VeoVeo-App-<version>.pub.pem` | Public verification key |

For a compatible **recorder update**, keep the existing installer and runtime links. Review the three files with `python3 -IB tools/publish_release.py --recorder-only --assets outputs/signed --notes notes.md`. This checks the signing key, signature, exact application bytes and privacy. Add `--publish` only after the release tag and its commit pass the GitHub checks. The release workflow verifies the signed app against its source and tests the current Synology installer separately.

The separate platform ZIPs are first-install kits. The app signature covers the app ZIP only. Compare the kit's SHA-256 digest with the release checksums to catch damaged or incomplete downloads.

For remote access, include `VeoVeo-Tailscale-0.9.22-linux-amd64.gz`, `VeoVeo-Tailscale-Notices.txt`, `VeoVeo-TSVerify-0.9.22-linux-amd64.gz` and `VeoVeo-TSVerify-Notices.txt` with the application release. The [build script](../remote/build.sh) produces the compressed Linux component. Confirm that the archive, executable and verifier SHA-256 digests match the values pinned by the app before signing the app ZIP. Users do not need to install these files manually.

Include both optional captioning assets in the 0.9.22 release. Verify the compressed and extracted executable digests against [the app pins](../nvr/ai_assets.py). The model weights download separately from upstream sources.

| File | Purpose |
| --- | --- |
| `VeoVeo-GemmaRuntime-0.9.22-linux-amd64.gz` | CPU-only Linux x86-64 captioning executable |
| `VeoVeo-GemmaRuntime-Notices.txt` | Runtime sources, dependencies and license notices |

## Recording through a disconnect

0.9.22 includes a small FFmpeg variant for supported RTSP inputs. The Synology SPK includes the x86-64 copy. On a compatible Linux dashboard upgrade, the recorder may fetch the matching binary once from the same release. It checks the size and SHA-256 of both the download and the executable against the signed application. Existing camera settings and archived files are left alone. If the helper is missing, unavailable or incompatible, the regular recorder remains available. VeoVeo does not restart a healthy stream to switch writers. The universal Mac app includes the change in its own media tools.

Include `VeoVeo-Writer-0.9.22-linux-amd64.gz`, `VeoVeo-Writer-0.9.22-linux-arm64.gz` and `VeoVeo-Writer-Notices.txt`. See [the build script](../tools/build_writer.py), [the change to FFmpeg](../tools/ffmpeg-5.1.9-rtsp.patch) and the source archive. The ARM64 writer is for compatible Linux deployments. The DSM installer remains x86-64.

## Download names

A full release has two entries in [Releases](https://github.com/galdo320/VeoVeo/releases). Publish the numbered recorder tag first. Its original filenames keep installed recorders, signatures and checksums working. Set the installer version and build in [downloads.py](../tools/downloads.py) when producing new kits. The **Downloads** entry uses the same commit and publishes exactly three verified copies with short platform names. The updater ignores tags ending in `-downloads`. A **Recorder update** links back to the existing kits.

Keep the [homepage](../README.md#downloads) independent of release numbers. It should always open Releases. Update the platform links in [Installation](INSTALL.md), [Docker Desktop](DESKTOP.md), [Synology](SYNOLOGY-PACKAGE.md) and the [Mac guide](../macos/README.md) when preparing the version. Write release notes in English. Include the changes, important limitations and upgrade instructions. The publisher groups these under release notes and keeps checksum filenames available separately.

## Privacy and publication

Use both hooks, the same commit checks and the same preview channel for all updates. For a recorder-only update, review the three files with `--recorder-only` as described [above](#for-maintainers). After the push and GitHub checks, repeat that command with `--publish`. Verify the published signature and test the upgrade and rollback from the previous recorder. Leave first-install links unchanged.

### Full releases with new installers

1. [Install both Git hooks](../CONTRIBUTING.md#before-your-first-commit) in each full clone. Run the tests. Build from the same commit that will be tagged. The kit, app and DSM builders inspect their output before handing it off. The application ZIP is checked before signing.
2. Put only the [25 expected assets](../tools/publish_release.py) in `outputs/assets`. Include the detached app and SPK signatures, public key, installers, native Mac ZIP and its media sources, demo, setup and verification pages, source bundle, remote components, captioning runtime, notices and both checksum files. Use lowercase SHA-256, two spaces, the filename and a newline per entry. Sort `SHA256SUMS.txt` by filename and exclude the file itself. Put release notes separately in `outputs/notes.md`.
3. Run the first two commands below for an offline review. The first checks the commit history, copies the final files into a private temporary directory, verifies the exact inventory, checksums, trusted key and signatures, and inspects the notes and package contents.
4. Push the matching numeric version tag through the hook. Wait for **Verify VeoVeo** to pass. From the same clean checkout, run the third command with an authenticated GitHub CLI. It repeats the review, verifies the local and remote tag objects and requires a successful GitHub privacy job for this commit. It publishes only the checked copies as a new preview.
5. Run the last command to create the installer-only preview. The [download publisher](../tools/publish_downloads.py) compares each installer with the published recorder asset, verifies the source tag and checks the three files on a draft before publishing. It refuses to replace an existing tag. If an upload fails, review the draft before retrying.
6. Check the public Downloads entry in a signed-out browser. Verify the three file hashes, confirm the stable release is unchanged and test the preview update from the prior recorder. The two additional source archives are generated by GitHub.

~~~sh
python3 -IB tools/publish_release.py --assets outputs/assets --notes outputs/notes.md
python3 -IB tools/publish_downloads.py --assets outputs/assets
python3 -IB tools/publish_release.py --assets outputs/assets --notes outputs/notes.md --publish
python3 -IB tools/publish_downloads.py --assets outputs/assets --publish
~~~

Use both publishers for a full release. Direct GitHub web uploads and raw release commands bypass the local review. Never upload an installer, log or sample to a public draft to test it.

The scanner rejects recognizable credentials, contact details, local paths and machine identifiers, private camera addresses, configuration, recordings, unreviewed media and unreadable packages. It inspects embedded web media, ZIP, TAR, gzip, SPK and Docker payloads without running them. Exact fingerprints cover previously reviewed images, fonts, third-party layers, source archives and specific example strings. New or changed images require private visual and metadata review. Check the upstream provenance and contents of changed dependencies before updating [reviewed digests](../tools/privacy_reviewed.json) or [vendor pins](../tools/privacy_archives.py). Never approve a digest simply because a check failed. Automated patterns can miss unfamiliar formats and identifying prose.

## Automatic tsnet releases

The workflow checks history and candidate contents before sending build artifacts to GitHub. The signing job checks the downloaded candidate and manifest again. Before publishing, it checks the staged executable, notices, manifest, signature bundle and encoded channel. A failed check stops the update and leaves the previous channel available.

A private scheduler requests a check every day at 04:23 UTC. GitHub can delay a scheduled start. Keeping the timer private avoids GitHub's [60-day inactivity rule for scheduled workflows in public repositories](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). The scheduler uses a short-lived GitHub App token to dispatch the [public tsnet workflow](../.github/workflows/tsnet.yml) on `main` and checks the result by run ID. The recorder uses its own daily timer. It does not need a GitHub account or credentials.

The public workflow checks the stable version, builds and tests a candidate when needed, and signs it with Sigstore. The signature policy in existing recorders depends on this repository, workflow path and branch. Keep the build and signing jobs here. The scheduler holds no application signing key. Protect the workflow and the `main` branch.

To diagnose a missing update, open the [public run history](https://github.com/galdo320/VeoVeo/actions/workflows/tsnet.yml). A successful **check** with **build** and **publish** skipped means the component is current. For a new release, all three jobs must succeed. If daily runs stop, a maintainer can trigger **Run workflow** on `main` and check the private scheduler, its Actions minutes and the app installation. A failed build leaves the last verified component in use.
