// Command tsverify authenticates an update manifest against the embedded
// Sigstore public trust root. It has no network or trust-override options.
package main

import (
	"bytes"
	_ "embed"
	"errors"
	"fmt"
	"io"
	"os"

	"github.com/sigstore/sigstore-go/pkg/bundle"
	"github.com/sigstore/sigstore-go/pkg/root"
	"github.com/sigstore/sigstore-go/pkg/verify"
)

//go:embed trusted_root.json
var publicRoot []byte

const (
	repository  = "https://github.com/galdo320/VeoVeo"
	ref         = "refs/heads/main"
	workflow    = repository + "/.github/workflows/tsnet.yml@" + ref
	issuer      = "https://token.actions.githubusercontent.com"
	maxManifest = 64 << 10
	maxBundle   = 1 << 20
)

func publisher() (verify.CertificateIdentity, error) {
	id, err := verify.NewShortCertificateIdentity(issuer, "", workflow, "")
	if err != nil {
		return id, err
	}
	// Pin the workflow's context too, including the immutable GitHub IDs.
	// An unrelated repository invoking a reusable workflow is not the publisher.
	id.Extensions.SourceRepositoryURI = repository
	id.Extensions.SourceRepositoryRef = ref
	id.Extensions.SourceRepositoryIdentifier = "1496988793"
	id.Extensions.SourceRepositoryOwnerIdentifier = "20889281"
	id.Extensions.BuildConfigURI = workflow
	return id, nil
}

func check(payload, signed []byte, identity verify.CertificateIdentity) error {
	var entity bundle.Bundle
	if err := entity.UnmarshalJSON(signed); err != nil {
		return err
	}
	// Only cosign sign-blob bundles with a leaf cert and a full inclusion
	// proof are accepted. An inclusion promise alone is not sufficient.
	if entity.GetMessageSignature() == nil || entity.GetVerificationMaterial().GetCertificate() == nil {
		return errors.New("expected a keyless blob signature")
	}
	entries, err := entity.TlogEntries()
	if err != nil {
		return err
	}
	if len(entries) == 0 {
		return errors.New("missing transparency log")
	}
	for _, e := range entries {
		if !e.HasInclusionProof() {
			return errors.New("missing transparency log inclusion proof")
		}
	}
	trusted, err := root.NewTrustedRootFromJSON(publicRoot)
	if err != nil {
		return err
	}
	verifier, err := verify.NewVerifier(trusted,
		verify.WithTransparencyLog(1),
		verify.WithObserverTimestamps(1),
		verify.WithSignedCertificateTimestamps(1))
	if err != nil {
		return err
	}
	_, err = verifier.Verify(&entity, verify.NewPolicy(verify.WithArtifact(bytes.NewReader(payload)), verify.WithCertificateIdentity(identity)))
	return err
}

func read(path string, limit int64) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() < 1 || info.Size() > limit {
		return nil, errors.New("invalid input")
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(b)) != info.Size() {
		return nil, errors.New("input changed")
	}
	return b, nil
}

func run(args []string) error {
	if len(args) != 2 {
		return errors.New("usage: tsverify FILE BUNDLE")
	}
	payload, err := read(args[0], maxManifest)
	if err != nil {
		return err
	}
	signed, err := read(args[1], maxBundle)
	if err != nil {
		return err
	}
	id, err := publisher()
	if err != nil {
		return err
	}
	return check(payload, signed, id)
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "tsverify: update verification failed")
		os.Exit(1)
	}
}
