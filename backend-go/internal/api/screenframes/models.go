package screenframes

import (
	"errors"
	"time"
)

const (
	// MaxUploadBytes is the maximum input and stored image size.
	MaxUploadBytes = 10 << 20
	// BatchLimit is the largest device frame queue page.
	BatchLimit = 32
	// MaxTTLSeconds is the maximum temporary metadata lifetime.
	MaxTTLSeconds = 6 * 24 * 60 * 60
	// StripLimit is the maximum number of strip frames served.
	StripLimit = 6
	// TempPrefix identifies temporary frame pixels.
	TempPrefix = "temporary-"
	// PermanentPrefix identifies retained photo evidence.
	PermanentPrefix = "permanent-"
)

var (
	// ErrHistory denotes an old conversation outside free history.
	ErrHistory = errors.New("conversation outside free history")
	// ErrMissing denotes missing owner-scoped data.
	ErrMissing = errors.New("screen frames: missing")
	// ErrConversationCheck denotes an unavailable conversation status.
	ErrConversationCheck = errors.New("screen frames: conversation unavailable")
	// ErrFrameMissing denotes an absent screenshot.
	ErrFrameMissing = errors.New("screen frames: screenshot missing")
	// ErrDevice denotes a device, owner or request generation mismatch.
	ErrDevice = errors.New("screen frames: request owner mismatch")
	// ErrGeneration denotes unavailable account-generation authority.
	ErrGeneration = errors.New("screen frames: account generation unavailable")
	// ErrScreenshotState denotes an invalid stored setting or missing storage configuration.
	ErrScreenshotState = errors.New("screen frames: invalid screenshot state")
	// ErrConflict denotes a refused state transition or quota.
	ErrConflict = errors.New("screen frames: conflict")
)

// State is the frame-request lifecycle state.
type State string

// The states match the Python frame-request wire values.
const (
	Requested State = "requested"
	Claimed   State = "claimed"
	Uploaded  State = "uploaded"
	Attached  State = "attached"
	Offline   State = "offline"
	Pruned    State = "pruned"
	Failed    State = "failed"
	Expired   State = "expired"
	Cancelled State = "cancelled"
)

// Device is a device's identity within an account generation.
type Device struct {
	ID         string `json:"device_id"`
	Generation int64  `json:"account_generation"`
}

// FrameRequest is persisted queue metadata and its client representation.
type FrameRequest struct {
	ID           string     `json:"request_id" firestore:"request_id"`
	Owner        string     `json:"uid" firestore:"uid"`
	DeviceID     string     `json:"device_id" firestore:"device_id"`
	Generation   int64      `json:"account_generation" firestore:"account_generation"`
	Dedupe       string     `json:"dedupe_key" firestore:"dedupe_key"`
	Window       int64      `json:"dedupe_window" firestore:"dedupe_window"`
	Attempt      int64      `json:"attempt_number" firestore:"attempt_number"`
	Conversation *string    `json:"conversation_id" firestore:"conversation_id,omitempty"`
	Screenshot   *string    `json:"screenshot_id" firestore:"screenshot_id,omitempty"`
	State        State      `json:"state" firestore:"state"`
	Created      time.Time  `json:"created_at" firestore:"created_at"`
	Expires      time.Time  `json:"expires_at" firestore:"expires_at"`
	ClaimedAt    *time.Time `json:"claimed_at" firestore:"claimed_at,omitempty"`
	UploadedAt   *time.Time `json:"uploaded_at" firestore:"uploaded_at,omitempty"`
	AttachedAt   *time.Time `json:"attached_at" firestore:"attached_at,omitempty"`
	Reason       *string    `json:"terminal_reason" firestore:"terminal_reason,omitempty"`
	Bytes        int        `json:"byte_count" firestore:"byte_count"`
	ContentType  *string    `json:"content_type" firestore:"content_type,omitempty"`
	Storage      *string    `json:"storage_id" firestore:"storage_id,omitempty"`
	Cleanup      string     `json:"cleanup_state" firestore:"cleanup_state"`
	CleanupTries int        `json:"cleanup_attempts" firestore:"cleanup_attempts"`
	CleanupNext  *time.Time `json:"cleanup_next_attempt_at" firestore:"cleanup_next_attempt_at,omitempty"`
}

// Active reports whether a state counts toward a live device quota.
func (s State) Active() bool { return s == Requested || s == Claimed || s == Uploaded }

// Valid reports whether a state is part of the wire contract.
func (s State) Valid() bool {
	switch s {
	case Requested, Claimed, Uploaded, Attached, Offline, Pruned, Failed, Expired, Cancelled:
		return true
	default:
		return false
	}
}

// Live reports whether the row is in an active state before its expiry.
func (r FrameRequest) Live(now time.Time) bool { return r.State.Active() && now.Before(r.Expires) }

// Envelope is the frame request route response.
type Envelope struct {
	Request      FrameRequest `json:"request"`
	Deduplicated bool         `json:"deduplicated"`
}

// CreateRequest is a new frame request intent.
type CreateRequest struct {
	Device
	Dedupe       string  `json:"dedupe_key"`
	Conversation *string `json:"conversation_id"`
	Screenshot   *string `json:"screenshot_id"`
	TTL          *int64  `json:"requested_ttl_seconds"`
}

// StateUpdate is a device's requested lifecycle transition.
type StateUpdate struct {
	Device
	State       State   `json:"state"`
	Reason      *string `json:"terminal_reason"`
	Storage     *string `json:"storage_id"`
	Bytes       int     `json:"byte_count"`
	ContentType *string `json:"content_type"`
}

// Promotion attaches an uploaded request to its conversation.
type Promotion struct {
	Device
	Conversation string `json:"conversation_id"`
}

// ActivityRow is a stored screen observation on the list wire.
type ActivityRow map[string]any

// ActivityQuery is the bounded screen activity lookup.
type ActivityQuery struct {
	Summary         bool
	Start, End, App string
	Limit           int
}

// Ground is the palette persisted alongside approved screenshots.
type Ground struct {
	Stops     []string `json:"stops" firestore:"stops"`
	IsNeutral bool     `json:"is_neutral" firestore:"is_neutral"`
}

// Frame is approved screenshot metadata.
type Frame struct {
	ID          string    `json:"id" firestore:"id"`
	Captured    time.Time `json:"captured_at" firestore:"captured_at"`
	Role        string    `json:"role" firestore:"role"`
	Rank        int       `json:"rank" firestore:"rank"`
	Caption     string    `json:"caption" firestore:"caption"`
	Labels      []string  `json:"labels" firestore:"labels"`
	Badge       *string   `json:"source_badge" firestore:"source_badge"`
	Width       int       `json:"width" firestore:"width"`
	Height      int       `json:"height" firestore:"height"`
	Ground      *Ground   `json:"ground" firestore:"ground"`
	Suitability float64   `json:"-" firestore:"banner_suitability"`
}

// StoredSet is checked metadata, with no bearer URLs.
type StoredSet struct {
	Owner       string
	Revision    int64
	Frames      []Frame
	Adjudicated *time.Time
	Selection   *string
	Trusted     *string
}

// Opaque reports whether a value is one safe owner-scoped identifier.
func Opaque(s string) bool {
	if s == "" || s == "." || s == ".." {
		return false
	}
	for _, r := range s {
		if r <= 32 || r == '/' || r == '\\' || r == 127 {
			return false
		}
	}
	return true
}
