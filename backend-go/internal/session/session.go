// Package session defines the Go batch session log.
package session

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"time"
)

// IdempotencyKey identifies an owner's chunk by capture time and content.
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

// SessionID is the standalone ID when this chunk starts a session.
func (k IdempotencyKey) SessionID() string { return "bss_" + string(k) }

// SuccessorID names the session that takes a closed session's later speech.
func SuccessorID(id string) string {
	sum := sha256.Sum256([]byte("session-successor\x00" + id))
	return "bss_" + hex.EncodeToString(sum[:])
}

// ReplayFence identifies a purged chunk that joined another chunk's session.
// A slash keeps these local fences disjoint from Firestore conversation IDs.
func (k IdempotencyKey) ReplayFence() string { return "chunk/" + string(k) }

// UploadID derives the public upload handle for the chunk key.
func (k IdempotencyKey) UploadID() string { return "bp_go_" + string(k) }

// State tracks a chunk from admission to settlement.
type State string

const (
	// Silent marks a chunk admitted without speech.
	Silent State = "silent"
	// Pending marks a chunk awaiting compute.
	Pending State = "pending"
	// Reserved marks a chunk with an outstanding compute reservation.
	Reserved State = "reserved"
	// Complete marks a chunk with a successful settlement.
	Complete State = "complete"
	// Failed marks a chunk with a terminal failure.
	Failed State = "failed"
)

// Route identifies the compute provider for a chunk.
type Route string

const (
	// GPU routes a chunk to the GPU worker pool.
	GPU Route = "gpu"
	// Modulate routes a chunk to the reserved Modulate adapter.
	Modulate Route = "modulate"
	// Soniox routes a chunk to the reserved Soniox adapter.
	Soniox Route = "soniox"
)

// Funding records who funds a chunk's compute. The edge decides it once at
// admission from the signed owner proof; it is never read from the request
// body. An empty value is platform funding, so rows admitted before BYOK
// support keep their meaning.
type Funding string

const (
	// PlatformFunded chunks wait on platform entitlement and are metered in owner_usage.
	PlatformFunded Funding = ""
	// BYOKFunded chunks belong to an owner whose validated keys exempt them from
	// platform allowance. As in Python's batch route, speech still uses managed
	// credentials: no customer key reaches this service.
	BYOKFunded Funding = "byok"
)

// ObjectRef identifies a version of a staged object.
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
	Kind          Kind
	// HeldCopy says that an upload reuses a stored copy under a hold.
	HeldCopy bool
	// ResultRevision is the session revision that added the result, zero when unknown.
	ResultRevision int64
}

// Session tracks the publication state of a group of captured chunks.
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
	RetentionGeneration int64 // Locked native Record permission for summary dispatch.
	Flushed             int64
	DeletedAt           time.Time
	SummaryAt           time.Time
	// SummaryReopened means words joined after the session's notes were first requested.
	SummaryReopened     bool
	Metadata            Metadata
	Protection          string
	FirstFlush          bool
	Empty, DrainedEmpty bool
	ConversationVersion time.Time
	Kind                Kind
	RecordRanges        []RecordRange
	// Finish is a native recording's explicit Finish. FinishedAt is when its
	// promotion was published; it is cleared when a later Finish replaces it.
	Finish     *Finish
	FinishedAt time.Time
	// Drained means no chunk of the session awaits compute.
	Drained bool
	// DeviceTarget is the live recording matched before the first write, "" when
	// none was, and nil when nobody looked.
	DeviceTarget *string
	// DeviceUnsavedSince is when the first audio arrived of a session that may
	// have matched a recording nobody saved. Zero means no match was lost.
	DeviceUnsavedSince time.Time
}

// MatchesDevice reports whether a session finds its recording by capture device.
func (s Session) MatchesDevice() bool {
	kind, _ := s.Kind.Normalize()
	return kind == ExternalUpload && !s.Metadata.UntrustedCapture && !s.Metadata.Returned &&
		s.Metadata.ConversationID == "" && s.Metadata.ClientDeviceID != ""
}

