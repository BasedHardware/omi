package apidreplay

import (
	"archive/tar"
	"compress/gzip"
	"errors"
	"io"
	"os"
	"testing"
)

func unpackCases(t *testing.T, unit string) string {
	t.Helper()
	dir := t.TempDir()
	closeReader := func(r io.Closer) {
		if err := r.Close(); err != nil {
			t.Error(err)
		}
	}
	f, err := os.Open("testdata/" + unit + ".tar.gz")
	if err != nil {
		t.Fatal(err)
	}
	defer closeReader(f)
	gz, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	defer closeReader(gz)
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer closeReader(root)
	files := tar.NewReader(gz)
	for {
		h, err := files.Next()
		if errors.Is(err, io.EOF) {
			return dir
		}
		if err != nil {
			t.Fatal(err)
		}
		b, err := io.ReadAll(files)
		if err != nil {
			t.Fatal(err)
		}
		if err := root.WriteFile(h.Name, b, 0600); err != nil {
			t.Fatal(err)
		}
	}
}
