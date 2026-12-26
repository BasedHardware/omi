package convwritestore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type intent struct {
	id, status               string
	generation               int64
	keys, created, projected bool
}

func (s *Store) finishSnapshot(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
	uid := c.Tenant()
	var row map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		row, err = s.StatusRow(tx, uid, id, true)
		if err != nil {
			return err
		}
		_, err = s.FinalBody(row)
		return err
	})
	return row, err
}

// Finalize attaches at most one durable job before attempting dispatch.
func (s *Store) Finalize(ctx context.Context, c apix.Call, f convwrite.Finish) (json.RawMessage, error) {
	uid := c.Tenant()
	s.noteEnd(ctx, c)
	row, err := s.finishSnapshot(ctx, c, f.ID)
	if err != nil {
		return nil, err
	}
	f.Projection = s.candidate(row, f.Projection)
	late := row["status"] != "in_progress"
	if late && f.Projection == nil {
		return s.FinalBody(row)
	}
	if !late {
		if len(c.Principal().Keys) != 0 {
			return nil, convwrite.ErrKeys
		}
		if s.Dispatch == nil {
			return nil, convwrite.ErrDispatch
		}
	}
	if f.Calendar != nil {
		external, _ := asMap(row["external_data"])
		if external == nil {
			external = map[string]any{}
		}
		external["calendar_meeting_context"] = f.Calendar
		row["external_data"], f.Calendar = external, external
	}
	var job intent
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		job = intent{}
		return s.admit(tx, uid, f, late, &job)
	})
	if err != nil {
		return nil, err
	}
	if job.projected {
		row["client_processing"] = f.Projection
	}
	if late {
		return s.FinalBody(row)
	}
	s.retireQuiet(ctx, c, f.ID)
	if job.created {
		s.invalidateStats(ctx, uid)
		s.ledgerEnd(ctx, c, f.ID)
	}
	switch job.status {
	case "", "missing", "no_content", "deferred", "completed", "dead_letter":
		latest, e := s.finishSnapshot(ctx, c, f.ID)
		if e != nil {
			return nil, e
		}
		return s.FinalBody(latest)
	}
	if job.keys {
		return nil, convwrite.ErrDispatch
	}
	name := fmt.Sprintf("listen-finalization-%s-%d", job.id, job.generation)
	payload := fmt.Appendf(nil, `{"job_id": %q, "dispatch_generation": %d}`, job.id, job.generation)
	// The durable job stays queued on an uncertain acknowledgement. The reconciler retries.
	if _, err = s.Dispatch(ctx, c, name, payload, time.Time{}); err != nil {
		slog.WarnContext(ctx, "conversation dispatch awaiting reconciliation")
	}
	row["status"] = "processing"
	s.clearCurrent(ctx, c, f.ID)
	return s.FinalBody(row)
}

func (s *Store) clearCurrent(ctx context.Context, c apix.Call, id string) {
	key := "users:" + c.Tenant() + ":in_progress_memory_id"
	if current, _, err := s.Redis.Get(ctx, key); err == nil && current == id && c.Err() == nil {
		if _, err = s.Redis.Do(ctx, "DEL", key); err != nil {
			slog.WarnContext(ctx, "current recording pointer cleanup failed")
		}
	}
}

func pythonOwned(row map[string]any) bool {
	engine, e := row["finalization_engine"]
	_, v := row["finalization_owner_epoch"]
	return !e && !v || engine == "python" && integer(row["finalization_owner_epoch"]) > 0
}

func (s *Store) admit(tx *docstore.Tx, uid string, f convwrite.Finish, late bool, j *intent) error {
	ref, err := docstore.Doc("users", uid, "conversations", f.ID)
	if err != nil {
		return err
	}
	var row map[string]any
	version, err := tx.GetVersion(ref, &row)
	if err != nil || version.IsZero() || !late && !pythonOwned(row) {
		return err
	}
	updates := map[string]any{}
	segments, ok := s.FinalTranscript(tx, uid, f.ID, row)
	if ok && s.projectionMatches(tx, uid, f, row, segments) {
		j.projected = true
	}
	if !late && row["deferred"] != true && row["discarded"] != true && row["status"] != "completed" && row["status"] != "failed" {
		photos, _ := asList(row["photos"])
		content := len(segments) > 0 || !ok || row["has_content"] == true || len(photos) > 0
		if !content {
			content, err = tx.HasChildren(ref, "photos")
			if err != nil {
				return err
			}
		}
		if content || s.early(tx, uid, row) {
			err = s.bindJob(tx, uid, f, row, updates, j)
		}
	}
	if err != nil {
		return err
	}
	return s.commitAdmission(tx, uid, f, row, updates, version, j)
}