// OwnerUsage is incremented in the same transaction that settles a chunk.
type OwnerUsage struct {
	UID           string
	SpeechSeconds float64
	PaidCalls     int64
}

// Conversation identifies the document selected for a session.
type Conversation struct {
	ID         string
	Live       bool
	Protection string
	Version    time.Time
}

// Result carries settled recognition output and usage evidence.
type Result struct {
	SpeechDetectedNoText bool
	Payload              json.RawMessage
	SpeechSeconds        float64
	Paid                 bool
	Failed               bool
	// FailureReason is a closed cause kept on a failed chunk.
	FailureReason string
}

// InitializationDeletionError identifies a witnessed deletion before SQL saved the binding.
type InitializationDeletionError struct{ ID string }

func (InitializationDeletionError) Error() string { return ErrDeleted.Error() }
func (InitializationDeletionError) Unwrap() error { return ErrDeleted }

// ClosedError means a conversation takes no more speech: it was merged into another one, or its
// owner shared or edited it. Nothing was written.
type ClosedError struct {
	BlockedRetries []IdempotencyKey // These must stay with the original session.
	Keys           []IdempotencyKey // Chunks the conversation refused.
	Rest           bool             // Other chunks may still be published.
	Untouched      bool             // The conversation has never shown any speech.
}

func (ClosedError) Error() string { return "session: conversation takes no more speech" }

// DeletedWords is a chunk with words that its owner had deleted when they were about to be shown.
type DeletedWords struct {
	Shown        json.RawMessage // The result without them. Nil when no word is left.
	ShownWithout [][2]float64    // Metadata.DeletedTime of what is shown.
	Hidden       json.RawMessage // The result with only them.
	Metadata     json.RawMessage // Of the chunk that brings them back.
	At           time.Time       // The last of these deletions. Zero when no mark says.
	By           []string        // These deletions, by conversation.
	Sure         bool            // All of the hidden words lie in time that was surely deleted, without a clock margin.
}

var (
	// ErrInvalid indicates invalid session input.
	ErrInvalid = errors.New("session: invalid input")
	// ErrExpired reports an admission refused because it could not commit by
	// UploadDetails.AcceptBy. Nothing was written.
	ErrExpired = errors.New("session: admission deadline passed")
	// ErrAbsent indicates that the requested session or chunk is missing.
	ErrAbsent = errors.New("session: row absent")
	// ErrLease indicates a missing or superseded compute reservation.
	ErrLease = errors.New("session: reservation absent or superseded")
	// ErrDeleted indicates that the target conversation was deleted.
	ErrDeleted = errors.New("session: conversation deleted")
	// ErrUnlinked is an ErrDeleted that may be the session's own empty cleanup, whose
	// SQL commit was lost. Only recovery can tell it from an owner's deletion.
	ErrUnlinked = fmt.Errorf("%w or unlinked", ErrDeleted)
	// ErrCopyGone means that the bucket no longer has the staged copy a chunk names.
	ErrCopyGone = errors.New("session: staged copy gone")
	// ErrMissingBinding leaves an ambiguous initialization pending for recovery.
	ErrMissingBinding = errors.New("session: missing initialization binding")
	// ErrInitializeAbsent is a missing binding with no trace of a write. Once the
	// earlier transaction has expired, the write either never landed or was deleted.
	ErrInitializeAbsent = fmt.Errorf("%w: no write found", ErrMissingBinding)
	// ErrInitializeRefused means the writer rejected initialization before commit.
	ErrInitializeRefused = errors.New("session: initialization refused before commit")
)

// CaptureGap bounds the gap between chunks in one session.
const CaptureGap = 2 * time.Minute

