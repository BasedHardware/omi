// Package gatewaystore keeps the LLM gateway's keyed operations and its attempt ledger in
// Firestore, every write fenced by the owner's account-deletion marker. The documents, the
// key derivation and the sealed result are byte-compatible with the Python gateway's, so
// either service can read what the other wrote.
package gatewaystore

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hkdf"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
)

// The key derivation labels, shared with Python (llm_gateway/gateway/idempotency_store.py).
const (
	derivationInfo  = "llm-gateway-idempotency-v1/"
	versionLabel    = "llm-gateway-idempotency-v1/key-version"
	purposeResult   = "result"
	purposeFinger   = "fingerprint"
	minSecretBytes  = 32
	nonceBytes      = 12
	derivedKeyBytes = 32
)

// errKeys is a key ring that can not serve: a short secret or an unknown key version.
var errKeys = errors.New("gatewaystore: encryption keys unavailable")

// keyRing holds the active secret and, during a rotation, the previous one. A claim names
// the version that sealed it, so a result written before a rotation stays readable.
type keyRing struct {
	active  string
	secrets map[string][]byte
}

func newKeyRing(active, secondary string) (keyRing, error) {
	if len(active) < minSecretBytes || (secondary != "" && len(secondary) < minSecretBytes) {
		return keyRing{}, errKeys
	}
	activeVersion, err := version([]byte(active))
	if err != nil {
		return keyRing{}, err
	}
	ring := keyRing{active: activeVersion, secrets: map[string][]byte{}}
	ring.secrets[ring.active] = []byte(active)
	if secondary != "" {
		secondaryVersion, versionErr := version([]byte(secondary))
		if versionErr != nil {
			return keyRing{}, versionErr
		}
		ring.secrets[secondaryVersion] = []byte(secondary)
	}
	return ring, nil
}

// version names a secret without revealing it.
func version(secret []byte) (string, error) {
	mac := hmac.New(sha256.New, secret)
	if _, err := mac.Write([]byte(versionLabel)); err != nil {
		return "", err
	}
	return hex.EncodeToString(mac.Sum(nil)[:16]), nil
}

// key derives the per-owner key for one purpose.
func (r keyRing) key(owner, keyVersion, purpose string) ([]byte, error) {
	secret, ok := r.secrets[keyVersion]
	if !ok {
		return nil, errKeys
	}
	return hkdf.Key(sha256.New, secret, []byte(owner), derivationInfo+purpose, derivedKeyBytes)
}

// fingerprint is the keyed digest of a canonical request: it proves two requests are the
// same without storing either.
func (r keyRing) fingerprint(owner, keyVersion string, canonical []byte) (string, error) {
	key, err := r.key(owner, keyVersion, purposeFinger)
	if err != nil {
		return "", err
	}
	mac := hmac.New(sha256.New, key)
	if _, writeErr := mac.Write(canonical); writeErr != nil {
		return "", writeErr
	}
	return hex.EncodeToString(mac.Sum(nil)), nil
}

func (r keyRing) aead(owner, keyVersion string) (cipher.AEAD, error) {
	key, err := r.key(owner, keyVersion, purposeResult)
	if err != nil {
		return nil, err
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

// seal encrypts a packed result, bound to its operation id: nonce followed by ciphertext.
func (r keyRing) seal(owner, keyVersion, operation string, nonce, plain []byte) ([]byte, error) {
	aead, err := r.aead(owner, keyVersion)
	if err != nil {
		return nil, err
	}
	if len(nonce) != nonceBytes {
		return nil, errKeys
	}
	return aead.Seal(append([]byte{}, nonce...), nonce, plain, []byte(operation)), nil
}

// open decrypts a sealed result. A result moved to another operation does not open.
func (r keyRing) open(owner, keyVersion, operation string, sealed []byte) ([]byte, error) {
	aead, err := r.aead(owner, keyVersion)
	if err != nil {
		return nil, err
	}
	if len(sealed) < nonceBytes {
		return nil, errKeys
	}
	return aead.Open(nil, sealed[:nonceBytes], sealed[nonceBytes:], []byte(operation))
}
