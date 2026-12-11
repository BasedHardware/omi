// Package conversationviews reads the conversation detail snapshot for the staged Go port.
package conversationviews

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var (
	// ErrMissing means the row is absent or excluded from this read.
	ErrMissing = errors.New("conversation not found")
	// ErrLocked means the stored conversation requires a paid plan.
	ErrLocked = errors.New("conversation locked")
	// ErrUnsupported means this draft cannot project the stored row yet.
	ErrUnsupported = errors.New("conversation projection unavailable")
)

// Store reads a tenant's conversation documents through their deletion fence.
type Store struct {
	docs  *docstore.Store
	codec crypt.Codec
}

// New constructs a read adapter with the configured transcript codec.
func New(docs *docstore.Store, codec crypt.Codec) *Store {
	return &Store{docs: docs, codec: codec}
}

// Detail is the decoded data available to a detail renderer for the initial slice.
type Detail struct {
	ID, Title, Overview   string
	Source, Status        string
	CreatedAt, UpdatedAt  time.Time
	StartedAt, FinishedAt *time.Time
	FolderID              *string
	Discarded             bool
	Segments              []Segment
}

// Segment contains the transcript fields this draft has mapped.
type Segment struct {
	ID, Text   string
	Start, End float64
	IsUser     bool
}

type storedDetail struct {
	ID                   string         `firestore:"id"`
	CreatedAt            time.Time      `firestore:"created_at"`
	StartedAt            *time.Time     `firestore:"started_at"`
	FinishedAt           *time.Time     `firestore:"finished_at"`
	FolderID             *string        `firestore:"folder_id"`
	Source               *string        `firestore:"source"`
	Status               *string        `firestore:"status"`
	Deleted              bool           `firestore:"deleted"`
	Recording            bool           `firestore:"recording"`
	Locked               bool           `firestore:"is_locked"`
	Discarded            bool           `firestore:"discarded"`
	Protection           string         `firestore:"data_protection_level"`
	Structured           *storedNote    `firestore:"structured"`
	UserTitle            string         `firestore:"user_title"`
	Transcript           any            `firestore:"transcript_segments"`
	Compressed           bool           `firestore:"transcript_segments_compressed"`
	BridgePending        map[string]any `firestore:"sync_bridge_pending"`
	RelevanceDecision    map[string]any `firestore:"relevance_decision"`
	TranscriptionDue     *time.Time     `firestore:"home_transcription_deadline_at"`
	EpisodeTranscriptDue *time.Time     `firestore:"episode_transcription_deadline_at"`
}

type storedNote struct {
	Title    string `firestore:"title"`
	Overview string `firestore:"overview"`
}

// ReadDetail reads the deletion marker, tombstone and conversation in one snapshot.
func (s *Store) ReadDetail(ctx context.Context, call apix.Call, id string, includeDiscarded bool) (Detail, error) {
	owner := call.Tenant()
	rowRef, err := docstore.Doc("users", owner, "conversations", id)
	if err != nil {
		return Detail{}, ErrMissing
	}
	markerRef, err := docstore.Doc("users", owner, "deleted_conversations", id)
	if err != nil {
		return Detail{}, ErrMissing
	}
	var row storedDetail
	var version time.Time
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		var marker struct{}
		deleted, readErr := tx.Get(markerRef, &marker)
		if readErr != nil {
			return readErr
		}
		if deleted {
			return ErrMissing
		}
		row = storedDetail{}
		version, readErr = tx.GetVersion(rowRef, &row)
		return readErr
	})
	if err != nil {
		return Detail{}, err
	}
	if version.IsZero() || row.ID != id {
		return Detail{}, ErrMissing
	}
	return s.decodeDetail(owner, row, version, includeDiscarded)
}

func (s *Store) decodeDetail(owner string, row storedDetail, version time.Time, includeDiscarded bool) (Detail, error) {
	status := valueOr(row.Status, "completed")
	access := rules.Access{
		Status: status, Deleted: row.Deleted, Recording: row.Recording, Locked: row.Locked, Discarded: row.Discarded,
	}
	switch rules.Detail(access, includeDiscarded) {
	case rules.Missing:
		return Detail{}, ErrMissing
	case rules.Locked:
		return Detail{}, ErrLocked
	case rules.Unsupported:
		return Detail{}, ErrUnsupported
	case rules.Visible:
	}
	if row.CreatedAt.IsZero() || row.Structured == nil || row.BridgePending != nil ||
		row.RelevanceDecision != nil || row.TranscriptionDue != nil || row.EpisodeTranscriptDue != nil {
		return Detail{}, ErrUnsupported
	}
	if row.Protection != "" && row.Protection != "standard" {
		return Detail{}, crypt.ErrUnreadable
	}
	segments, err := s.decodeTranscript(owner, row)
	if err != nil {
		return Detail{}, err
	}
	return Detail{
		ID: row.ID, Title: noteTitle(row), Overview: row.Structured.Overview,
		Source: valueOr(row.Source, "omi"), Status: status, CreatedAt: row.CreatedAt, UpdatedAt: version,
		StartedAt: row.StartedAt, FinishedAt: row.FinishedAt, FolderID: row.FolderID,
		Discarded: row.Discarded, Segments: segments,
	}, nil
}

func valueOr(value *string, fallback string) string {
	if value == nil {
		return fallback
	}
	return *value
}

type segmentFields struct {
	ID     string   `json:"id"`
	Text   *string  `json:"text"`
	Start  *float64 `json:"start"`
	End    *float64 `json:"end"`
	IsUser *bool    `json:"is_user"`
}
