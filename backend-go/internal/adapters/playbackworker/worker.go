package playbackworker

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

var (
	// ErrDestructive is the live legal-hold deletion gate.
	ErrDestructive = errors.New("playback: destructive operation")
	// ErrChanged refuses an overwrite under a stamped identity.
	ErrChanged = errors.New("playback: source changed")
	errStale   = errors.New("playback: snapshot changed")
	errEmpty   = errors.New("playback: empty audio")
	errLocked  = errors.New("playback: locked")
	errCutover = errors.New("playback: account cutover")
	errRetry   = errors.New("playback: retry")
)

// Dispatcher is implemented by cloudtasks.Dispatcher bound to the merge audience.
type Dispatcher interface {
	Dispatch(context.Context, apix.Call, string, []byte, time.Time) (bool, error)
}

type job struct {
	api.Task    `json:"-"`
	Version     int       `json:"schema_version"`
	Times       []float64 `json:"timestamps"`
	Source      string    `json:"source_fingerprint"`
	Fingerprint string    `json:"fingerprint"`
	Scope       string    `json:"piece_readiness_scope"`
	Readiness   int       `json:"piece_readiness_deferrals"`
	Destructive int       `json:"destructive_deferrals"`
	Demand      bool      `json:"on_demand"`
	Requested   float64   `json:"requested_at"`
	Recovery    string    `json:"recovery_epoch"`
	Epoch       string    `json:"playback_epoch"`
}

func parse(t api.Task) (job, error) {
	data, err := json.Marshal(t.Payload)
	var j job
	if err != nil || json.Unmarshal(data, &j) != nil || !pb.ID(t.UID) || !pb.ID(t.Conversation) || j.Readiness < 0 || j.Destructive < 0 || j.Readiness > 6 || j.Destructive > 6 {
		return job{}, pb.ErrInvalid
	}
	if j.Version != 2 && (j.Version > 1 || j.Version < 0 || !pb.ID(t.FileID) || len(j.Times) == 0 || len(j.Times) > 10000) {
		return job{}, pb.ErrInvalid
	}
	j.Task = t
	if j.Version == 2 {
		j.FileID = "conversation"
	}
	return j, nil
}

type snapshot struct {
	ordinary   [][2]time.Time
	owner      doc
	recordings map[string]doc
	versions   map[string]time.Time
}
type build struct {
	job
	snapshot
	plan                                pb.Plan
	destination                         string
	fingerprint, artifact, scope, token string
	strict                              bool
}

func (b *build) key() string {
	name := b.FileID
	if b.Version == 2 {
		name += "-" + b.artifact
	}
	return "playback/" + b.UID + "/" + b.Conversation + "/" + name + ".mp3"
}

type authority interface {
	acquire(context.Context, job) (string, error)
	release(context.Context, job, string) error
	load(context.Context, apix.Call, job) (snapshot, error)
	check(context.Context, apix.Call, *build, doc) error
}
type artifacts interface {
	cached(context.Context, *build) ([]pb.Span, bool, error)
	publish(context.Context, apix.Call, *build, []byte, []pb.Span, func(apix.Call) error) error
	mark(context.Context, apix.Call, *build, string, func(apix.Call) error) error
}

// Sources must pin each read and re-list stamped sources at publication.
type Sources interface {
	PCM(context.Context, string, pb.Part) ([]byte, error)
	Validate(context.Context, string, []pb.Part) error
}

// Worker holds only shared clients. Each Merge owns a fresh build.
type Worker struct {
	auth     authority
	bucket   func(context.Context, string) (string, error)
	blobs    artifacts
	sources  Sources
	encoder  Encoder
	queue    Dispatcher
	clock    clock.Clock
	onDemand bool
	attempts int
}

func result(code int, state, reason string) (int, api.Outcome) {
	return code, api.Outcome{State: state, Reason: reason}
}

// Merge implements the opt-in synchttp.AudioMerge contract.
func (w *Worker) Merge(ctx context.Context, c apix.Call, t api.Task) (int, api.Outcome) {
	j, err := parse(t)
	if err != nil {
		return result(200, "dropped", "invalid_payload")
	}
	b := &build{job: j}
	b.token, err = w.auth.acquire(ctx, j)
	if errors.Is(err, errLocked) {
		if j.Version == 2 && j.Fingerprint != "" && j.Scope == "" && w.stale(ctx, c, b) {
			return result(200, "superseded", "")
		}
		return result(409, "locked", "")
	}
	if err != nil {
		return disposition(err)
	}
	code, out := w.run(ctx, c, b)
	if err := w.auth.release(ctx, j, b.token); err != nil && code == 200 {
		return result(503, "retry", "")
	}
	return code, out
}

