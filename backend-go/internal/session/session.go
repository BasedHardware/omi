// Package session defines the Go batch session log.
package session

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"time"
)

type IdempotencyKey string

// Key hashes a length-prefixed authenticated UID, binary64 capture start and
// the SHA-256 of the audio bytes. Equal capture clocks have one representation.
func Key(uid string, captureStart float64, content [sha256.Size]byte) IdempotencyKey {
	h := sha256.New()
	h.Write(binary.BigEndian.AppendUint64(nil, uint64(len(uid))))
	h.Write([]byte(uid))
	h.Write(binary.BigEndian.AppendUint64(nil, math.Float64bits(captureStart+0)))
	h.Write(content[:])
	return IdempotencyKey(hex.EncodeToString(h.Sum(nil)))
}

func (k IdempotencyKey) UploadID() string { return "bp_go_" + string(k) }

type State string

const (
	Silent   State = "silent"
	Pending  State = "pending"
	Reserved State = "reserved"
	Complete State = "complete"
	Failed   State = "failed"
)

type Route string

const (
	GPU      Route = "gpu"
	Modulate Route = "modulate"
	Soniox   Route = "soniox"
)

type ObjectRef struct {
	URI        string
	Generation int64
}

// Chunk capture clocks are seconds since Unix epoch. SpeechSeconds and Result
// are populated at settlement. Result uses the existing batch worker JSON.
type Chunk struct {
	UID           string
	Key           IdempotencyKey
	SessionID     string
	CaptureStart  float64
	CaptureEnd    float64
	ReceivedAt    time.Time
	State         State
	Route         Route
	Object        ObjectRef
	Metadata      json.RawMessage
	Result        json.RawMessage
	SpeechSeconds float64
	Paid          bool
}

type Session struct {
	UID                 string
	ID                  string
	ConversationID      string
	Live                bool
	CaptureStart        float64
	CaptureEnd          float64
	LastChunkAt         time.Time
	DirtySince          time.Time
	LastResultAt        time.Time
	Revision            int64
	Flushed             int64
	DeletedAt           time.Time
	SummaryAt           time.Time
	Metadata            Metadata
	Protection          string
	FirstFlush          bool
	Empty, DrainedEmpty bool
	ConversationVersion time.Time
}

// OwnerUsage is incremented in the same transaction that settles a chunk.
type OwnerUsage struct {
	UID           string
	SpeechSeconds float64
	PaidCalls     int64
}

type Conversation struct {
	ID         string
	Live       bool
	Protection string
	Version    time.Time
}

type Result struct {
	Payload       json.RawMessage
	SpeechSeconds float64
	Paid          bool
	Failed        bool
}

var (
	ErrInvalid = errors.New("session: invalid input")
	ErrAbsent  = errors.New("session: row absent")
	ErrLease   = errors.New("session: reservation absent or superseded")
	ErrDeleted = errors.New("session: conversation deleted")
)

const CaptureGap = 2 * time.Minute

// Metadata carries edge facts needed by compute and conversation publication.
// The owner comes exclusively from the tenant scope.
type Metadata struct {
	EngineEpoch       int64        `json:"engine_epoch"`
	PrivacyGeneration int64        `json:"privacy_generation"`
	Language          string       `json:"language"`
	Source            string       `json:"source"`
	ClientDeviceID    string       `json:"client_device_id"`
	ConversationID    string       `json:"conversation_id"`
	Locked            bool         `json:"is_locked"`
	Fresh             bool         `json:"fresh"`
	UntrustedCapture  bool         `json:"untrusted_capture"`
	VendorSpans       []SpeechSpan `json:"vendor_spans,omitempty"`
	VendorSkip        bool         `json:"vendor_skip,omitempty"`
}

// SpeechSpan is a strict local VAD interval on a normalized chunk's clock.
type SpeechSpan struct {
	Start float64 `json:"start"`
	End   float64 `json:"end"`
}

func SpeechLength(spans []SpeechSpan, duration float64) (float64, error) {
	var seconds, previous float64
	for _, span := range spans {
		if !(span.Start >= previous && span.End > span.Start && span.End <= duration+1.0/16000) {
			return 0, ErrInvalid
		}
		seconds += span.End - span.Start
		previous = span.End
	}
	return seconds, nil
}
