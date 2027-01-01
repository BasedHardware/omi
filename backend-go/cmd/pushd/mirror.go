package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"hash"
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const mirrorPath = "/v1/trigger/mirror"

type custodyMirror struct {
	id               string
	key              []byte
	buffer           *pushd.WindowBuffer
	chain            hash.Hash
	windows, samples int64
}

func newMirror(r *http.Request, rate int) *custodyMirror {
	id := r.URL.Query().Get("mirror_id")
	raw, err := hex.DecodeString(id)
	if err != nil || len(raw) != 16 || hex.EncodeToString(raw) != id {
		return nil
	}
	key, err := hex.DecodeString(r.Header.Get("X-Mirror-Key"))
	if err != nil || len(key) != sha256.Size {
		return nil
	}
	return &custodyMirror{id: id, key: key, chain: sha256.New(), buffer: pushd.NewWindowBuffer(rate, "mirror", r.URL.Query().Get("audio_timeline") == "2")}
}

func (m *custodyMirror) accept(a pushd.Action) error {
	switch a.Kind {
	case pushd.ActCustody:
		closed, err := m.buffer.Append(a.Run)
		if err != nil {
			return err
		}
		for _, sealed := range closed {
			if err := m.add(sealed); err != nil {
				return err
			}
		}
	case pushd.ActConversation:
		if a.Switch.From != a.Switch.To {
			return m.cut()
		}
	case pushd.ActProcessClose:
		return m.cut()
	case pushd.ActNone, pushd.ActReply:
	}
	return nil
}

func (m *custodyMirror) cut() error {
	sealed, ok, err := m.buffer.Cut()
	if err != nil || !ok {
		return err
	}
	return m.add(sealed)
}

// Fixed-width encoding shared with WindowDigest. Neither the per-socket key nor
// any individual conversation or PCM digest leaves this accumulator.
func (m *custodyMirror) add(sealed pushd.SealedWindow) error {
	w := sealed.Window()
	seq, n := w.FirstSequence, w.Samples()
	if seq < 0 || n < 0 {
		return pushd.ErrCustodyWindow
	}
	cid := hmac.New(sha256.New, m.key)
	cid.Write([]byte(w.ConversationID))
	m.chain.Write(cid.Sum(nil))
	m.chain.Write(binary.BigEndian.AppendUint64(nil, uint64(seq)))
	m.chain.Write(binary.BigEndian.AppendUint64(nil, uint64(n)))
	pcm := sha256.Sum256(w.PCM)
	m.chain.Write(pcm[:])
	gap := byte(0)
	if w.Frames[0].GapBefore {
		gap = 1
	}
	m.chain.Write([]byte{gap})
	m.windows++
	m.samples += n
	return nil
}

func (m *custodyMirror) digest() string { return hex.EncodeToString(m.chain.Sum(nil)) }
