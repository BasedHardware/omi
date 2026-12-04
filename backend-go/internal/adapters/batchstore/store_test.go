package batchstore

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The test jobs are inserted through the real queue as initializing rows.
// Only this fixture releases them in the activation transaction. Production
// will use the queue's registry, funding and tombstone checks on the same tx.
type fixtureEnqueuer struct{}

func (fixtureEnqueuer) EnqueueBatchTx(ctx context.Context, tx pgx.Tx, uid string, jobs []queue.NewJob) error {
	for _, job := range jobs {
		tag, err := tx.Exec(ctx, `UPDATE queue_jobs SET initializing=false,ready_at=clock_timestamp()
            WHERE uid=$1 AND job_key=$2 AND initializing`, uid, job.Key)
		if err != nil {
			return err
		}
		if tag.RowsAffected() != 1 {
			return queue.ErrAbsent
		}
	}
	return nil
}

func newFixture(t *testing.T) (*Store, *queuetest.Harness) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), batch.Declarations()...)
	pool, err := pgxpool.New(t.Context(), h.URL)
	must(t, err)
	t.Cleanup(pool.Close)
	s := New(pool, fixtureEnqueuer{})
	must(t, s.Migrate(t.Context()))
	return s, h
}

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func staged(owner batch.Owner, uploadID string, generation int64, items ...rules.AdmissionUnit) (batch.Upload, rules.AdmissionDecision) {
	upload := batch.Upload{
		OwnerID: owner.ID, Epoch: owner.Epoch, UploadID: uploadID, ContentID: "content-" + uploadID,
		PrivacyGeneration: generation, Archive: []batch.ObjectRef{{URI: "gs://fixture/archive-" + uploadID, Generation: 5}},
	}
	for i := range items {
		items[i].Unit.Key.OwnerID, items[i].Unit.Key.Epoch = owner.ID, owner.Epoch
		items[i].Unit.UploadID, items[i].Unit.Ordinal, items[i].Unit.PrivacyGeneration = uploadID, i, generation
	}
	return upload, rules.AdmissionDecision{Disposition: rules.Accepted, UploadID: uploadID, Digest: "digest-" + uploadID, Units: items}
}

func unit(id string, capture float64, state rules.UnitState) rules.AdmissionUnit {
	return rules.AdmissionUnit{State: state, Unit: batch.Unit{
		Key: batch.UnitKey{SegmentID: id}, Position: rules.Position{CaptureAt: capture, SegmentID: id},
		Format: batch.Format, Kind: rules.Conversation, Priority: rules.Fresh, Route: rules.Parakeet,
		Funding: rules.Platform, Audio: batch.ObjectRef{URI: "gs://fixture/audio-" + id, Generation: 1},
		DurationSeconds: 1, TargetConversationID: id,
	}}
}

func receipt(u batch.Upload, d rules.AdmissionDecision) batch.AdmissionReceipt {
	subjects := make([]string, 0, len(d.Units))
	for _, item := range d.Units {
		subjects = append(subjects, conversationIDs(u.ConversationID, item.Unit)...)
	}
	slices.Sort(subjects)
	return batch.AdmissionReceipt{
		Authority: batch.Authority{Owner: batch.Owner{ID: u.OwnerID, Epoch: u.Epoch}, UploadID: u.UploadID,
			ContentID: u.ContentID, PrivacyGeneration: u.PrivacyGeneration, ConversationIDs: slices.Compact(subjects)},
		Digest: d.Digest, Accepted: time.Unix(1_800_000_000, 0),
	}
}

func stageJob(t *testing.T, h *queuetest.Harness, item rules.AdmissionUnit, kind batch.Kind) queue.NewJob {
	t.Helper()
	u := item.Unit
	job, err := batch.NewJob(batch.Job{OwnerID: u.Key.OwnerID, Epoch: u.Key.Epoch, SegmentID: u.Key.SegmentID,
		UploadID: u.UploadID, Kind: kind, CommitReceipt: item.Result, Initializing: true})
	must(t, err)
	_, err = h.Store.Enqueue(t.Context(), job)
	must(t, err)
	return job
}