func (w *Worker) stale(ctx context.Context, c apix.Call, b *build) bool {
	short, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	s, err := w.auth.load(short, c, b.job)
	if err != nil || !pb.Active(s.owner) {
		return false
	}
	b.snapshot = s
	return errors.Is(b.prepare(w.onDemand), errStale)
}

func disposition(err error) (int, api.Outcome) {
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return result(409, "account_pending_deletion", "")
	case errors.Is(err, pb.ErrDeleted):
		return result(200, "dropped", "deleted_conversation")
	case errors.Is(err, errCutover):
		return result(200, "skipped", "account_cutover")
	case errors.Is(err, errStale):
		return result(200, "superseded", "")
	case errors.Is(err, pb.ErrMissing):
		return result(200, "dropped", "no_audio_files")
	default:
		return result(503, "retry", "")
	}
}

func (b *build) prepare(onDemand bool) error {
	files, err := pb.Rows(b.owner["audio_files"])
	if err != nil {
		return err
	}
	if pb.Mixed(b.owner) && b.owner["recording_pieces"] == nil {
		return pb.ErrMissing
	}
	if b.Version != 2 {
		return b.prepareFile(files)
	}
	if len(files) == 0 {
		return pb.ErrMissing
	}
	b.strict = b.Demand || onDemand || slices.ContainsFunc(files, func(f doc) bool { return pb.Text(f["source_fingerprint"]) != "" })
	if b.owner["recording_pieces"] != nil {
		err = b.preparePieces()
	} else {
		for _, file := range files {
			if _, damaged := file["chunk_spans"].(string); damaged {
				return pb.ErrInvalid
			}
		}
		err = b.prepareLegacy(files, onDemand)
	}
	if err != nil {
		return err
	}
	if b.Scope != "" && b.Scope != b.scope || b.Scope == "" && b.Fingerprint != "" && b.Fingerprint != b.fingerprint {
		return errStale
	}
	return nil
}

func (b *build) prepareFile(files []doc) error {
	// A per-file task must never bypass a v3 window or resurrect a revoked alias.
	if b.owner["recording_pieces"] != nil || hasCuts(b.owner) {
		return errStale
	}
	times := make([]any, len(b.Times))
	for i, t := range b.Times {
		times[i] = t
	}
	f := doc{"id": b.FileID, "chunk_timestamps": times, "source_fingerprint": b.Source}
	if len(files) == 0 {
		return errStale
	}
	i := slices.IndexFunc(files, func(file doc) bool { return file["id"] == b.FileID })
	if i < 0 || pb.Text(files[i]["recording_id"]) != "" {
		return errStale
	}
	if _, damaged := files[i]["chunk_spans"].(string); damaged {
		return pb.ErrInvalid
	}
	stamps, err := pb.Timestamps(files[i])
	if err != nil {
		return err
	}
	slices.Sort(b.Times)
	if !slices.Equal(stamps, b.Times) || pb.Text(files[i]["source_fingerprint"]) != b.Source {
		return errStale
	}
	b.plan = pb.Plan{Parts: []pb.Part{{File: f, Recording: b.Conversation}}}
	b.strict = true
	return nil
}

func hasCuts(owner doc) bool {
	cuts, err := pb.Rows(owner["deleted_spans"])
	return err != nil || len(cuts) > 0
}

