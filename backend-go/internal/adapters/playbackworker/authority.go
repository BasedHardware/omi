package playbackworker

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"slices"
	"strings"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Config requires explicit regional routing, deletion gates and queue bindings.
// CheckWrite maps pushdowner deletion and destructive refusals to their typed
// playback errors. Cutover checks the generation and state in the same transaction as each stamp.
type Config struct {
	OrdinaryAudio func(docstore.TenantReadTx, string, doc) [][2]time.Time
	Docs          *docstore.Store
	Redis         *redisx.Client
	Stage         string
	CheckWrite    func(context.Context, string, string) error
	Cutover       func(*docstore.Tx, string) (bool, error)
	Bucket        func(context.Context, string) (string, error)
	Objects       *gcs.ObjectsService
	Sources       Sources
	Queue         Dispatcher
	Clock         clock.Clock
	OnDemand      bool
	MaxAttempts   int

	ObserveDamage func()
}

// New verifies the runtime encoder and constructs a worker for synchttp.AudioMergeUnit.
func New(ctx context.Context, cfg Config) (*Worker, error) {
	if cfg.Docs == nil || cfg.Redis == nil || cfg.Stage == "" || cfg.CheckWrite == nil || cfg.Cutover == nil || cfg.Bucket == nil || cfg.Objects == nil || cfg.Sources == nil || cfg.Queue == nil || cfg.Clock == nil || cfg.MaxAttempts < 1 {
		return nil, errors.New("playback: incomplete worker configuration")
	}
	encoder, err := NewEncoder(ctx)
	if err != nil {
		return nil, err
	}
	return &Worker{auth: store{cfg}, blobs: objects{cfg.Objects}, bucket: cfg.Bucket, sources: cfg.Sources, encoder: encoder, queue: cfg.Queue, clock: cfg.Clock, onDemand: cfg.OnDemand, attempts: cfg.MaxAttempts}, nil
}

type store struct{ Config }

func (s store) key(j job) string {
	key := "sync_job_lock:audio:" + j.Conversation + ":" + j.FileID
	if s.Stage != "prod" {
		key = s.Stage + ":" + key
	}
	return key
}
func (s store) acquire(ctx context.Context, j job) (string, error) {
	var raw [16]byte
	rand.Read(raw[:])
	token := hex.EncodeToString(raw[:])
	claimed, err := s.Redis.Claim(ctx, s.key(j), token, 30*time.Minute)
	if err != nil {
		return "", err
	}
	if !claimed {
		return "", errLocked
	}
	return token, nil
}
func (s store) release(ctx context.Context, j job, token string) error {
	const script = "if redis.call('GET',KEYS[1]) == ARGV[1] then return redis.call('DEL',KEYS[1]) else return 0 end"
	_, err := s.Redis.Do(ctx, "EVAL", script, "1", s.key(j), token)
	return err
}

type tenant struct {
	uid     string
	stopped func() error
}

func (t tenant) Tenant() string { return t.uid }
func (t tenant) Err() error     { return t.stopped() }

type readVersion func(docstore.Ref, any) (time.Time, error)

func hasMarker(get readVersion, uid, id string) (bool, error) {
	tomb, err := docstore.Doc("users", uid, "deleted_conversations", id)
	if err != nil {
		return false, err
	}
	var fields doc
	v, err := get(tomb, &fields)
	return !v.IsZero(), err
}

// Use the same absent piece as the URL reader on a known refusal. An
// unreadable source or marker must instead stop the build and retry.
func sourceAllowed(get readVersion, j job, id string, d doc) (bool, error) {
	if owner, ok := d["owner_uid"]; ok && owner != j.UID {
		return false, nil
	}
	if stored, ok := d["id"]; ok && stored != id {
		return false, nil
	}
	if pyvalue.Truthy(d["record_audio_removal_pending"]) || pyvalue.Truthy(d["v3_pending"]) ||
		d["record_lane_owner"] == "batch_live_v1" && (pyvalue.Truthy(d["uses_custom_stt"]) || !pyvalue.Truthy(d["private_cloud_sync_enabled"])) {
		return false, nil
	}
	claims, ok := d["claims"].([]any)
	if !ok {
		return false, nil
	}
	for _, item := range claims {
		claim, valid := item.(doc)
		cid := pb.Text(claim["conversation_id"])
		if !valid || cid == "" || len(cid) > 256 || strings.Contains(cid, "/") {
			return false, nil
		}
		if cid == j.Conversation {
			continue // The card is checked in the same snapshot.
		}
		if found, err := hasMarker(get, j.UID, cid); err != nil || found {
			return false, err
		}
	}
	return true, nil
}

