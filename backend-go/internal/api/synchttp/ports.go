// Package synchttp implements the sync HTTP units.
package synchttp

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Metadata is implemented with syncstore and docstore's deletion fence.
type Metadata interface {
	Check(context.Context, apix.Call) error
	Load(context.Context, apix.Call, string, string, any) (bool, error)
	Claim(context.Context, apix.Call, string, string, map[string]any) (bool, error)
	End(context.Context, apix.Call, string, map[string]any) (bool, error)
}

// Cache reserves a poll or claims a manifest fingerprint.
type Cache interface {
	Poll(context.Context, apix.Call) (bool, error)
	Coverage(context.Context, apix.Call) (int, error)
	Manifest(context.Context, apix.Call, string, string) (bool, error)
	WaitHint(context.Context, apix.Call, string) (bool, error)
}

// File identifies one immutable WAL, including its unshifted clock.
type File struct {
	Name      string  `firestore:"name"`
	SHA256    string  `firestore:"sha256"`
	Timestamp float64 `firestore:"timestamp"`
	Size      int     `firestore:"size"`
}

// Object pins the staged generation. Replays must recover the same generation.
type Object struct {
	File       File   `firestore:"file"`
	Key        string `firestore:"key"`
	Generation int64  `firestore:"generation"`
}

// Sparse names the exact original to reconstruct from Listen packs.
type Sparse struct {
	Conversation string `json:"conversation"`
	Name         string `json:"name"`
	SHA256       string `json:"sha256"`
	Root         string `json:"root"`
	Hour         *int64 `json:"hour"`
	Epoch        *int64 `json:"epoch"`
	First        *int64 `json:"first"`
	Count        int    `json:"count"`
}

// BlobStager creates or verifies immutable objects and reconstructs sparse WALs.
type BlobStager interface {
	Stage(context.Context, apix.Call, string, File, []byte) (Object, error)
	Recover(context.Context, apix.Call, Sparse, []byte) ([]byte, error)
}

// Batch contains references only. JobID keys the content lease, not the public session handle.
type Batch struct {
	ClientPlatform                                                       string
	Locked                                                               bool
	Files                                                                []File
	JobID, ContentID, Conversation, Session, Repair, EndID, Device, Lane string
	Start, End                                                           *float64
	Received                                                             time.Time
	Objects                                                              []Object
	Headers                                                              map[string][]string
}

// Status describes a durable worker receipt.
type Status struct {
	ReceiptFiles            *any     `json:"-"`
	EmptyReason, EmptyError bool     `json:"-"`
	SpeechSeconds           *float64 `json:"speech_seconds,omitempty"`
	JobID                   string   `json:"job_id"`
	State                   string   `json:"status"`
	Files                   int      `json:"total_files"`
	Segments                int      `json:"total_segments"`
	Processed               int      `json:"processed_segments"`
	Successful              int      `json:"successful_segments"`
	Failed                  int      `json:"failed_segments"`
	Result                  *Result  `json:"result,omitempty"`
	Error                   string   `json:"error,omitempty"`
	Lane                    string   `json:"lane"`
	Reason                  string   `json:"reason_code,omitempty"`
	Retry                   *int     `json:"retry_after,omitempty"`
	Age                     *int     `json:"recording_age_seconds,omitempty"`
	Poll                    *int     `json:"poll_after_ms,omitempty"`
}

// AdmissionReceipt binds the durable worker acknowledgement to the original
// owner-scoped content HMAC. A session handle identifies decoded chunks and
// cannot itself prove which original WALs the worker accepted.
type AdmissionReceipt struct {
	ContentID string
	Status    Status
}

// SyncProcessor durably admits work and reads the worker's current projection.
type SyncProcessor interface {
	Preflight(context.Context, apix.Call, Batch) (Admission, error)
	Admit(context.Context, apix.Call, Batch) (AdmissionReceipt, error)
	Lookup(context.Context, apix.Call, string, bool) (Status, bool, error)
	Release(context.Context, apix.Call, string) error
}

// ReceiptWaiter long-polls for worker completion notes. Wait subscribes before it reads the
// notes of jobs that already finished, then returns the named jobs that have a note or the
// first one published within its window. An empty answer means none finished in time, or the
// request or instance is ending. ErrTransportDown sends every job to the status poll.
type ReceiptWaiter interface {
	Wait(context.Context, apix.Call, []string) ([]string, error)
}

// Experiments answers a reliability experiment for the caller's account, as Python's
// config/reliability_experiments.enabled does. Any failure reads as off.
type Experiments interface {
	Enabled(context.Context, apix.Call, string) bool
}

// PlaybackRequest includes only owner-checked files.
type PlaybackRequest struct {
	Platform, Version                           string
	Action, Conversation, FileID, Format, Range string
	Files                                       []map[string]any
	Epoch                                       any
}

// Playback holds either cached metadata, pending state or a byte range.
type Playback struct {
	State, Message                   string
	Count                            *int
	Files                            []AudioURL
	Conversation                     map[string]any
	Poll                             *int
	ContentType, Extension, Location string
	Missing                          bool
	Audio                            []byte
}

// AudioURL preserves null fields for uncached files.
type AudioURL struct {
	ID          string     `json:"id"`
	Status      string     `json:"status"`
	URL         *string    `json:"signed_url"`
	ContentType *string    `json:"content_type"`
	Duration    apix.Float `json:"duration"`
}

// Task contains parsed Cloud Tasks arguments.
type Task struct {
	Action, Kind, UID, Conversation, FileID string
	Retry                                   int
	Ages                                    bool
	Payload                                 map[string]json.RawMessage
}

// Outcome is the worker disposition or census counters.
type Outcome struct {
	State, Reason string
	Report        map[string]any
}

// Auxiliary provides playback, retry proofs and internal worker execution.
type Auxiliary interface {
	Play(context.Context, apix.Call, PlaybackRequest) (Playback, error)
	Run(context.Context, apix.Call, Task) (Outcome, error)
	Retry(context.Context, apix.Call, Probe) (int, error)
	Recovery(context.Context, apix.Call, Probe) (string, int64, error)
}

// Ports holds dependencies and feature switches. Construction has no effects.
type Ports struct {
	// LegacyMissing proves absence from both live and retired Python status stores.
	LegacyMissing func(context.Context, apix.Call, string) bool
	LeaseServing  func(string) bool
	OrdinaryOnly  bool
	RecordLog     func(string)
	Store         Metadata
	Cache         Cache
	Blobs         BlobStager
	Processor     SyncProcessor
	Receipts      ReceiptWaiter
	// Gate, when set, also requires ReceiptLongPoll for the account before receipts/wait
	// answers; an account it is off for gets the unknown-route 404, as in Python.
	Gate Experiments
	// Fallback, when set, counts a degraded answer: FallbackTransport when the receipt waiter
	// lost Redis and every job goes to the status poll, FallbackLimiter when the poll counter
	// failed and the request was let through.
	Fallback func(reason string)
	// Polled, when set, counts a status poll past validation and whether it was throttled
	// (Python omi_sync_job_poll_requests_total and omi_sync_job_poll_throttled_total).
	Polled           func(throttled bool)
	StatusReadBudget time.Duration
	// RetryMarked, when set, counts what the phone sees of an upload 503
	// (Python omi_sync_upload_retry_mark_total).
	RetryMarked                         func(method, outcome, client, reason string)
	Aux                                 Auxiliary
	Clock                               clock.Clock
	Secret                              []byte
	CaptureEnd, ReceiptWait, PacketDiff bool
}
