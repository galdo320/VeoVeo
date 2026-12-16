package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/sigstore/sigstore-go/pkg/fulcio/certificate"
	"github.com/sigstore/sigstore-go/pkg/root"
	"github.com/sigstore/sigstore-go/pkg/verify"
)

func TestTrustMaterial(t *testing.T) {
	trusted, err := root.NewTrustedRootFromJSON(publicRoot)
	if err != nil {
		t.Fatal(err)
	}
	if len(trusted.FulcioCertificateAuthorities()) == 0 || len(trusted.RekorLogs()) == 0 || len(trusted.CTLogs()) == 0 || len(trusted.TimestampingAuthorities()) == 0 {
		t.Fatal("incomplete public trust material")
	}
}

func TestPublisher(t *testing.T) {
	id, err := publisher()
	if err != nil {
		t.Fatal(err)
	}
	summary := certificate.Summary{
		SubjectAlternativeName: "https://github.com/galdo320/VeoVeo/.github/workflows/tsnet.yml@refs/heads/main",
		Extensions: certificate.Extensions{
			Issuer:                          "https://token.actions.githubusercontent.com",
			SourceRepositoryURI:             "https://github.com/galdo320/VeoVeo",
			SourceRepositoryIdentifier:      "1496988793",
			SourceRepositoryOwnerIdentifier: "20889281",
			SourceRepositoryRef:             "refs/heads/main",
			BuildConfigURI:                  "https://github.com/galdo320/VeoVeo/.github/workflows/tsnet.yml@refs/heads/main",
		},
	}
	if err := id.Verify(summary); err != nil {
		t.Fatal(err)
	}
	for name, change := range map[string]func(*certificate.Summary){
		"issuer":        func(c *certificate.Summary) { c.Issuer += ".invalid" },
		"workflow":      func(c *certificate.Summary) { c.SubjectAlternativeName += "2" },
		"caller":        func(c *certificate.Summary) { c.BuildConfigURI += "2" },
		"repository":    func(c *certificate.Summary) { c.SourceRepositoryURI += "-fork" },
		"repository ID": func(c *certificate.Summary) { c.SourceRepositoryIdentifier = "1" },
		"owner ID":      func(c *certificate.Summary) { c.SourceRepositoryOwnerIdentifier = "1" },
		"ref":           func(c *certificate.Summary) { c.SourceRepositoryRef = "refs/heads/other" },
	} {
		t.Run(name, func(t *testing.T) {
			altered := summary
			change(&altered)
			if id.Verify(altered) == nil {
				t.Fatal("accepted another identity")
			}
		})
	}
}

func TestMalformed(t *testing.T) {
	if run(nil) == nil {
		t.Fatal("accepted missing input")
	}
	dir := t.TempDir()
	msg, proof := filepath.Join(dir, "release"), filepath.Join(dir, "bundle")
	write := func(name string, data []byte) {
		t.Helper()
		if err := os.WriteFile(name, data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	write(msg, []byte(`{"version":"1.2.3"}`))
	for _, bad := range [][]byte{nil, []byte("not json"), []byte("{}"), []byte(`{"mediaType":"application/vnd.dev.sigstore.bundle.v0.3+json","messageSignature":{}}`), make([]byte, maxBundle+1)} {
		write(proof, bad)
		if run([]string{msg, proof}) == nil {
			t.Fatal("accepted malformed proof")
		}
	}
	write(msg, make([]byte, maxManifest+1))
	if _, err := read(msg, maxManifest); err == nil {
		t.Fatal("accepted oversized file")
	}
}

// Optional public test vector from the upstream Cosign project. The test
// identity exists only in the test binary. The production CLI must reject it.
func TestUpstreamBundle(t *testing.T) {
	file := os.Getenv("COSIGN_CHECKSUMS_FIXTURE")
	if file == "" {
		t.Skip("provide Cosign v3.1.6 checksums and adjacent bundle for the upstream vector")
	}
	msg, err := read(file, maxManifest)
	if err != nil {
		t.Fatal(err)
	}
	proof, err := read(file+".sigstore.json", maxBundle)
	if err != nil {
		t.Fatal(err)
	}
	upstream, err := verify.NewShortCertificateIdentity("https://accounts.google.com", "", "keyless@projectsigstore.iam.gserviceaccount.com", "")
	if err != nil {
		t.Fatal(err)
	}
	if err := check(msg, proof, upstream); err != nil {
		t.Fatal(err)
	}
	var raw struct {
		Material struct {
			Entries []map[string]any `json:"tlogEntries"`
		} `json:"verificationMaterial"`
	}
	if err := json.Unmarshal(proof, &raw); err != nil || len(raw.Material.Entries) == 0 {
		t.Fatal("unexpected upstream bundle")
	}
	var original map[string]any
	if err := json.Unmarshal(proof, &original); err != nil {
		t.Fatal(err)
	}
	for _, entry := range raw.Material.Entries {
		delete(entry, "inclusionProof")
	}
	original["verificationMaterial"].(map[string]any)["tlogEntries"] = raw.Material.Entries
	noProof, err := json.Marshal(original)
	if err != nil {
		t.Fatal(err)
	}
	if check(msg, noProof, upstream) == nil {
		t.Fatal("accepted a missing inclusion proof")
	}
	msg[0] ^= 1
	if check(msg, proof, upstream) == nil {
		t.Fatal("accepted an altered message")
	}
	if run([]string{file, file + ".sigstore.json"}) == nil {
		t.Fatal("accepted the upstream signer as VeoVeo")
	}
}
