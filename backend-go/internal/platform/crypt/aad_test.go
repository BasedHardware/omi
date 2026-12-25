package crypt

import (
	"bytes"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"testing"
)

// aadVectors is testdata/aad_vectors.json, written by testdata/aad_vectors.py from Python's
// own seal and open_profile under a synthetic secret.
type aadVectors struct {
	Secret string `json:"secret"`
	Cases  []struct {
		Name      string  `json:"name"`
		UID       string  `json:"uid"`
		AAD       string  `json:"aad_b64"`
		Envelope  string  `json:"envelope"`
		PythonOK  bool    `json:"python_open_profile_ok"`
		Plaintext *string `json:"plaintext_b64"`
	} `json:"cases"`
}

func TestOpenAADMatchesPythonVectors(t *testing.T) {
	data, err := os.ReadFile("testdata/aad_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v aadVectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Cases) < 9 {
		t.Fatalf("got %d vector cases, want at least 9", len(v.Cases))
	}
	codec := New(v.Secret)
	for _, tc := range v.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			aad, err := base64.StdEncoding.DecodeString(tc.AAD)
			if err != nil {
				t.Fatal(err)
			}
			got, openErr := codec.OpenAAD(tc.UID, tc.Envelope, aad)
			if tc.Plaintext == nil {
				if !errors.Is(openErr, ErrUnreadable) {
					t.Fatalf("OpenAAD = %q, %v; Python refuses this envelope", got, openErr)
				}
				if tc.PythonOK {
					t.Fatal("vector says Python opened a profile AES-GCM refused")
				}
				return
			}
			want, err := base64.StdEncoding.DecodeString(*tc.Plaintext)
			if err != nil {
				t.Fatal(err)
			}
			if openErr != nil || !bytes.Equal(got, want) || !tc.PythonOK {
				t.Fatalf("OpenAAD = %q, %v; want Python's plaintext (Python opened: %v)", got, openErr, tc.PythonOK)
			}
		})
	}
}

// TestOpenIgnoresAssociatedData pins that Open is unchanged: it still refuses an envelope
// sealed with associated data and still opens one sealed without it.
func TestOpenIgnoresAssociatedData(t *testing.T) {
	codec := New("omi-synthetic-test-secret-0123456789abcdef")
	sealed, err := codec.Seal("uid", []byte("plain"))
	if err != nil {
		t.Fatal(err)
	}
	if got, err := codec.Open("uid", sealed); err != nil || string(got) != "plain" {
		t.Fatalf("Open = %q, %v", got, err)
	}
	if _, err := codec.OpenAAD("uid", sealed, []byte("aad")); !errors.Is(err, ErrUnreadable) {
		t.Fatalf("OpenAAD with foreign associated data = %v, want ErrUnreadable", err)
	}
}

// TestOwnerMACMatchesPython: hmac.digest(derive_key('synthetic-uid-1'),
// b'["owner_encrypted_binary_v2",[]]', 'sha256') under the synthetic secret, from Python.
func TestOwnerMACMatchesPython(t *testing.T) {
	mac, err := New("omi-synthetic-test-secret-0123456789abcdef").OwnerMAC("synthetic-uid-1", []byte(`["owner_encrypted_binary_v2",[]]`))
	if err != nil || hex.EncodeToString(mac) != "efe2935e998ee41b1431ec90a474037d629c05d519ad734c1d78715b36d1f586" {
		t.Fatalf("got %x, %v", mac, err)
	}
}

func TestSealBinaryAADOpensOnlyInItsContext(t *testing.T) {
	c := New("omi-synthetic-test-secret-0123456789abcdef")
	sealed, err := c.SealBinaryAAD("owner", []byte("words"), []byte("context"))
	if err != nil {
		t.Fatal(err)
	}
	if plain, err := c.OpenBinaryAAD("owner", sealed, []byte("context")); err != nil || string(plain) != "words" {
		t.Fatalf("open: %q %v", plain, err)
	}
	if _, err := c.OpenBinaryAAD("owner", sealed, []byte("other")); err == nil {
		t.Fatal("opened under another context")
	}
	if _, err := c.OpenBinaryAAD("other-owner", sealed, []byte("context")); err == nil {
		t.Fatal("opened for another owner")
	}
}