func TestAdmissionIsIdempotent(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "admit", Epoch: 3}
	u, decision := staged(owner, "first", 4, unit("part-a", 1, rules.Pending), unit("part-b", 2, rules.Pending))
	must(t, h.Store.Tenant(ctx, owner.ID, func(scope *queue.Scope) error {
		if err := s.SeedOwner(ctx, scope.Admitting(), owner, rules.Head{}); err != nil {
			return err
		}
		_, err := s.PrepareUpload(ctx, scope.Admitting(), u, decision, queue.NewJob{})
		return err
	}))
	guarded := queue.GuardedForTest(t, owner.ID, "recovery")
	auth, err := s.PreparedAuthority(ctx, guarded, owner, u.UploadID)
	must(t, err)
	if auth.ContentID != u.ContentID || auth.PrivacyGeneration != u.PrivacyGeneration ||
		!slices.Equal(auth.ConversationIDs, []string{"part-a", "part-b"}) {
		t.Fatalf("unexpected persisted recovery authority: %+v", auth)
	}
	first := stageJob(t, h, decision.Units[0], batch.KindComputeFresh)
	failed, err := batch.NewJob(batch.Job{OwnerID: owner.ID, Epoch: owner.Epoch, SegmentID: "part-b",
		UploadID: u.UploadID, Kind: batch.KindComputeFresh})
	must(t, err)
	a := queue.AdmittingForTest(t, owner.ID)
	wrong := receipt(u, decision)
	wrong.Authority.ConversationIDs = []string{"part-b"}
	if err = s.Activate(ctx, a, wrong, []queue.NewJob{first, failed}); !errors.Is(err, ErrConflict) {
		t.Fatalf("activation accepted a different conversation receipt: %v", err)
	}
	if err = s.Activate(ctx, a, receipt(u, decision), []queue.NewJob{first, failed}); !errors.Is(err, queue.ErrAbsent) {
		t.Fatalf("activation with missing staged sibling: %v", err)
	}
	firstRow, err := h.Store.Get(ctx, first.Key)
	must(t, err)
	if !firstRow.Initializing {
		t.Fatal("a failed activation released its first sibling")
	}
	second := stageJob(t, h, decision.Units[1], batch.KindComputeFresh)
	must(t, s.Activate(ctx, a, receipt(u, decision), []queue.NewJob{first, second}))
	must(t, s.Activate(ctx, a, receipt(u, decision), nil))
	for _, want := range []queue.NewJob{first, second} {
		row, rowErr := h.Store.Get(ctx, want.Key)
		must(t, rowErr)
		if row.Initializing {
			t.Fatal("activation left an initializing sibling")
		}
	}
	replayUpload, replay := staged(owner, "proposed", 4, unit("part-a", 1, rules.Pending), unit("part-b", 2, rules.Pending))
	replayUpload.ContentID, replay.Digest = u.ContentID, decision.Digest
	got, err := s.PrepareUpload(ctx, a, replayUpload, replay, queue.NewJob{})
	must(t, err)
	if got.Disposition != rules.CacheHit || got.UploadID != "first" || len(got.Units) != 2 {
		t.Fatalf("unexpected replay: %+v", got)
	}
	replay.Digest = "changed"
	conflict, err := s.PrepareUpload(ctx, a, replayUpload, replay, queue.NewJob{})
	must(t, err)
	if conflict.Disposition != rules.Busy || conflict.UploadID != "first" {
		t.Fatalf("changed digest: %+v", conflict)
	}
}

func TestEditedMigrationIsRefused(t *testing.T) {
	t.Parallel()
	s, _ := newFixture(t)
	ctx := t.Context()
	must(t, s.Ready(ctx))
	must(t, s.Migrate(ctx))
	_, err := s.pool.Exec(ctx, "INSERT INTO schema_batchstore(version,checksum) VALUES ('999_future.sql','future')")
	must(t, err)
	must(t, s.Ready(ctx))
	_, err = s.pool.Exec(ctx, "UPDATE schema_batchstore SET checksum='edited' WHERE version='001_batch.sql'")
	must(t, err)
	for name, check := range map[string]func(context.Context) error{"migrate": s.Migrate, "ready": s.Ready} {
		if err := check(ctx); !errors.Is(err, ErrSchema) {
			t.Errorf("%s accepted changed contents: %v", name, err)
		}
	}
}

func batchTables(t *testing.T, s *Store) []string {
	t.Helper()
	rows, err := s.pool.Query(t.Context(), `SELECT table_name FROM information_schema.tables
        WHERE table_schema=current_schema() AND table_type='BASE TABLE' AND starts_with(table_name,'batch_')
        ORDER BY table_name`)
	must(t, err)
	tables, err := pgx.CollectRows(rows, pgx.RowTo[string])
	must(t, err)
	if len(tables) < 5 {
		t.Fatalf("missing batch tables: %v", tables)
	}
	return tables
}

func TestEveryBatchTableCascadesFromQueueTenants(t *testing.T) {
	t.Parallel()
	s, _ := newFixture(t)
	for _, table := range batchTables(t, s) {
		var cascading bool
		err := s.pool.QueryRow(t.Context(), `SELECT EXISTS (
            SELECT 1 FROM information_schema.referential_constraints r
            JOIN information_schema.key_column_usage k
              ON (k.constraint_catalog,k.constraint_schema,k.constraint_name) =
                 (r.constraint_catalog,r.constraint_schema,r.constraint_name)
            JOIN information_schema.constraint_column_usage parent
              ON (parent.constraint_catalog,parent.constraint_schema,parent.constraint_name) =
                 (r.constraint_catalog,r.constraint_schema,r.constraint_name)
            WHERE k.table_schema=current_schema() AND parent.table_schema=current_schema()
              AND k.table_name=$1 AND k.column_name='uid'
              AND parent.table_name='queue_tenants' AND parent.column_name='uid' AND r.delete_rule='CASCADE')`, table).
			Scan(&cascading)
		must(t, err)
		if !cascading {
			t.Errorf("%s has no direct uid cascade to queue_tenants", table)
		}
	}
}

func countTenant(t *testing.T, s *Store, table, uid string) int {
	t.Helper()
	var count int
	query := fmt.Sprintf("SELECT count(*) FROM %s WHERE uid=$1", pgx.Identifier{table}.Sanitize())
	must(t, s.pool.QueryRow(t.Context(), query, uid).Scan(&count))
	return count
}
