package session

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// Kind is the capture lane that admitted a session's audio. Sessions of
// different kinds never share a session row.
type Kind string

const (
	// ExternalUpload is a phone sync upload. It is the kind of every row that
	// predates kinds and of every admission that names none.
	ExternalUpload Kind = "external_upload"
	// NativeRecord is a sealed native recording bound to its recording conversation.
	NativeRecord Kind = "native_record"
	// WAL is audio settled from a device write-ahead log.
	WAL Kind = "wal"
)

// Normalize maps the empty kind to ExternalUpload and reports whether the kind is known.
func (k Kind) Normalize() (Kind, bool) {
	switch k {
	case "", ExternalUpload:
		return ExternalUpload, true
	case NativeRecord, WAL:
		return k, true
	}
	return k, false
}

// RecordRange is a sealed interval of a recording on the capture clock.
type RecordRange = rules.RecordRange

// Finish is a native recording's explicit Finish, bound to the finalization
// job revision and to the sealed upload that completed its audio.
type Finish struct {
	JobID          string  `json:"job_id"`
	Revision       int64   `json:"revision"`
	UploadRevision int64   `json:"upload_revision"`
	SealedAt       float64 `json:"sealed_at"`
}

// Valid reports whether every identity field is set. A job ID is a single
// Firestore document ID.
func (f Finish) Valid() bool {
	return f.JobID != "" && !strings.Contains(f.JobID, "/") && f.Revision > 0 && f.UploadRevision > 0 &&
		f.SealedAt > 0 && f.SealedAt < 1e11
}

// FinishDecision is the outcome of offering a Finish to a session.
type FinishDecision int

const (
	// FinishKeep leaves the recorded Finish unchanged: the offer is a replay or older.
	FinishKeep FinishDecision = iota
	// FinishReplace records the offered Finish and clears any completed promotion.
	FinishReplace
	// FinishConflict refuses an offer that claims the same revision with different evidence.
	FinishConflict
)

// AcceptFinish orders Finish offers. A later finalization revision, or a reseal
// of the same revision, supersedes; a replay or an older offer is kept as is.
func AcceptFinish(current *Finish, offered Finish) FinishDecision {
	switch {
	case current == nil:
		return FinishReplace
	case *current == offered:
		return FinishKeep
	case offered.Revision > current.Revision:
		return FinishReplace
	case offered.Revision < current.Revision:
		return FinishKeep
	case offered.JobID != current.JobID:
		return FinishConflict
	case offered.UploadRevision > current.UploadRevision:
		return FinishReplace
	case offered.UploadRevision < current.UploadRevision:
		return FinishKeep
	}
	return FinishConflict
}

// FinishPart is the settled capture evidence needed to recover a missed Finish.
type FinishPart struct {
	Start, End float64
	HasResult  bool
}
