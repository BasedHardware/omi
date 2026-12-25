package crypt

import (
	"crypto/hkdf"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
)

// OpenAAD decrypts an envelope sealed with associated data, as Python's sealed records are
// (database/recurring_voices.py:open_profile): standard padded base64 of nonce, ciphertext
// and tag under the user's key. Unlike Open, an empty envelope is unreadable, because Python
// cannot open one either. Every failure is ErrUnreadable and carries no detail.
func (c Codec) OpenAAD(uid, envelope string, aad []byte) ([]byte, error) {
	raw, err := base64.StdEncoding.Strict().DecodeString(envelope)
	if err != nil {
		return nil, ErrUnreadable
	}
	return c.OpenBinaryAAD(uid, raw, aad)
}

// OpenBinaryAAD verifies a raw nonce, ciphertext and tag bound to the given context.
func (c Codec) OpenBinaryAAD(uid string, raw, aad []byte) ([]byte, error) {
	aead, err := c.aead(uid)
	if err != nil {
		return nil, ErrUnreadable
	}
	if len(raw) < aead.NonceSize()+aead.Overhead() {
		return nil, ErrUnreadable
	}
	plaintext, err := aead.Open(nil, raw[:aead.NonceSize()], raw[aead.NonceSize():], aad)
	if err != nil {
		return nil, ErrUnreadable
	}
	return plaintext, nil
}

// SealBinaryAAD encrypts plaintext for a user with a fresh random nonce, bound to the given
// context: raw nonce, ciphertext and tag, as Python's transcript_multipart._seal_part stores.
func (c Codec) SealBinaryAAD(uid string, plaintext, aad []byte) ([]byte, error) {
	aead, err := c.aead(uid)
	if err != nil {
		return nil, err
	}
	nonce := make([]byte, aead.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		return nil, fmt.Errorf("nonce: %w", err)
	}
	return aead.Seal(nonce, nonce, plaintext, aad), nil
}

// OwnerMAC is HMAC-SHA256 of message under the user's derived key, as Python's
// hmac.digest(derive_key(uid), message, 'sha256').
func (c Codec) OwnerMAC(uid string, message []byte) ([]byte, error) {
	key, err := hkdf.Key(sha256.New, c.secret, []byte(uid), keyInfo, keyLength)
	if err != nil {
		return nil, fmt.Errorf("derive key: %w", err)
	}
	mac := hmac.New(sha256.New, key)
	mac.Write(message)
	return mac.Sum(nil), nil
}
