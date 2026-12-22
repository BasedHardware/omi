package crypt

import (
	"crypto/rand"
	"encoding/binary"
	"fmt"
	"math"
)

// SealAudioChunk is encrypt_audio_chunk: one length-prefixed chunk of 4-byte big-endian
// length, 12-byte nonce, then ciphertext and tag. Chunks concatenate without decryption,
// and Python's decrypt_audio_chunk reads what this writes.
func (c Codec) SealAudioChunk(uid string, plaintext []byte) ([]byte, error) {
	return c.SealAudioChunkWithNonce(uid, plaintext, nil)
}

// SealAudioChunkWithNonce is SealAudioChunk with a caller-chosen nonce. It exists only to
// reproduce known-answer vectors; production code calls SealAudioChunk.
func (c Codec) SealAudioChunkWithNonce(uid string, plaintext, nonce []byte) ([]byte, error) {
	aead, err := c.aead(uid)
	if err != nil {
		return nil, err
	}
	if nonce == nil {
		nonce = make([]byte, aead.NonceSize())
		if _, readErr := rand.Read(nonce); readErr != nil {
			return nil, fmt.Errorf("nonce: %w", readErr)
		}
	}
	if len(nonce) != aead.NonceSize() {
		return nil, ErrUnreadable
	}
	size := len(nonce) + len(plaintext) + aead.Overhead()
	if size < 0 || size > math.MaxUint32 {
		return nil, ErrUnreadable
	}
	out := make([]byte, 4, 4+size)
	binary.BigEndian.PutUint32(out, uint32(size))
	out = append(out, nonce...)
	return aead.Seal(out, nonce, plaintext, nil), nil
}

// OpenAudioChunk is decrypt_audio_chunk for one chunk at the start of data: it returns the
// plaintext and the bytes consumed.
func (c Codec) OpenAudioChunk(uid string, data []byte) ([]byte, int, error) {
	aead, err := c.aead(uid)
	if err != nil || len(data) < 4 {
		return nil, 0, ErrUnreadable
	}
	size := int(binary.BigEndian.Uint32(data))
	if size < aead.NonceSize()+aead.Overhead() || len(data)-4 < size {
		return nil, 0, ErrUnreadable
	}
	sealed := data[4 : 4+size]
	plaintext, err := aead.Open(nil, sealed[:aead.NonceSize()], sealed[aead.NonceSize():], nil)
	if err != nil {
		return nil, 0, ErrUnreadable
	}
	return plaintext, 4 + size, nil
}
