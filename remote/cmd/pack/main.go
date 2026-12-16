// Command pack produces the exact gzip file verified by the web worker.
package main

import (
	"compress/gzip"
	"crypto/sha256"
	"fmt"
	"io"
	"os"
)

func check(err error) {
	if err != nil {
		panic(err)
	}
}
func main() {
	src, err := os.Open(os.Args[1])
	check(err)
	defer src.Close()
	dst, err := os.OpenFile(os.Args[2], os.O_CREATE|os.O_WRONLY|os.O_EXCL, 0644)
	check(err)
	raw, packed := sha256.New(), sha256.New()
	zip, err := gzip.NewWriterLevel(io.MultiWriter(dst, packed), gzip.BestCompression)
	check(err)
	n, err := io.Copy(io.MultiWriter(zip, raw), src)
	check(err)
	check(zip.Close())
	check(dst.Close())
	fmt.Printf("binary %d %x\ngzip %x\n", n, raw.Sum(nil), packed.Sum(nil))
}