func (s store) readRow(get readVersion, j job, id string) (doc, time.Time, error) {
	ref, err := docstore.Doc("users", j.UID, "conversations", id)
	if err != nil {
		return nil, time.Time{}, err
	}
	var d doc
	v, err := get(ref, &d)
	if err != nil {
		return nil, time.Time{}, err
	}
	found, err := hasMarker(get, j.UID, id)
	if err != nil {
		return nil, time.Time{}, err
	}
	if found || pb.Quarantined(d) {
		return nil, v, pb.ErrDeleted
	}
	if id != j.Conversation || pyvalue.Truthy(d["send_blocked_spans"]) && pyvalue.Truthy(d["claims"]) {
		if ok, err := sourceAllowed(get, j, id, d); err != nil || !ok {
			return nil, v, err
		}
	}
	audiospans.ForPlayback(d, s.ObserveDamage)
	return d, v, nil
}

func (s store) loadRows(ctx context.Context, tx *docstore.Tx, j job) (snapshot, error) {
	d, v, err := s.readRow(tx.GetVersion, j, j.Conversation)
	if err != nil {
		return snapshot{}, err
	}
	if !pb.Active(d) {
		return snapshot{}, pb.ErrDeleted
	}
	out := snapshot{owner: d, versions: map[string]time.Time{j.Conversation: v}, recordings: map[string]doc{}}
	if d["recording_pieces"] == nil || j.Version != 2 {
		return out, nil
	}
	out.ordinary = s.ordinary(ctx, tx, j, d)
	pieces, err := pb.Rows(d["recording_pieces"])
	if err != nil {
		return snapshot{}, err
	}
	for _, p := range pieces {
		rid := pb.Text(p["recording_id"])
		if !pb.ID(rid) {
			return snapshot{}, pb.ErrInvalid
		}
		if _, ok := out.versions[rid]; ok {
			continue
		}
		recording, version, err := s.readRow(tx.GetVersion, j, rid)
		if err != nil {
			return snapshot{}, err
		}
		out.recordings[rid] = recording
		out.versions[rid] = version
	}
	return out, nil
}

func (s store) admit(tx *docstore.Tx, uid string) error {
	skip, err := s.Cutover(tx, uid)
	if err != nil {
		return err
	}
	if skip {
		return errCutover
	}
	return nil
}

func (s store) load(ctx context.Context, c apix.Call, j job) (snapshot, error) {
	if err := c.Err(); err != nil {
		return snapshot{}, err
	}
	var out snapshot
	err := s.Docs.FencedRead(ctx, tenant{j.UID, ctx.Err}, j.UID, func(tx *docstore.Tx) error {
		if err := s.admit(tx, j.UID); err != nil {
			return err
		}
		var e error
		out, e = s.loadRows(ctx, tx, j)
		return e
	})
	if err != nil {
		return snapshot{}, err
	}
	return out, nil
}

// check runs immediately before and after each external write. The stamp
// re-reads every source version inside the same update-only transaction.
func (s store) check(ctx context.Context, c apix.Call, b *build, update doc) error {
	if err := c.Err(); err != nil {
		return err
	}
	token, ok, err := s.Redis.Get(ctx, s.key(b.job))
	if err != nil || !ok || token != b.token {
		return errRetry
	}
	for id := range b.versions {
		if err := s.CheckWrite(ctx, b.UID, id); err != nil {
			return err
		}
	}
	run := s.Docs.FencedRead
	if update != nil {
		run = s.Docs.Fenced
	}
	return run(ctx, tenant{b.UID, ctx.Err}, b.UID, func(tx *docstore.Tx) error {
		if err := s.admit(tx, b.UID); err != nil {
			return err
		}
		if e := s.checkVersions(ctx, tx, b); e != nil {
			return e
		}
		if update == nil {
			return nil
		}
		ref, e := docstore.Doc("users", b.UID, "conversations", b.Conversation)
		if e != nil {
			return e
		}
		return tx.UpdateAtVersion(ref, update, b.versions[b.Conversation])
	})
}

func (s store) ordinary(ctx context.Context, tx *docstore.Tx, j job, row doc) [][2]time.Time {
	if j.Version != 2 || row["recording_pieces"] == nil || s.OrdinaryAudio == nil || !pb.Mixed(row) {
		return nil
	}
	return s.OrdinaryAudio(tx.TenantReader(ctx), j.UID, row)
}

func (s store) checkVersions(ctx context.Context, tx *docstore.Tx, b *build) error {
	// A marker or hold may change without touching either the owner or a piece.
	if !slices.Equal(b.ordinary, s.ordinary(ctx, tx, b.job, b.owner)) {
		return errRetry
	}
	for id, v := range b.versions {
		row, current, e := s.readRow(tx.GetVersion, b.job, id)
		if e != nil {
			return e
		}
		// A claimant marker can change without touching the recording.
		if !current.Equal(v) || id != b.Conversation && (row == nil) != (b.recordings[id] == nil) {
			return errRetry
		}
	}
	return nil
}
