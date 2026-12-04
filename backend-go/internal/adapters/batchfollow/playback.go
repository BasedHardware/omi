package batchfollow

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/objectlake"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// AudioRange is a surviving span in seconds from the start of the staged WAV.
// Timestamp is its absolute playback clock and legacy chunk key.
type AudioRange struct {
	Start, End, Timestamp float64
}

// AudioPlan binds rendition to a generation-pinned staged input and a private
// conversation. Stage must write only these ranges with stable chunk names.
type AudioPlan struct {
	Source                    batch.ObjectRef
	Owner, Target, Protection string
	Ranges                    []AudioRange
	Part                      batch.FollowupPart
}

// Audio is the playback object backend. Manifest lists the full target's
// playback, including preexisting chunks. Current tests the live generation,
// so a surviving object version in an erased prefix does not authorize use.
type Audio interface {
	Stage(ctx context.Context, g queue.Guarded, plan AudioPlan) ([]batch.ObjectRef, error)
	Copy(ctx context.Context, g queue.Guarded, source batch.ObjectRef, target string) (batch.ObjectRef, error)
	Current(ctx context.Context, g queue.Guarded, ref batch.ObjectRef) error
	Manifest(ctx context.Context, g queue.Guarded, target string) ([]map[string]any, error)
}

type copyReceipt struct {
	Target string       `firestore:"target"`
	Chunks []copyObject `firestore:"chunks"`
}

type copyObject struct {
	URI        string `firestore:"uri"`
	Generation int64  `firestore:"generation"`
}

type playbackSnapshot struct {
	canonical string
	row       document
	previous  copyReceipt
	replayed  bool
}

func readCopy(row document, id string) (copyReceipt, error) {
	if id == "" {
		return copyReceipt{}, nil
	}
	raw := field[document](field[document](field[document](row, "batch_go"), "playback"), id)
	result := copyReceipt{Target: field[string](raw, "target")}
	if result.Target == "" {
		return copyReceipt{}, nil
	}
	for _, value := range field[[]any](raw, "chunks") {
		item, ok := value.(document)
		object := copyObject{field[string](item, "uri"), field[int64](item, "generation")}
		if !ok || object.URI == "" || object.Generation < 1 {
			return copyReceipt{}, batch.ErrProjectionInvariant
		}
		result.Chunks = append(result.Chunks, object)
	}
	return result, nil
}

func (s Store) playbackSnapshot(ctx context.Context, g queue.Guarded, part batch.FollowupPart, target, previous, op string) (playbackSnapshot, error) {
	uid := g.Tenant()
	var state playbackSnapshot
	err := s.fenced(ctx, g, part, func(tx *docstore.Tx, _ docstore.Ref, row document) error {
		var err error
		state = playbackSnapshot{}
		state.canonical, state.row, err = resolve(tx, uid, target, true)
		if err != nil {
			return err
		}
		if op != "" {
			receipt, readErr := readCopy(row, op)
			if readErr != nil || receipt.Target != "" {
				state.replayed = receipt.Target != ""
				return readErr
			}
		}
		state.previous, err = readCopy(row, previous)
		if err == nil && previous != "" && state.previous.Target == "" {
			err = batch.ErrProjectionInvariant
		}
		return err
	})
	return state, err
}

// CopyPlayback prepares only this input's surviving ranges, retaining the
// resulting immutable chunk references for the next durable step.
func (s Store) CopyPlayback(ctx context.Context, g queue.Guarded, part batch.FollowupPart, target, previous string) (string, error) {
	if s.Audio == nil {
		return "", ErrConfiguration
	}
	op := g.Operation("playback")
	state, err := s.playbackSnapshot(ctx, g, part, target, previous, op)
	if err != nil || state.replayed {
		return op, err
	}
	copied, err := s.materialize(ctx, g, part, state)
	if err != nil {
		return "", err
	}
	return op, s.commitCopy(ctx, g, part, op, copied)
}

