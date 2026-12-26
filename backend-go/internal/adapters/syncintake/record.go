package syncintake

import (
	"context"
	"errors"
	"slices"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	unproven       = "audio_coverage_unproven"
	intakes        = "batch_pipeline_prod_intakes"
	duplicateField = "wal_duplicate_settlement_v1"
	jobRetention   = 45 * 24 * time.Hour // utils/batch_pipeline/retention.py RECEIPT_RETENTION
)

type recordView struct {
	uid, cid, content, protection    string
	generation                       int64
	target, prior, intake, canonical row
	jobs                             []row
	versions                         []time.Time
	now                              time.Time
}

func (r *recordView) load(tx *docstore.Tx, collection, id string, more ...string) (row, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, err
	}
	var data row
	v, err := tx.GetVersion(ref, &data)
	r.versions = append(r.versions, v)
	return data, err
}

func wait(reason string) api.RecordAnswer {
	return api.RecordAnswer{Wait: reason, Path: "-", Memo: "-"}
}

// Record resolves durable owners before ordinary enrollment. The only
// cross-engine responses are refusals. No Go session can adopt a Record WAL.
func (s *Store) Record(ctx context.Context, c apix.Call, b api.Batch, raw [][]byte) (api.RecordAnswer, error) {
	var a api.RecordAnswer
	if s.Standby || s.BackfillPaused && b.Lane == "backfill" {
		return a, nil
	}
	if s.Stage != "prod" || c.Tenant() == s.ProtectedUID || !s.Enabled {
		return a, api.ErrUnavailable
	}
	var r recordView
	uid := c.Tenant()
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		r = recordView{uid: uid, cid: b.Conversation, now: s.Clock.Now()}
		var err error
		a, err = r.discover(tx, b)
		if err != nil || a.Wait != "" || r.content == "" {
			return err
		}
		if _, ok := r.prior[duplicateField]; ok {
			a = r.duplicate(tx, b, s.Clock.Now())
		}
		return err
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, api.ErrPrivacyBlocked) {
		return api.RecordAnswer{}, api.ErrPrivacyBlocked
	}
	if err != nil {
		return api.RecordAnswer{}, api.ErrUnavailable
	}
	if a.Wait == "" && a.Status.JobID == "" && r.content != "" {
		a = s.answer(ctx, c, b, raw, &r)
	}
	if a.Wait == unproven {
		a.Precheck = inWaitCohort(c.Tenant(), "sync-record-coverage-precheck", s.Waits.precheck)
	}
	return a, nil
}

func (r *recordView) discover(tx *docstore.Tx, b api.Batch) (api.RecordAnswer, error) {
	var none api.RecordAnswer
	if r.cid == "" {
		session, err := r.load(tx, "users", r.uid, "recording_sessions", b.Session)
		if err != nil {
			return none, err
		}
		r.cid = field[string](session, "conversation_id")
		if r.cid == "" {
			return wait("target_unresolved"), nil
		}
	}
	target, err := r.load(tx, "users", r.uid, "conversations", r.cid)
	if err != nil {
		return none, err
	}
	if target["record_lane_owner"] == nil {
		return none, nil
	}
	if target["record_lane_owner"] != "batch_live_v1" {
		return none, api.ErrUnavailable
	}
	r.target = target
	if err = r.authority(tx); err != nil {
		return none, err
	}
	if target["source"] != source(b.Files) || field[string](target, "client_device_id") != b.Device {
		return wait("owner_context_mismatch"), nil
	}
	if b.Device == "" || (b.Session != "" && field[row](target, "external_data")["recording_session_id"] != b.Session) {
		return none, api.ErrUnavailable
	}
	r.content = sha("record-v1:" + r.uid + ":" + r.cid)
	r.prior, err = r.load(tx, "users", r.uid, "sync_content_ledger", b.ContentID)
	if err != nil {
		return none, err
	}
	if _, ok := r.prior[duplicateField]; ok {
		return none, nil
	}
	if r.prior != nil && (r.prior["dispatch_protocol"] != "batch_v1" || r.prior["job_id"] != "bp_"+r.content) {
		return wait("content_receipt_conflict"), nil
	}
	return none, r.readJobs(tx)
}

