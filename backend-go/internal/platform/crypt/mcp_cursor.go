package crypt

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hkdf"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
)

// MCPCursor seals or opens the hosted transcript continuation with Python's
// domain-separated key. The owner and read options are authenticated as AAD.
func (c Codec) MCPCursor(token string, position, aad []byte) ([]byte, error) {
	if len(c.secret) < MinSecretBytes {
		return nil, ErrWeakSecret
	}
	key, err := hkdf.Key(sha256.New, c.secret, nil, "mcp-transcript-cursor-v1", 32)
	if err != nil {
		return nil, err
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	box, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	if token == "" {
		nonce := make([]byte, box.NonceSize())
		rand.Read(nonce)
		sealed := box.Seal(nonce, nonce, position, aad)
		return []byte(base64.RawURLEncoding.EncodeToString(sealed)), nil
	}
	raw, err := base64.RawURLEncoding.Strict().DecodeString(token)
	if err != nil || len(raw) < box.NonceSize()+box.Overhead() || base64.RawURLEncoding.EncodeToString(raw) != token {
		return nil, ErrUnreadable
	}
	return box.Open(nil, raw[:box.NonceSize()], raw[box.NonceSize():], aad)
}