func (s Store) materialize(ctx context.Context, g queue.Guarded, part batch.FollowupPart, state playbackSnapshot) (copyReceipt, error) {
	result := copyReceipt{Target: state.canonical}
	if state.previous.Target != "" {
		for _, source := range state.previous.Chunks {
			ref := batch.ObjectRef(source)
			if state.previous.Target != state.canonical {
				copied, err := s.Audio.Copy(ctx, g, ref, state.canonical)
				if err != nil {
					return copyReceipt{}, objectGone(err)
				}
				ref = copied
			}
			result.Chunks = append(result.Chunks, copyObject(ref))
		}
		return result, nil
	}
	ranges, err := s.survivingRanges(ctx, g, part, state)
	if err != nil || len(ranges) == 0 {
		return result, err
	}
	refs, err := s.Audio.Stage(ctx, g, AudioPlan{part.Audio, g.Tenant(), state.canonical, part.Protection, ranges, part})
	if errors.Is(err, objectlake.ErrAbsent) {
		// Python treats an already-missing staged waveform as no survivors.
		return result, nil
	}
	for _, ref := range refs {
		result.Chunks = append(result.Chunks, copyObject(ref))
	}
	return result, err
}

func objectGone(err error) error {
	if errors.Is(err, objectlake.ErrAbsent) {
		return batch.ErrFollowupGone
	}
	return err
}

func (s Store) commitCopy(ctx context.Context, g queue.Guarded, part batch.FollowupPart, op string, receipt copyReceipt) error {
	uid := g.Tenant()
	return s.fenced(ctx, g, part, func(tx *docstore.Tx, ledger docstore.Ref, row document) error {
		previous, err := readCopy(row, op)
		if err != nil || previous.Target != "" {
			return err
		}
		if _, _, err := resolve(tx, uid, receipt.Target, true); err != nil {
			return err
		}
		return tx.Update(ledger, document{"batch_go.playback." + op: receipt})
	})
}

// PublishPlayback re-resolves after copying, returning a new destination if
// redirected. It only writes the manifest after checking all source and target
// authority again, in the same transaction as that write.
func (s Store) PublishPlayback(ctx context.Context, g queue.Guarded, part batch.FollowupPart, target, copyID string) (string, error) {
	state, err := s.playbackSnapshot(ctx, g, part, target, copyID, "")
	if err != nil || state.canonical != target {
		return state.canonical, err
	}
	if state.previous.Target != target {
		return "", ErrPlaybackChanged
	}
	if len(state.previous.Chunks) == 0 {
		return target, nil
	}
	if !part.PublishAudioFiles || state.row["v3_derived"] == true {
		return target, s.checkPlaybackObjects(ctx, g, part.Audio, state.previous.Chunks)
	}
	if objectErr := objectGone(s.Audio.Current(ctx, g, part.Audio)); objectErr != nil {
		return "", objectErr
	}
	files, err := s.Audio.Manifest(ctx, g, target)
	if err != nil {
		return "", err
	}
	if len(files) == 0 {
		return "", ErrPlaybackChanged
	}
	if err := s.checkPlaybackObjects(ctx, g, part.Audio, state.previous.Chunks); err != nil {
		return "", err
	}
	return s.updateManifest(ctx, g, part, target, state.row["audio_files"], files)
}

func (s Store) checkPlaybackObjects(ctx context.Context, g queue.Guarded, source batch.ObjectRef, chunks []copyObject) error {
	if err := objectGone(s.Audio.Current(ctx, g, source)); err != nil {
		return err
	}
	for _, chunk := range chunks {
		if err := objectGone(s.Audio.Current(ctx, g, batch.ObjectRef(chunk))); err != nil {
			return err
		}
	}
	return nil
}

// WakePlaybackV3 is the durable successor of a playback manifest commit.
// A later redirect goes back through copy/publish before the builder is woken.
func (s Store) WakePlaybackV3(ctx context.Context, g queue.Guarded, part batch.FollowupPart, target, copyID string) (string, error) {
	state, err := s.playbackSnapshot(ctx, g, part, target, copyID, "")
	if err != nil || state.canonical != target {
		return state.canonical, err
	}
	if !part.PublishAudioFiles || state.row["recording"] != true || state.row["v3_derived"] == true || len(state.previous.Chunks) == 0 {
		return target, nil
	}
	name, err := s.markV3(ctx, g, part, target, g.Operation("playback-v3"), true)
	if err != nil || name == "" {
		return target, err
	}
	if s.Tasks == nil {
		return "", ErrConfiguration
	}
	return target, s.Tasks.WakeV3(ctx, g, g.Tenant(), name)
}

