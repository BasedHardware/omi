// Package jwksfixture serves a local public Firebase key set to firebaseauth for
// emulator parity runs. The production apid binary never links it: only the
// apidfixture build of cmd/apid and its tests do.
package jwksfixture

import (
	"bytes"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"

	jose "github.com/go-jose/go-jose/v4"
)

// Env names the public JWKS file; cmd/apid reads it in its apidfixture build.
const Env = "APID_FIREBASE_JWKS_FILE"

// Keys is a validated key set snapshot. As an http.RoundTripper it answers every
// key fetch with the snapshot, so readiness never relies on a lazy file open and
// key refreshes cannot switch to an unvalidated file.
type Keys []byte

// Load reads and validates a public RS256 key set of at most 64 KiB.
func Load(path string) (Keys, error) {
	const limit = 64 << 10 // firebaseauth's default MaxKeysBytes
	invalid := errors.New(Env + " requires a local public RS256 key set")
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		return nil, invalid
	}
	defer func() {
		if closeErr := root.Close(); closeErr != nil {
			slog.Warn("apid fixture directory close failed")
		}
	}()
	name := filepath.Base(path)
	info, err := root.Stat(name)
	if err != nil || !info.Mode().IsRegular() || info.Size() > limit {
		return nil, invalid
	}
	file, err := root.Open(name)
	if err != nil {
		return nil, invalid
	}
	data, readErr := io.ReadAll(io.LimitReader(file, limit+1))
	closeErr := file.Close()
	var set jose.JSONWebKeySet
	if readErr != nil || closeErr != nil || len(data) > limit || json.Unmarshal(data, &set) != nil || len(set.Keys) == 0 {
		return nil, invalid
	}
	seen := make(map[string]bool)
	for _, key := range set.Keys {
		pub, ok := key.Key.(*rsa.PublicKey)
		if !ok || !key.Valid() || pub.N.BitLen() < 2048 || key.KeyID == "" || seen[key.KeyID] ||
			(key.Use != "" && key.Use != "sig") || (key.Algorithm != "" && key.Algorithm != "RS256") {
			return nil, invalid
		}
		seen[key.KeyID] = true
	}
	return data, nil
}

// RoundTrip answers a key fetch with the snapshot.
func (k Keys) RoundTrip(*http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusOK, Header: make(http.Header), Body: io.NopCloser(bytes.NewReader(k))}, nil
}