func (r *recordView) authority(tx *docstore.Tx) error {
	uid := r.uid
	owner, err := r.load(tx, "batch_pipeline_prod_owners", sha(uid))
	if err != nil || !pythonOwner(owner) {
		return api.ErrUnavailable
	}
	if err = r.holds(tx); err != nil {
		return err
	}
	auth, err := privacyAuthority(tx, sha(uid), 0)
	if err != nil {
		return err
	}
	r.generation = auth.generation
	user, err := r.load(tx, "users", uid)
	if err != nil {
		return err
	}
	if user == nil || user["migration_status"] != nil || user["private_cloud_sync_enabled"] == false || user["legal_hold"] == true {
		return api.ErrPrivacyBlocked
	}
	if _, _, err = targetPolicy(tx, user, uid, ""); err != nil {
		return err
	}
	r.protection = field[string](user, "data_protection_level")
	if r.protection == "" {
		r.protection = "enhanced"
	}
	tomb, err := r.load(tx, "users", uid, "deleted_conversations", r.cid)
	if err != nil {
		return err
	}
	t := r.target
	if tomb != nil || denied(t, "deleted", "discarded", "is_deleted", "uses_custom_stt", "legal_hold", "record_audio_removal_pending") || t["deleted_at"] != nil || t["sync_merged_into"] != nil || t["private_cloud_sync_enabled"] != true {
		return api.ErrPrivacyBlocked
	}
	return nil
}

func (r *recordView) readJobs(tx *docstore.Tx) error {
	var err error
	r.intake, err = r.load(tx, intakes, "bp_"+r.content)
	if err != nil || r.intake == nil {
		return err
	}
	i := r.intake
	if i["owner_id"] != r.uid || i["content_id"] != r.content || i["conversation_id"] != r.cid || i["owner_cancelled_at"] != nil || i["coalesce_group"] != nil {
		return api.ErrUnavailable
	}
	ids, ok := i["segment_ids"].([]any)
	if !ok || len(ids) > 128 {
		return api.ErrUnavailable
	}
	seen, expired := map[string]bool{}, false
	for _, id := range ids {
		segment, valid := id.(string)
		if !valid || seen[segment] {
			return api.ErrUnavailable
		}
		seen[segment] = true
		job, e := r.load(tx, "batch_pipeline_prod_jobs", segment)
		if e != nil {
			return e
		}
		if job == nil && float64(r.now.Unix())-field[float64](i, "accepted_at") > jobRetention.Seconds() {
			expired = true
			continue
		}
		if !r.validJob(job, segment) {
			return api.ErrUnavailable
		}
		r.jobs = append(r.jobs, job)
	}
	if expired {
		// Admission writes the receipt and every unit together, and a unit outlives its admission
		// by jobRetention: past that an absent unit has expired, before it one was lost.
		// The rest cannot prove the whole recording: answer as if the receipt had expired too.
		r.jobs = nil
	}
	r.canonical, err = r.load(tx, "users", r.uid, "sync_content_ledger", r.content)
	return err
}

func (r *recordView) validJob(j row, segment string) bool {
	sourceID := j["capture_source_conversation_id"]
	return j["segment_id"] == segment && j["owner_id"] == r.uid && j["conversation_id"] == r.cid &&
		(sourceID == nil || sourceID == r.cid) && j["source_conversation_ids"] == nil && j["privacy_generation"] == r.generation &&
		j["audio_erased_at"] == nil && j["journal_generation"] == nil && !denied(j, "shadow") && field[row](j, "artifact_disposition")["state"] != "missing"
}

func (r *recordView) recheck(tx *docstore.Tx, b api.Batch) error {
	next := recordView{uid: r.uid, cid: b.Conversation, now: r.now}
	answer, err := next.discover(tx, b)
	if err != nil || answer.Wait != "" || next.cid != r.cid || next.content != r.content || next.generation != r.generation || !slices.Equal(r.versions, next.versions) {
		return api.ErrUnavailable
	}
	return nil
}

