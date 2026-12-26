package userstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"time"
	"unicode/utf8"

	"github.com/jackc/pgx/v5/pgxpool"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const batchJobs = "conversation_batch_purge_jobs"

// BatchPurger is for isolated replay of batch tasks only. No command wires it.
type BatchPurger struct {
	Docs              *docstore.Store
	Shadow            *pgxpool.Pool
	Clock             clock.Clock
	Token             func() string
	DeleteChunks      func(context.Context, string) error
	Objects           *gcs.ObjectsService
	Archives, Buckets []string
	Notify            func(context.Context, string, string) error
}

type purgeOwner struct {
	uid   string
	check func() error
}

func (o purgeOwner) Tenant() string { return o.uid }
func (o purgeOwner) Err() error     { return o.check() }

type purgeRun struct {
	*BatchPurger
	delayed, checkpointed     bool
	owner                     purgeOwner
	id, cid, key, token, kind string
	ref, hold, gate, tomb     docstore.Ref
	position, scan            doc
	members                   map[string]string
	delivery                  []string
	generation                int64
	started                   time.Time
	audioRetries              time.Duration
}

var (
	errSuperseded  = errors.New("purge superseded")
	errBusy        = errors.New("purge gate busy")
	errHeld        = errors.New("purge held")
	errPending     = errors.New("artifact pending")
	errCheckpoint  = errors.New("purge checkpointed")
	errUnsupported = errors.New("purge requires another executor")
)

// Purge resolves the tenant from the authenticated dispatch and rechecks it at claim.
func (b *BatchPurger) Purge(ctx context.Context, c apix.Call, id string, generation int64, kind string) (string, error) {
	if c.Principal().Class != apix.AuthInternalOIDC || c.Err() != nil {
		return "", errUnsupported
	}
	collection := map[string]string{"batch_purge": batchJobs, "erasure": "conversation_erasure_jobs", "session_audio": "session_audio_purge_jobs"}[kind]
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		return "", err
	}
	r := &purgeRun{BatchPurger: b, started: b.Clock.Now(), ref: ref, id: id, generation: generation, kind: kind}
	ctx, cancel := context.WithTimeout(ctx, 22*time.Minute)
	defer cancel()
	row, err := b.dispatch(ctx, collection, id)
	if err != nil {
		return "", err
	}
	if row == nil {
		return "missing", nil
	}
	if field[int64](row, "generation") != generation {
		return "superseded", nil
	}
	if kind == "session_audio" {
		return r.audio(ctx, row)
	}
	if err = r.bind(row, ctx.Err); err != nil {
		return "", err
	}
	r.delayed = row["post_window"] == true
	r.members = map[string]string{r.cid: r.id}
	if kind == "batch_purge" {
		err = r.claimBatch(ctx, row)
	} else {
		err = r.claim(ctx)
	}
	switch {
	case errors.Is(err, errSuperseded):
		return "superseded", nil
	case errors.Is(err, errLeased):
		return "in_progress", nil
	case err != nil:
		return "", err
	}
	outcome, runErr := r.execute(ctx)
	if err = r.finish(ctx, outcome); errors.Is(err, errSuperseded) {
		return "superseded", nil
	} else if err != nil {
		return "", err
	}
	return outcome, runErr
}

func (r *purgeRun) bind(row doc, check func() error) error {
	uid := field[string](row, "uid")
	r.cid = field[string](row, "conversation_id")
	if len(uid) > 256 {
		return errUnsupported
	}
	tomb, err := docstore.Doc("users", uid, "deleted_conversations", r.cid)
	if err != nil {
		return err
	}
	r.tomb = tomb
	r.hold, err = docstore.Doc("legal_holds", uid)
	if err != nil {
		return err
	}
	r.gate, err = docstore.Doc("legal_hold_deletion_gates", uid)
	if err != nil {
		return err
	}
	r.owner = purgeOwner{uid, check}
	r.key = fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
	r.token = r.Token()
	if r.token == "" {
		return errUnsupported
	}
	return nil
}

func (r *purgeRun) fenced(ctx context.Context, fn func(*docstore.Tx) error) error {
	return r.Docs.Fenced(ctx, r.owner, r.owner.uid, fn)
}

func arm(row doc) doc { return doc{"armed_at": row["armed_at"], "arm_revision": row["arm_revision"]} }

var errLeased = errors.New("purge lease held")

func (r *purgeRun) claim(ctx context.Context) error {
	now := r.Clock.Now()
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		var row doc
		if _, err := tx.Get(r.ref, &row); err != nil {
			return err
		}
		if row["generation"] != r.generation || row["uid"] != r.owner.uid || row["conversation_id"] != r.cid {
			return errSuperseded
		}
		if delayedSlot(r.owner.uid, row).After(now) {
			return errSuperseded
		}
		if (row["post_window"] == true) != r.delayed || !r.delayed && populated(row["owner_batch"]) || row["owner_scan"] != nil {
			return errUnsupported
		}
		if field[time.Time](row, "lease_until").After(now) {
			return errLeased
		}
		return tx.Update(r.ref, r.leaseFields(row, now))
	})
}