// Metadata carries edge facts needed by compute and conversation publication.
// The owner comes exclusively from the tenant scope.
type Metadata struct {
	JournalGeneration *int64       `json:"journal_generation,omitempty"`
	HoldContent       string       `json:"hold_content,omitempty"`
	HoldPeriod        string       `json:"hold_period,omitempty"`
	HoldRelease       string       `json:"hold_release,omitempty"`
	HoldAcceptedAt    *time.Time   `json:"hold_accepted_at,omitempty"` // When the server took the held audio in.
	EngineEpoch       int64        `json:"engine_epoch"`
	PrivacyGeneration int64        `json:"privacy_generation"`
	Language          string       `json:"language"`
	Source            string       `json:"source"`
	ClientDeviceID    string       `json:"client_device_id"`
	ClientPlatform    string       `json:"client_platform,omitempty"`
	Geolocation       *Geolocation `json:"geolocation,omitempty"`
	ConversationID    string       `json:"conversation_id"`
	Locked            bool         `json:"is_locked"`
	Fresh             bool         `json:"fresh"`
	UntrustedCapture  bool         `json:"untrusted_capture"`
	RecoveryID        string       `json:"recovery_id,omitempty"`
	VendorSpans       []SpeechSpan `json:"vendor_spans,omitempty"`
	VendorSkip        bool         `json:"vendor_skip,omitempty"`
	// Funding is set by the edge from the owner proof. A request body that
	// supplies it is refused.
	Funding Funding `json:"funding,omitempty"`
	// PhoneRetry requires a readable publication before releasing the phone copy.
	PhoneRetry bool `json:"phone_retry,omitempty"`
	// GPUHandover is the speech to transcribe in a chunk the GPU failed and a
	// vendor now owns. Only the store sets it. It is separate from VendorSpans so
	// that a worker built before handovers finds no spans and sends nothing.
	GPUHandover []SpeechSpan `json:"gpu_handover,omitempty"`
	// VendorJob is the Soniox job already paid for this chunk. Only the store sets it.
	VendorJob string `json:"vendor_job,omitempty"`
	// VendorResend is why the chunk got its second vendor send. Only the store sets it.
	VendorResend string `json:"vendor_resend,omitempty"`
	// DeletedTime is the time of a chunk, in seconds from its start, whose words were taken out of it because of a
	// deletion. Its sound is not saved. Only the store sets it.
	DeletedTime [][2]float64 `json:"deleted_time,omitempty"`
	// TakenApart marks a chunk whose hidden words were taken out of it. That is done once, when its words are first
	// shown. Only the store sets it.
	TakenApart bool `json:"taken_apart,omitempty"`
	// Returned marks words that a deletion hid and an operator brought back. They are a conversation of their own
	// and join no other. Only the store sets it.
	Returned bool `json:"returned,omitempty"`
	// HiddenFrom are the conversations that returned words were hidden from. If another deletion hides them once more,
	// deleting one of these still erases them. Only the store sets it.
	HiddenFrom []string `json:"hidden_from,omitempty"`
	// V3 is Python's verdict that the owner's new speech feeds the v3 builder.
	V3 bool `json:"v3,omitempty"`
}

// ResendRecovered marks a chunk an old worker failed and the one-time rescue sent again.
const ResendRecovered = "recovered"

// StoreOnly reports a value that only the store may set, so no request carries it.
func (m Metadata) StoreOnly() bool {
	return m.PhoneRetry || m.GPUHandover != nil || m.VendorJob != "" || m.VendorResend != "" || m.DeletedTime != nil || m.TakenApart || m.Returned || m.HiddenFrom != nil
}

// Geolocation mirrors backend/models/geolocation.py after Python validated and resolved it.
type Geolocation struct {
	GooglePlaceID *string    `json:"google_place_id"`
	Latitude      float64    `json:"latitude"`
	Longitude     float64    `json:"longitude"`
	Address       *string    `json:"address"`
	LocationType  *string    `json:"location_type"`
	CapturedAt    *time.Time `json:"captured_at"`
	CaptureSource *string    `json:"capture_source"`
	Accuracy      *float64   `json:"accuracy"`
	Altitude      *float64   `json:"altitude"`
}

// SpeechSpan is a strict local VAD interval on a normalized chunk's clock.
type SpeechSpan struct {
	Start float64 `json:"start"`
	End   float64 `json:"end"`
}

// SpeechLength validates speech spans and returns their total duration.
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