func (s *Store) answer(ctx context.Context, c apix.Call, b api.Batch, raw [][]byte, r *recordView) api.RecordAnswer {
	if r.prior != nil {
		return r.status()
	}
	held := r.target["record_wal_handoff_present"] == true
	if held || !s.Waits.conversation {
		settling := s.Waits.settle
		if settling && (!r.closed() || len(b.Headers["X-Omi-Capture-Evidence"]) > 0) {
			if held {
				return api.RecordAnswer{Wait: unproven, Path: "settle", Memo: "-"}
			}
		} else if entries, structured := inspect(b, raw); structured {
			if entries == nil {
				return wait(unproven)
			}
			answer, found := s.handoff(ctx, c, b, raw, r, entries)
			if found || !s.Waits.conversation {
				return answer
			}
		}
	}
	if len(r.jobs) == 0 {
		return api.RecordAnswer{Wait: "record_jobs_missing", Path: "conversation", Memo: "off"}
	}
	return s.compare(ctx, c, b, raw, r, "")
}

func (r *recordView) closed() bool {
	if r.target["record_audio_closed"] != true {
		return false
	}
	for _, j := range r.jobs {
		if j["state"] != "committed" {
			return false
		}
	}
	return true
}

func (r *recordView) status() api.RecordAnswer {
	result := field[row](r.canonical, "result")
	count, ok := result["total_segments"].(int64)
	errs, valid := result["errors"].([]any)
	success := result["outcome"] == "success" || result["outcome"] == "expected_silence" || result["outcome"] == nil && count > 0
	if !ok || count < 0 || !valid || len(errs) != 0 || result["failed_segments"] != int64(0) || result["held_audio"] == true ||
		!success ||
		r.canonical["job_id"] != "bp_"+r.content || r.canonical["dispatch_protocol"] != "batch_v1" || r.canonical["status"] != "completed" ||
		!r.closed() || len(r.jobs) == 0 {
		return wait("receipt_status_missing")
	}
	for _, key := range []string{"new_memories", "updated_memories"} {
		if result[key] == nil {
			continue
		}
		ids, ok := result[key].([]any)
		if !ok {
			return wait("receipt_status_missing")
		}
		for _, id := range ids {
			if id != r.cid {
				return wait("receipt_status_missing")
			}
		}
	}
	return r.completed(r.intake, count)
}

func (r *recordView) completed(data row, count int64) api.RecordAnswer {
	files, ok := data["total_files"].(int64)
	lane := field[string](data, "lane")
	if !ok || files < 0 || count < 0 || (lane != "fresh" && lane != "backfill") {
		return wait("receipt_status_missing")
	}
	return api.RecordAnswer{Status: api.Status{JobID: "bp_" + r.content, State: "completed", Files: int(files), Segments: int(count), Poll: new(0), Lane: lane}}
}

func (r *recordView) holds(tx *docstore.Tx) error {
	hold, err := r.load(tx, "legal_holds", r.uid)
	if err != nil || !(docstore.DeletionState{Hold: hold}).HoldClear() {
		return api.ErrPrivacyBlocked
	}
	gate, err := r.load(tx, "legal_hold_deletion_gates", r.uid)
	if err != nil {
		return err
	}
	if gate == nil {
		return nil
	}
	if gate["schema_version"] != "legal_hold_deletion_gate.v1" || gate["uid"] != r.uid || field[string](gate, "kind") == "" || field[string](gate, "token") == "" || field[time.Time](gate, "started_at").IsZero() ||
		gate["state"] != "failed" && gate["state"] != "completed" {
		return api.ErrPrivacyBlocked
	}
	return nil
}

func pythonOwner(m row) bool {
	_, engine := m["batch_engine"]
	epoch, pinned := m["batch_engine_epoch"]
	n, valid := epoch.(int64)
	return m["go_batch_handback_cursor"] == nil && ((!engine && !pinned) || (m["batch_engine"] == "python" && valid && n > 0))
}