func (w *Worker) run(ctx context.Context, c apix.Call, b *build) (int, api.Outcome) {
	var err error
	b.snapshot, err = w.auth.load(ctx, c, b.job)
	if err != nil {
		return disposition(err)
	}
	if !pb.Active(b.owner) {
		return disposition(pb.ErrDeleted)
	}
	if w.onDemand && !b.Demand {
		if err = w.auth.check(ctx, c, b, doc{"playback_eager_epoch": b.token}); err != nil {
			return disposition(err)
		}
		return result(200, "deferred_until_playback", "")
	}
	if err = b.prepare(w.onDemand); err != nil {
		return disposition(err)
	}
	b.destination, err = w.bucket(ctx, b.UID)
	if err != nil || b.destination == "" {
		return disposition(err)
	}
	spans, found, err := w.blobs.cached(ctx, b)
	if err != nil {
		return disposition(err)
	}
	if found && b.stamped() {
		return result(200, "exists", "")
	}
	if !found {
		spans, err = w.render(ctx, c, b)
		if err != nil {
			return w.failure(ctx, c, b, err)
		}
	}
	if b.Version == 2 {
		if len(spans) == 0 {
			return result(503, "retry", "")
		}
		if err = w.auth.check(ctx, c, b, stamp(b.artifact, spans, w.clock.Now())); err != nil {
			return w.guardFailure(ctx, c, b, err)
		}
	}
	return result(200, "done", "")
}

func (b *build) stamped() bool {
	if b.Version != 2 {
		return true
	}
	d, ok := b.owner["conversation_audio"].(doc)
	if !ok {
		return false
	}
	return d["audio_files_fingerprint"] == b.artifact && b.owner["conversation_audio_artifact_fingerprint"] == b.artifact
}
func stamp(key string, spans []pb.Span, now time.Time) doc {
	var captured float64
	for _, s := range spans {
		captured += s.Length
	}
	last := spans[len(spans)-1]
	return doc{"conversation_audio_artifact_fingerprint": key, "conversation_audio": doc{"audio_files_fingerprint": key,
		"content_type": "audio/mpeg", "built_at": now.UTC(), "spans": spans, "duration": pb.Round(last.Wall + last.Length), "captured_duration": pb.Round(captured)}}
}
func (w *Worker) render(ctx context.Context, c apix.Call, b *build) ([]pb.Span, error) {
	if b.plan.Pending {
		return nil, pb.ErrPending
	}
	var timeline pb.Timeline
	for _, p := range b.plan.Parts {
		pcm, err := w.sources.PCM(ctx, b.UID, p)
		if errors.Is(err, pb.ErrMissing) {
			if b.scope != "" {
				return nil, pb.ErrPending
			}
			if !b.strict {
				continue
			}
		}
		if err != nil {
			return nil, err
		}
		if err := timeline.Append(p, pcm); err != nil {
			return nil, err
		}
	}
	if len(timeline.PCM) == 0 {
		if b.Version != 2 {
			return nil, errEmpty
		}
		return nil, pb.ErrMissing
	}
	data, err := w.encoder.Encode(ctx, timeline.PCM)
	if err != nil {
		return nil, err
	}
	if len(data) == 0 {
		return nil, pb.ErrInvalid
	}
	if err = w.sources.Validate(ctx, b.UID, b.plan.Parts); err != nil {
		return nil, err
	}
	err = w.blobs.publish(ctx, c, b, data, timeline.Spans, func(call apix.Call) error { return w.auth.check(ctx, call, b, nil) })
	return timeline.Spans, err
}

func (w *Worker) guardFailure(ctx context.Context, c apix.Call, b *build, err error) (int, api.Outcome) {
	if errors.Is(err, ErrDestructive) && b.Destructive < 6 && w.deferTask(ctx, c, b, false) {
		return result(200, "deferred", "destructive_operation")
	}
	return disposition(err)
}

