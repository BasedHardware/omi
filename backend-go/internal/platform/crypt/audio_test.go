package crypt

import (
	"bytes"
	"encoding/hex"
	"errors"
	"testing"
)

// pythonAudioChunk is encrypt_audio_chunk(b'hello custody', 'uid-1') under this secret with
// os.urandom patched to bytes(range(12)), from pushd's testdata/custody/generate.py.
const (
	pythonAudioSecret = "omi-test-secret-0123456789abcdefghijklmnop"
	pythonAudioChunk  = "00000029000102030405060708090a0b166d50b2da02be192eb9fa60c1d9d68abdfd6c96f7dfaf10f14a5a0e50"
)

func TestAudioChunkMatchesPythonAndRoundTrips(t *testing.T) {
	t.Parallel()
	c := New(pythonAudioSecret)
	nonce := []byte{0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11}
	got, err := c.SealAudioChunkWithNonce("uid-1", []byte("hello custody"), nonce)
	if err != nil || hex.EncodeToString(got) != pythonAudioChunk {
		t.Fatalf("chunk = %x, %v; want Python's %s", got, err, pythonAudioChunk)
	}
	sealed, err := c.SealAudioChunk("uid-1", []byte("pcm"))
	if err != nil {
		t.Fatal(err)
	}
	stream := append(append([]byte{}, got...), sealed...)
	first, used, err := c.OpenAudioChunk("uid-1", stream)
	if err != nil || string(first) != "hello custody" || used != len(got) {
		t.Fatalf("first chunk = %q, %d, %v", first, used, err)
	}
	second, _, err := c.OpenAudioChunk("uid-1", stream[used:])
	if err != nil || !bytes.Equal(second, []byte("pcm")) {
		t.Fatalf("second chunk = %q, %v", second, err)
	}
	if _, _, err := c.OpenAudioChunk("uid-2", got); !errors.Is(err, ErrUnreadable) {
		t.Fatal("another owner's key must not open the chunk")
	}
	if _, _, err := c.OpenAudioChunk("uid-1", got[:len(got)-1]); !errors.Is(err, ErrUnreadable) {
		t.Fatal("a truncated chunk must be refused")
	}
}
