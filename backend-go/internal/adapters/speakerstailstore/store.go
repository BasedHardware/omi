// Package speakerstailstore implements the dark speaker ports.
package speakerstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type row = map[string]any

// Store binds tenant transactions to explicitly supplied external services.
type Store struct {
	PickerRows        func(docstore.TenantReadTx, string, api.PickerQuery, string) PickerRows
	HistoryRule       func(context.Context, apix.Call) string
	RenameDisabled    bool
	RepeatsDisabled   bool
	Reveal            func(crypt.Codec, string, any, bool) (any, error)
	StageConversation func(*docstore.Tx, finalization.Ref, docstore.Ref, map[string]any, time.Time) error
	Codec             crypt.Codec
	Docs              *docstore.Store
	Redis             *redisx.Client
	Clock             clock.Clock
	CheckGate         func(row, string, time.Time) error
	Scrub             func(*docstore.Tx, string, string, row) error
	History           func(context.Context, apix.Call, string) ([]api.Match, error)
	Evidence          Evidence
	Audio             Audio
	Effects           Effects
	CacheFailure      func()
	ObserveDamage     func()
}

var _ api.Speakers = (*Store)(nil)

// Evidence owns entitlement-aware ranking and binding of issued owner excerpts.
type Evidence interface {
	Select(context.Context, apix.Call, bool, []api.Conversation, State) ([]api.Prompt, error)
	OwnerAnswer(context.Context, apix.Call, api.Answer) (api.AnswerResult, error)
}

// State captures prompt eligibility at the candidate read snapshot.
type State struct {
	Answered   map[string]any
	Ignored    map[string]any
	SaveOthers bool
}

// ClipSource binds an audio window to a specific conversation revision.
type ClipSource struct {
	Window    api.Window
	Files     []any
	Segments  []api.Segment
	StartedAt time.Time
	Version   time.Time
}

// Audio owns storage signing, coverage, binding and speech verification. Played
// must atomically revalidate the source revision before recording playback.
type Audio interface {
	VerifiedPCM(context.Context, apix.Call, ClipSource) ([]byte, error)
	Played(context.Context, apix.Call, ClipSource, [32]byte) error
	DeleteProfile(context.Context, apix.Call, string) error
}

// Effects runs in the assignment transaction before the transcript write.
// It must stage evidence retractions and durable learning, never do remote I/O.
type Effects interface {
	Assignment(*docstore.Tx, string, Decision) (Retraction, error)
	RetractRecurring(*docstore.Tx, string, map[string]any) error
}

// Retraction lists obsolete blobs and the durable learning outcome.
type Retraction struct {
	Removed []string
	Queued  bool
}

// Decision identifies a committed speaker change for learning and retraction.
type Decision struct {
	ConversationID string
	SegmentIDs     []string
	PersonID       *string
	IsUser, Train  bool
	Generation     int64
}

func object(v any) row {
	m, ok := v.(row)
	if !ok || m == nil {
		return row{}
	}
	return m
}

func array(v any) []any {
	a, ok := v.([]any)
	if !ok {
		return nil
	}
	return a
}

func str(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func integer(v any) int64 {
	n, ok := v.(int64)
	if !ok {
		return 0
	}
	return n
}

func stamp(v any) time.Time {
	if t, ok := v.(time.Time); ok {
		return t
	}
	t, err := time.Parse(time.RFC3339Nano, str(v))
	if err != nil {
		return time.Time{}
	}
	return t
}

func get(tx *docstore.Tx, uid string, path ...string) (docstore.Ref, row, error) {
	ref, err := docstore.Doc("users", uid, path...)
	if err != nil {
		return ref, nil, err
	}
	var m row
	ok, err := tx.Get(ref, &m)
	if err != nil {
		return ref, nil, err
	}
	if !ok {
		return ref, row{}, nil
	}
	return ref, m, nil
}

// conversation refuses what the owner cannot see. A raw recording can still hold deleted words.
// Python admits one while it is live and trims the answer (speaker_assignment_access.py); port
// that before these routes serve a phone.
func conversation(tx *docstore.Tx, uid, id string) (docstore.Ref, row, error) {
	ref, m, err := get(tx, uid, "conversations", id)
	if err != nil {
		return ref, nil, err
	}
	if len(m) == 0 || m["deleted"] == true || m["recording"] == true || playback.Quarantined(m) {
		return ref, nil, api.ErrMissing
	}
	for _, key := range markerIDs(id, m) {
		marker, err := docstore.Doc("users", uid, "deleted_conversations", key)
		if err != nil {
			return ref, nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		gone, err := tx.Get(marker, &struct{}{})
		if err != nil {
			return ref, nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		if gone {
			return ref, nil, api.ErrMissing
		}
	}
	if m["is_locked"] == true {
		return ref, nil, api.ErrLocked
	}
	if playback.Withdrawn(m) { // the clip route answers 402 for a locked row first
		return ref, nil, api.ErrMissing
	}
	m["id"] = id
	return ref, m, nil
}

func fence(err error) error {
	if errors.Is(err, docstore.ErrDeletionsUnread) {
		return &apix.Error{Status: 503, Reason: "speaker_refused", Detail: "Transcript unavailable", Header: map[string]string{"Retry-After": "2"}}
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return api.ErrBusy
	}
	return err
}

// CacheKey scopes derived prompt hints to one hashed owner.
func CacheKey(uid string) string {
	return fmt.Sprintf("speakerstail:prompts:%x", sha256.Sum256([]byte(uid)))
}

func (s *Store) invalidate(ctx context.Context, c apix.Call, err error) error {
	if err == nil && c.Err() == nil && s.Redis != nil {
		if _, e := s.Redis.Del(ctx, CacheKey(c.Tenant())); e != nil {
			s.cacheFailure()
		}
	}
	return fence(err)
}

// Matches bounds historical voice evidence by time and result count.
func (s *Store) Matches(ctx context.Context, c apix.Call, id string) ([]api.Match, error) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	matches, err := s.History(ctx, c, id)
	if errors.Is(err, context.DeadlineExceeded) {
		err = nil
	}
	return matches[:min(len(matches), 5)], fence(err)
}

// Clip checks owner access before fetching verified audio.
func (s *Store) Clip(ctx context.Context, c apix.Call, w api.Window) ([]byte, error) {
	uid := c.Tenant()
	src := ClipSource{Window: w}
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		ref, _, e := conversation(tx, uid, w.ConversationID)
		if e != nil {
			return e
		}
		var m row
		version, e := tx.GetVersion(ref, &m)
		if e != nil {
			return e
		}
		if (w.PromptID == nil) != (w.EvidenceID == nil) {
			return api.ErrStale
		}
		if err := audiospans.Expand(m, s.ObserveDamage); err != nil {
			return api.ErrNoAudio
		}
		src.Files = array(m["audio_files"])
		src.Version = version
		src.StartedAt = started(m)
		src.Segments = segments(m)
		return nil
	})
	if err != nil {
		return nil, fence(err)
	}
	pcm, err := s.Audio.VerifiedPCM(ctx, c, src)
	if err != nil {
		return nil, err
	}
	if len(pcm) == 0 {
		return nil, api.ErrNoAudio
	}
	if len(pcm) > 12*32000 || len(pcm)%2 != 0 {
		return nil, api.ErrMismatch
	}
	if w.PromptID != nil {
		if err = s.Audio.Played(ctx, c, src, sha256.Sum256(pcm)); err != nil {
			return nil, err
		}
	}
	return pcm, nil
}

func (s *Store) cacheFailure() {
	if s.CacheFailure != nil {
		s.CacheFailure()
	}
}
