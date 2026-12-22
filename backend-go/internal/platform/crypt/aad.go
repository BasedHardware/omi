package crypt

import "encoding/base64"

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
