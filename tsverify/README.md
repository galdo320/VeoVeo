# Offline verifier for VeoVeo component updates

This is a developer tool. A Synology user can leave it to the recorder, which verifies the downloaded executable against the hashes in the signed application before using it.

## Verification policy

`tsverify FILE BUNDLE` checks the exact bytes of a release manifest against a Sigstore bundle made with `cosign sign-blob --yes --bundle BUNDLE FILE`. An exit status of zero means the signature and publisher identity passed verification. The caller must also check the release version, platform, file hashes and rollback rules. Supply regular files up to 64 KiB for the manifest and 1 MiB for the bundle.

The verifier uses [sigstore-go](https://github.com/sigstore/sigstore-go) with an embedded public trust root. It checks a certificate-backed message signature, the Fulcio chain at a verified observer time, a certificate transparency timestamp and a Rekor inclusion proof. The signing workflow and its caller must be `https://github.com/galdo320/VeoVeo/.github/workflows/tsnet.yml@refs/heads/main`, with issuer `https://token.actions.githubusercontent.com`. It also checks the repository URL, branch, repository ID and organization or account ID. The executable has no network lookup or trust override.

## Build and test

From the repository root, use Go 1.27.5 and Python 3. The output directory must be empty.

```sh
mkdir -p /tmp/veoveo-verifier
(cd tsverify && go mod verify && go test -mod=readonly ./...)
sh tsverify/build.sh /tmp/veoveo-verifier
```

The build produces a compressed static Linux amd64 executable and its licenses. The release includes the hashes of the compressed and decompressed files in the signed recorder app. To verify a real manifest on the current platform, run the following with absolute paths.

```sh
cd tsverify
go run -mod=readonly . /path/to/manifest.json /path/to/manifest.sigstore.json
```

An optional interoperability test accepts the unmodified [Cosign v3.1.6 checksums](https://github.com/sigstore/cosign/releases/tag/v3.1.6) and their adjacent `cosign_checksums.txt.sigstore.json` file. Set `COSIGN_CHECKSUMS_FIXTURE` to the absolute path of `cosign_checksums.txt` when running tests. A test-only policy verifies the upstream signer. The production policy rejects that signer.

## Maintaining trust

The checked-in `trusted_root.json` comes from the official Sigstore public TUF repository. To refresh it before a new signed application release, run `go run -mod=readonly ./cmd/update-root` from this directory and review the changes. This command uses the TUF bootstrap root embedded in the pinned Sigstore module. Rebuild, test and update both verifier hashes together. Ordinary component updates keep using the approved snapshot. A change to Sigstore trust material can require a new signed VeoVeo release.
