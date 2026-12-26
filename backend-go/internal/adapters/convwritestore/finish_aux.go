package convwritestore

import (
	"context"
	"crypto/sha256"
	"fmt"
	"log/slog"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) early(tx *docstore.Tx, uid string, row map[string]any) bool {
	external, _ := asMap(row["external_data"])
	producer, _ := asMap(row["listen_batch_producer"])
	created, valid := row["created_at"].(time.Time)
	if row["record_lane_owner"] != "batch_live_v1" || row["server_batch_only"] != true && external["server_batch_only"] != true ||
		row["server_batch_audio_received"] != true || row["server_batch_audio_closed"] == true || integer(producer["version"]) == 1 ||
		!valid || s.Clock.Now().Sub(created) < 10*time.Second {
		return false
	}
	if s.EarlyFinish != "" && s.EarlyFinish != "cohort" {
		return s.EarlyFinish == "on"
	}
	ref, err := docstore.Doc("rollout_cohorts", uid)
	if err != nil {
		return false
	}
	var cohort map[string]any
	if _, err = tx.Get(ref, &cohort); err != nil {
		return false
	}
	stage := s.Stage
	if stage == "" {
		stage = "local"
	}
	flags, _ := asMap(cohort["cohorts"])
	members, _ := asMap(flags[stage])
	return members["v3-fast-finish"] == true
}

func (s *Store) ledgerEnd(ctx context.Context, c apix.Call, id string) {
	if s.LedgerOff {
		return
	}
	ref, err := docstore.Doc("users", c.Tenant(), "pipeline_ledger", id)
	if err != nil {
		return
	}
	if err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var row map[string]any
		if found, e := tx.Get(ref, &row); e != nil || !found || len(row) == 0 {
			return e
		}
		stamp := float64(s.Clock.Now().UnixMicro()) / 1e6
		last, ok := row["end_at"].(float64)
		if !ok {
			last = float64(integer(row["end_at"]))
		}
		if row["end_type"] == "user_initiated" && math.Abs(last-stamp) < 1 {
			return nil
		}
		return tx.Update(ref, map[string]any{"end_type": "user_initiated", "end_at": stamp, "end_observed_at": stamp, "updated_at": stamp})
	}); err != nil {
		slog.WarnContext(ctx, "finalization bookkeeping unavailable")
	}
}

func (s *Store) retireQuiet(ctx context.Context, c apix.Call, id string) {
	uid := c.Tenant()
	ref, err := docstore.Doc(jobsCollection, fmt.Sprintf("quiet-%x", sha256.Sum256([]byte(uid+"\x00"+id))))
	if err != nil {
		return
	}
	if err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var job, row map[string]any
		if _, e := tx.Get(ref, &job); e != nil || job["kind"] != "listen_quiet_check" {
			return e
		}
		done := job["status"] == "quiet_done"
		if _, ok := job["reconcile_after_at"]; done && !ok {
			return nil
		}
		source, e := docstore.Doc("users", uid, "conversations", id)
		if e != nil {
			return e
		}
		if _, e = tx.Get(source, &row); e != nil {
			return e
		}
		if row["status"] == "in_progress" && row["discarded"] != true && row["deleted"] != true && field(row["sync_merged_into"]) == "" && field(row["finalization_job_id"]) == "" {
			return nil
		}
		now := s.Clock.Now()
		changes := map[string]any{"status": "quiet_done", "updated_at": now, "reconcile_after_at": docstore.DeleteField}
		if !done {
			changes["expires_at"] = now.Add(90 * 24 * time.Hour)
		}
		return tx.Update(ref, changes)
	}); err != nil {
		slog.WarnContext(ctx, "finalization bookkeeping unavailable")
	}
}