func (s *Store) commitAdmission(tx *docstore.Tx, uid string, f convwrite.Finish, row, updates map[string]any, version time.Time, j *intent) error {
	// Python reads the correction overlay after staging a new job. Firestore aborts
	// that entire transaction, while a later, projection-only request can bind.
	if j.created && f.Projection != nil && row["has_transcript_corrections"] == true {
		return errors.New("correction read after outbox write")
	}
	if j.projected {
		updates["client_processing"] = f.Projection
	}
	if len(updates) == 0 {
		return nil
	}
	return s.StageEdit(tx, uid, f.ID, updates, version)
}

const jobsCollection = "conversation_finalization_jobs"

func (s *Store) bindJob(tx *docstore.Tx, uid string, f convwrite.Finish, row, updates map[string]any, j *intent) error {
	if boundID, ok := row["finalization_job_id"].(string); ok && boundID != "" {
		_, found, err := j.load(tx, boundID, uid, f.ID)
		if err != nil || found {
			return err
		}
	}
	if row["status"] == "processing" {
		return nil
	}
	rev := integer(row["finalization_revision"]) + 1
	id := s.JobID(uid, f.ID, rev)
	ref, found, err := j.load(tx, id, uid, f.ID)
	if err != nil || found && j.id == "" {
		return err
	}
	if !found {
		if err = s.stageJob(tx, ref, uid, f.ID, id, rev, row["client_platform"]); err != nil {
			return err
		}
		j.id, j.status, j.generation, j.created = id, "queued", 1, true
		if f.Calendar != nil {
			updates["external_data"] = f.Calendar
		}
	}
	maps.Copy(updates, map[string]any{"status": "processing", "finalization_job_id": id, "finalization_revision": rev, "finalization_status": j.status})
	return nil
}

func (j *intent) load(tx *docstore.Tx, id, uid, cid string) (docstore.Ref, bool, error) {
	ref, err := docstore.Doc(jobsCollection, id)
	if err != nil {
		return ref, false, err
	}
	var job map[string]any
	found, err := tx.Get(ref, &job)
	if err != nil || !found {
		return ref, found, err
	}
	if !pythonOwned(job) || job["uid"] != uid || job["conversation_id"] != cid {
		*j = intent{}
		return ref, true, nil
	}
	j.id = id
	j.status = field(job["status"])
	if j.status == "" {
		j.status = "queued"
	}
	j.generation = max(1, integer(job["dispatch_generation"]))
	j.keys = job["requires_byok"] == true
	return ref, true, nil
}

func (s *Store) stageJob(tx *docstore.Tx, ref docstore.Ref, uid, cid, id string, rev int64, platform any) error {
	const generation = "terminal-outcomes-v1"
	sum := sha256.Sum256([]byte(id))
	shard := binary.BigEndian.Uint32(sum[:4]) % 16
	aggregate, err := docstore.Doc("conversation_finalization_projection_shards", fmt.Sprintf("%s-%02d", generation, shard))
	if err != nil {
		return err
	}
	now := s.Clock.Now()
	job := map[string]any{
		"schema_version": 1, "uid": uid, "conversation_id": cid, "finalization_revision": rev, "status": "queued", "requires_byok": false, "client_platform": platform,
		"processing_trigger": "client_finalize", "force_process": true, "fanout_key": fmt.Sprintf("conversation:%s:finalization:%d", cid, rev),
		"fanout_status": "pending", "dispatch_generation": 1, "attempt_count": 0, "task_retry_count": 0,
		"projection_generation": generation, "projection_shard": int64(shard), "created_at": now, "updated_at": now, "dispatch_requested_at": now, "reconcile_after_at": now.Add(s.ReconcileAfter),
	}
	if s.NotesV2 {
		job["notes_gateway_protocol"] = 2
	}
	if err = tx.Create(ref, job); err != nil {
		return err
	}
	if err = tx.Merge(aggregate, map[string]any{"generation": generation, "shard": int64(shard)}); err != nil {
		return err
	}
	return tx.IncrementCounters(aggregate, map[string]any{"accepted": 1, "queued": 1})
}

func (s *Store) noteEnd(ctx context.Context, c apix.Call) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "conversation_v3_end_requests", rand.Text()[:20])
	if err != nil {
		return
	}
	now := s.Clock.Now()
	if err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		return tx.Create(ref, map[string]any{"at": now, "expires_at": now.Add(7 * 24 * time.Hour)})
	}); err != nil {
		slog.WarnContext(ctx, "end marker unavailable")
	}
}

func (s *Store) projectionMatches(tx *docstore.Tx, uid string, f convwrite.Finish, row map[string]any, segments []any) bool {
	if f.Projection == nil {
		return false
	}
	if row["has_transcript_corrections"] == true {
		corrected, ok := s.CorrectedTranscript(tx, uid, f.ID, segments)
		return ok && matchesTranscript(corrected, f.Projection)
	}
	return matchesTranscript(segments, f.Projection)
}
