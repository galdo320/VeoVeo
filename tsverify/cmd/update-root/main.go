// Command update-root refreshes the project’s public trust material at build
// time. The separate verifier only reads the copy pinned into its executable.
package main

import (
	"crypto/sha256"
	"fmt"
	"log"
	"os"

	"github.com/sigstore/sigstore-go/pkg/root"
	"github.com/sigstore/sigstore-go/pkg/tuf"
)

func main() {
	if len(os.Args) != 1 {
		log.Fatal("usage: go run ./cmd/update-root")
	}
	client, err := tuf.New(tuf.DefaultOptions().WithDisableLocalCache())
	if err != nil {
		log.Fatal(err)
	}
	content, err := client.GetTarget("trusted_root.json")
	if err != nil {
		log.Fatal(err)
	}
	if _, err = root.NewTrustedRootFromJSON(content); err != nil {
		log.Fatal(err)
	}
	tmp, err := os.CreateTemp(".", ".trusted_root-*")
	if err != nil {
		log.Fatal(err)
	}
	if _, err = tmp.Write(content); err != nil {
		log.Fatal(err)
	}
	if err = tmp.Close(); err != nil {
		log.Fatal(err)
	}
	if err = os.Rename(tmp.Name(), "trusted_root.json"); err != nil {
		log.Fatal(err)
	}
	fmt.Printf("Trusted root from Sigstore TUF %x\n", sha256.Sum256(content))
}
