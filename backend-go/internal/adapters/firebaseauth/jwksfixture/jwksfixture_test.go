package jwksfixture

import (
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	jose "github.com/go-jose/go-jose/v4"
)

func keySet(t *testing.T) string {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	public := jose.JSONWebKey{Key: &key.PublicKey, KeyID: "demo-key", Algorithm: "RS256", Use: "sig"}
	keys, err := json.Marshal(jose.JSONWebKeySet{Keys: []jose.JSONWebKey{public}})
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "jwks.json")
	if err := os.WriteFile(path, keys, 0600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestLoad(t *testing.T) {
	path := keySet(t)
	keys, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	var set struct {
		Keys []json.RawMessage `json:"keys"`
	}
	if unmarshalErr := json.Unmarshal(keys, &set); unmarshalErr != nil {
		t.Fatal(unmarshalErr)
	}
	key := string(set.Keys[0])
	for _, bad := range []string{"{", `{"keys":[]}`, strings.Repeat(" ", 65537) + string(keys),
		`{"keys":[` + key + "," + key + "]}", strings.ReplaceAll(string(keys), "demo-key", ""),
		strings.ReplaceAll(string(keys), "RS256", "RS512"), strings.ReplaceAll(string(keys), `"sig"`, `"enc"`),
		`{"keys":[{"kty":"RSA","n":"AQ","e":"AQAB","kid":"small"}]}`} {
		if writeErr := os.WriteFile(path, []byte(bad), 0600); writeErr != nil {
			t.Fatal(writeErr)
		}
		if _, loadErr := Load(path); loadErr == nil {
			t.Error("accepted invalid key set")
		}
	}
	for _, path := range []string{path + ".missing", t.TempDir()} {
		if _, loadErr := Load(path); loadErr == nil || !strings.Contains(loadErr.Error(), Env) {
			t.Errorf("Load(%q) = %v", path, loadErr)
		}
	}
	// The snapshot taken at boot is what every key fetch returns.
	resp, err := keys.RoundTrip(&http.Request{})
	if err != nil {
		t.Fatal(err)
	}
	body, err := io.ReadAll(resp.Body)
	if closeErr := resp.Body.Close(); closeErr != nil {
		t.Fatal(closeErr)
	}
	if err != nil || resp.StatusCode != http.StatusOK || string(body) != string(keys) {
		t.Fatalf("RoundTrip = %d %q %v", resp.StatusCode, body, err)
	}
}