func (r *purgeRun) leaseFields(row doc, now time.Time) doc {
	until := now.Add(5 * time.Minute)
	due := field[time.Time](row, "due_at")
	if r.delayed && row["post_window_due_at"] != nil {
		due = field[time.Time](row, "post_window_due_at")
	}
	if due.Before(until) {
		due = until
	}
	fields := doc{"run_token": r.token, "lease_generation": r.generation, "lease_until": until}
	schedule(row, fields, due)
	if r.kind == "batch_purge" {
		r.position = field[doc](row, "progress")
		if r.position == nil || !sameArm(row) {
			r.position = doc{}
			if row["owner_batch"] != nil {
				fields["owner_batch"] = docstore.DeleteField
			}
		}
		fields["progress"], fields["progress_arm"] = r.position, arm(row)
	}
	return fields
}

func (r *purgeRun) owned(tx *docstore.Tx) (doc, error) {
	var row doc
	if _, err := tx.Get(r.ref, &row); err != nil {
		return nil, err
	}
	if row["run_token"] != r.token || row["generation"] != r.generation || row["uid"] != r.owner.uid || row["conversation_id"] != r.cid {
		return nil, errSuperseded
	}
	return row, nil
}

func (r *purgeRun) renew(tx *docstore.Tx, position doc) error {
	if r.scan != nil {
		return r.renewScan(tx, position)
	}
	row, err := r.owned(tx)
	if err != nil {
		return err
	}
	if !sameArm(row) {
		return errSuperseded
	}
	changes := doc{"lease_until": r.Clock.Now().Add(5 * time.Minute)}
	if position != nil {
		changes["progress"] = position
	}
	return tx.Update(r.ref, changes)
}

func (r *purgeRun) execute(ctx context.Context) (string, error) {
	err := r.traverse(ctx)
	switch {
	case err == nil:
		return "purged", nil
	case errors.Is(err, errNoTomb):
		return "no_tombstone", nil
	case errors.Is(err, errHeld):
		return "held", nil
	case errors.Is(err, errBusy):
		return "busy", nil
	case errors.Is(err, errPending):
		return "artifact_pending", nil
	case errors.Is(err, errCheckpoint):
		return "checkpointed", nil
	case errors.Is(err, errSuperseded):
		return "superseded", nil
	default:
		return "failed", err
	}
}

func (r *purgeRun) finish(ctx context.Context, outcome string) error {
	if r.scan != nil {
		return r.finishScan(ctx, outcome)
	}
	now := r.Clock.Now()
	rearmed := false
	err := r.fenced(ctx, func(tx *docstore.Tx) error {
		row, err := r.owned(tx)
		if err != nil {
			return err
		}
		changes := doc{"run_token": nil, "lease_until": nil, "lease_generation": nil, "last_outcome": outcome}
		rearmed = r.kind == "batch_purge" && !sameArm(row)
		switch {
		case rearmed:
			changes["progress"], changes["progress_arm"], changes["last_outcome"] = doc{}, arm(row), "rearmed"
			changes["due_at"], changes["attempts"] = now, 0
			if slot := delayedSlot(r.owner.uid, row); slot.After(now) {
				changes["due_at"] = slot
			}
			if row["owner_batch"] != nil {
				changes["owner_batch"] = docstore.DeleteField
			}
		case outcome == "purged" || outcome == "no_tombstone":
			return r.finishDelayed(tx, field[doc](row, "owner_batch"), outcome == "no_tombstone", now)
		case outcome == "held":
			changes["due_at"] = now.Add(time.Hour)
		case outcome == "failed":
			delay := 10 * time.Minute
			if r.delayed {
				delay = min(6*time.Hour, delay<<min(16, max(0, field[int64](row, "attempts")-1)))
			}
			changes["due_at"] = now.Add(delay)
		case outcome == "busy":
			changes["due_at"], changes["attempts"] = now.Add(30*time.Second), 0
		case outcome == "artifact_pending":
			changes["due_at"], changes["attempts"] = now.Add(4*time.Minute), 0
		default:
			changes["due_at"], changes["attempts"] = now, 0
		}
		schedule(row, changes, field[time.Time](changes, "due_at"))
		return tx.Update(r.ref, changes)
	})
	if err == nil && rearmed {
		return errSuperseded
	}
	return err
}

func (r *purgeRun) lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error) {
	out := make([]docstore.Snapshot, len(refs))
	err := r.Docs.FencedRead(ctx, r.owner, r.owner.uid, func(tx *docstore.Tx) error {
		for i, ref := range refs {
			var d doc
			version, e := tx.GetVersion(ref, &d)
			if e != nil {
				return e
			}
			out[i] = docstore.Snapshot{Exists: !version.IsZero(), Fields: d, UpdateTime: version}
		}
		return nil
	})
	return out, err
}

// Task keys are fixed-length hex digests. Seek to the last nibble's prefix
// and accept only the requested path. Claim rechecks the dispatch in full.
func (b *BatchPurger) dispatch(ctx context.Context, collection, id string) (doc, error) {
	target := collection + "/" + id
	_, size := utf8.DecodeLastRuneInString(id)
	scan := docstore.GroupScan{Collection: collection, Fields: []string{"uid", "generation", "conversation_id", "conversation_ids", "armed_at", "post_window", "lease_until", "scan_leader", "scan_epoch", "owner_scan", "progress"}, Limit: 1}
	if len(id) > size {
		scan.AfterPath = target[:len(target)-size]
	}
	for {
		rows, err := b.Docs.ScanCollection(ctx, scan)
		if err != nil || len(rows) == 0 || rows[0].Path > target {
			return nil, err
		}
		if rows[0].Path == target {
			return rows[0].Fields, nil
		}
		scan.AfterPath = rows[0].Path
	}
}