func (s Store) updateManifest(ctx context.Context, g queue.Guarded, part batch.FollowupPart, target string, expected any, files []document) (string, error) {
	uid := g.Tenant()
	var canonical string
	err := s.fenced(ctx, g, part, func(tx *docstore.Tx, _ docstore.Ref, _ document) error {
		var row document
		var err error
		canonical, row, err = resolve(tx, uid, target, true)
		if err != nil || canonical != target {
			return err
		}
		same, err := equalManifest(row["audio_files"], expected)
		if err != nil {
			return err
		}
		if !same {
			return ErrPlaybackChanged
		}
		same, err = equalManifest(expected, files)
		if err != nil || same {
			return err
		}
		ref, err := docstore.Doc("users", uid, "conversations", target)
		if err != nil {
			return err
		}
		return tx.Update(ref, document{"audio_files": files})
	})
	return canonical, err
}

func equalManifest(left, right any) (bool, error) {
	l, err := json.Marshal(left)
	if err != nil {
		return false, ErrPlaybackChanged
	}
	r, err := json.Marshal(right)
	if err != nil {
		return false, ErrPlaybackChanged
	}
	return bytes.Equal(l, r), nil
}

type survivorSegment struct {
	Scope string  `json:"speaker_id_scope"`
	Start float64 `json:"start"`
	End   float64 `json:"end"`
}

func (s Store) survivingRanges(ctx context.Context, g queue.Guarded, part batch.FollowupPart, state playbackSnapshot) ([]AudioRange, error) {
	startedAt := field[time.Time](state.row, "started_at")
	if startedAt.IsZero() || state.row["transcript_segments"] == nil {
		return nil, nil
	}
	segments, err := s.transcript(ctx, g, state)
	if err != nil {
		return nil, err
	}
	return survivorRanges(part, epochSeconds(startedAt), segments)
}

func (s Store) transcript(ctx context.Context, g queue.Guarded, snapshot playbackSnapshot) ([]json.RawMessage, error) {
	stored := snapshot.row["transcript_segments"]
	if pointer, ok := stored.(map[string]any); ok && pointer["class"] == "transcript" {
		if s.Transcripts == nil {
			return nil, ErrConfiguration
		}
		return s.Transcripts.Read(ctx, g, g.Tenant(), snapshot.canonical, pointer)
	}
	raw, err := json.Marshal(stored)
	if err != nil {
		return nil, crypt.ErrUnreadable
	}
	return s.Codec.Decode(g.Tenant(), crypt.Transcript{Segments: raw, Compressed: snapshot.row["transcript_segments_compressed"] == true})
}

// survivorRanges implements projection.py:1431-1481 and merge_audio.py:131-151.
// Matching all incoming lines retains the part; a partial merge retains only
// sample-aligned intersections with the staged capture part.
func survivorRanges(part batch.FollowupPart, origin float64, segments []json.RawMessage) ([]AudioRange, error) {
	start, end := part.PartStart, part.PartEnd
	if end <= start {
		start, end = part.CaptureAt, part.CaptureAt+part.Duration
	}
	scope := part.SpeakerScope
	if scope == "" {
		scope = "sync:" + part.ID.SegmentID
	}
	var ranges []AudioRange
	var matched int
	for _, raw := range segments {
		var segment survivorSegment
		if err := json.Unmarshal(raw, &segment); err != nil {
			return nil, crypt.ErrUnreadable
		}
		stamp := origin + segment.Start
		if segment.Scope != scope || stamp < start || stamp >= end {
			continue
		}
		matched++
		from, to := max(start, stamp), min(end, origin+segment.End)
		if to > from && !math.IsInf(to, 0) {
			ranges = append(ranges, AudioRange{from - part.CaptureAt, to - part.CaptureAt, stamp})
		}
	}
	if matched > 0 && part.IncomingSegments < 1 {
		return nil, batch.ErrProjectionInvariant
	}
	if matched > 0 && matched == part.IncomingSegments {
		return []AudioRange{{start - part.CaptureAt, end - part.CaptureAt, start}}, nil
	}
	return ranges, nil
}