func (w *Worker) failure(ctx context.Context, c apix.Call, b *build, err error) (int, api.Outcome) {
	state, reason, marker := "failed_final", "", "merge_failed"
	switch {
	case errors.Is(err, pb.ErrPending):
		if b.Readiness < 6 {
			if w.deferTask(ctx, c, b, true) {
				return result(200, "deferred", "v3_piece_not_ready")
			}
			if b.Retry < w.attempts-1 {
				return result(503, "retry", "")
			}
		} else {
			state, reason, marker = "unavailable", "piece_readiness_expired", "piece_readiness_expired"
		}
	case errors.Is(err, errEmpty):
		state, reason, marker = "dropped", "empty_audio", "empty_audio"
	case errors.Is(err, ErrChanged):
		state, reason, marker = "unavailable", "source_manifest_changed", "source_changed"
	case errors.Is(err, pb.ErrMissing):
		state, reason, marker = "dropped", "chunks_missing", "chunks_missing"
	case errors.Is(err, ErrDestructive):
		if b.Destructive < 6 && w.deferTask(ctx, c, b, false) {
			return result(200, "deferred", "destructive_operation")
		}
		if b.Retry < w.attempts-1 {
			return result(500, "retry", "")
		}
	case errors.Is(err, docstore.ErrOwnerDeleting), errors.Is(err, errRetry), errors.Is(err, pb.ErrDeleted), errors.Is(err, errStale), errors.Is(err, errCutover):
		return w.guardFailure(ctx, c, b, err)
	case b.Retry < w.attempts-1:
		return result(500, "retry", "")
	}
	return w.markFailure(ctx, c, b, err, state, reason, marker)
}
func (w *Worker) markFailure(ctx context.Context, c apix.Call, b *build, cause error, state, reason, marker string) (int, api.Outcome) {
	if err := w.blobs.mark(ctx, c, b, marker, func(call apix.Call) error { return w.auth.check(ctx, call, b, nil) }); err != nil {
		if errors.Is(err, ErrDestructive) && !errors.Is(cause, ErrChanged) && !errors.Is(cause, pb.ErrPending) && b.Retry >= w.attempts-1 {
			if b.Destructive < 6 && w.deferTask(ctx, c, b, false) {
				return result(200, "deferred", "destructive_operation")
			}
			return result(200, state, reason)
		}
		return w.guardFailure(ctx, c, b, err)
	}
	return result(200, state, reason)
}

func (w *Worker) deferTask(ctx context.Context, c apix.Call, b *build, piece bool) bool {
	j := b.job
	n := j.Destructive
	if piece {
		n = j.Readiness
		j.Readiness++
		if j.Fingerprint == "" {
			j.Fingerprint = b.fingerprint
		}
		j.Scope = b.scope
	} else {
		j.Destructive++
	}
	data, err := json.Marshal(j.Payload)
	var body map[string]any
	if err != nil || json.Unmarshal(data, &body) != nil {
		return false
	}
	if j.Readiness > 0 {
		body["piece_readiness_deferrals"] = j.Readiness
		body["piece_readiness_scope"] = j.Scope
		body["fingerprint"] = j.Fingerprint
	}
	if j.Destructive > 0 {
		body["destructive_deferrals"] = j.Destructive
	}
	data, err = json.Marshal(body)
	if err != nil {
		return false
	}
	_, err = w.queue.Dispatch(ctx, c, j.name(), data, w.clock.Now().Truncate(time.Second).Add(time.Duration(min(60<<n, 900))*time.Second))
	return err == nil
}

func (j job) name() string {
	s := "am-" + j.Conversation + "-" + j.FileID
	if j.Version == 2 {
		s = "amc-" + j.Conversation + "-" + j.Fingerprint
	}
	switch {
	case j.Recovery != "":
		s += "-r" + j.Recovery
	case j.Demand:
		s += "-d" + strconv.FormatInt(int64(j.Requested/3600), 10)
	case j.Epoch != "":
		s += "-r" + j.Epoch
	}
	if j.Destructive > 0 {
		s += fmt.Sprintf("-dd%d", j.Destructive)
	}
	if j.Readiness > 0 {
		s += fmt.Sprintf("-pr%d", j.Readiness)
	}
	return s
}

func (b *build) prepareLegacy(files []doc, onDemand bool) error {
	var err error
	if hasCuts(b.owner) || slices.ContainsFunc(files, func(f doc) bool { return pb.Text(f["recording_id"]) != "" }) {
		return errStale
	}
	origin := b.owner["started_at"]
	if origin == nil {
		origin = b.owner["created_at"]
	}
	b.plan, err = pb.Legacy(b.Conversation, files, origin)
	if err == nil {
		b.artifact, err = fingerprint(files, origin)
	}
	b.fingerprint = b.artifact
	if err == nil && !b.Demand && !onDemand {
		b.fingerprint, err = eagerFingerprint(files)
	}
	return err
}

func (b *build) preparePieces() error {
	var err error
	b.plan, err = pb.Snapshot(b.Conversation, b.owner, b.recordings, b.ordinary)
	if err == nil {
		b.artifact, err = digest(b.plan.Material)
	}
	if err == nil {
		b.scope, err = digest(b.plan.Scope)
	}
	b.fingerprint = b.artifact
	return err
}
