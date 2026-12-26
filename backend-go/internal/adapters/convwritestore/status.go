package convwritestore

import (
	"context"
	"fmt"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Finalization resolves folded custody before consulting the legacy job collection.
func (s *Store) Finalization(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
	uid := c.Tenant()
	var row map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		row, err = s.StatusRow(tx, uid, id, false)
		return err
	})
	if err != nil {
		return nil, err
	}
	custody, _ := asMap(row["go_finalization_custody"])
	engine := row["finalization_engine"]
	key, exists := row["finalization_job_id"]
	rev := integer(row["finalization_revision"])
	if !exists && engine == "go" && rev > 0 && row["status"] == "completed" && row["finalization_status"] == "dead_letter" && custody["status"] == "dead_letter" && custody["terminal_outcome"] == "failure" && custody["last_failure_code"] == "conversation_unreadable" {
		key = s.JobID(uid, id, rev)
	}
	jobID, ok := key.(string)
	if !ok || jobID == "" {
		return nil, convwrite.ErrJob
	}
	job, err := s.loadJob(ctx, c, row, custody, jobID)
	if err != nil {
		return nil, err
	}
	if job["uid"] != uid || job["conversation_id"] != id {
		return nil, convwrite.ErrJob
	}
	fallback := false
	if engine == "go" {
		if !bound(row, job) {
			return nil, convwrite.ErrJob
		}
		fallback = true
		if s.worker != nil && c.Err() == nil {
			if result := s.worker(ctx, uid, id, jobID, rev); result != nil {
				job["status"], job["attempt_count"], job["terminal_outcome"] = result.Status, result.Attempts, result.Outcome
				fallback = false
			}
		}
	}
	return projectJob(jobID, job, fallback)
}

func (s *Store) loadJob(ctx context.Context, c apix.Call, row, custody map[string]any, id string) (map[string]any, error) {
	folded := custody["generation"] == "conversation_v1" && custody["job_id"] == id
	switch {
	case row["finalization_engine"] == "go" && custody != nil:
		if !folded {
			return nil, convwrite.ErrJob
		}
		return custody, nil
	case row["finalization_engine"] == "python" && folded:
		if !handedBack(row, custody) {
			return nil, convwrite.ErrJob
		}
		return custody, nil
	}
	ref, err := docstore.Doc("conversation_finalization_jobs", id)
	if err != nil {
		return nil, err
	}
	var job map[string]any
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &job)
		return readErr
	})
	return job, err
}

func asMap(raw any) (map[string]any, bool) { v, ok := raw.(map[string]any); return v, ok }

func integer(raw any) int64 {
	if n, ok := raw.(int64); ok {
		return n
	}
	return 0
}

func bound(row, job map[string]any) bool {
	epoch, rev := integer(row["finalization_owner_epoch"]), integer(row["finalization_revision"])
	return epoch > 0 && rev > 0 && job["finalization_engine"] == "go" && job["finalization_owner_epoch"] == epoch && job["finalization_revision"] == rev && job["processing_trigger"] == "sync_update"
}

func handedBack(row, job map[string]any) bool {
	epoch, rev, hand := integer(job["finalization_owner_epoch"]), integer(row["finalization_revision"]), integer(job["handed_back_sync_revision"])
	return epoch > 0 && rev > 0 && hand > 0 && row["finalization_owner_epoch"] == epoch+1 && job["go_fanout_sync_revision"] == hand && job["finalization_revision"] == rev && job["finalization_engine"] == "go" && job["processing_trigger"] == "sync_update" && job["status"] == "completed" && job["fanout_status"] == "completed"
}

func attempts(raw any) (int64, error) {
	if !truthy(raw) {
		return 0, nil
	}
	switch n := raw.(type) {
	case int64:
		return n, nil
	case float64:
		return int64(n), nil
	case bool:
		return 1, nil
	}
	return strconv.ParseInt(strings.TrimSpace(fmt.Sprint(raw)), 10, 64)
}

func projectJob(id string, job map[string]any, fallback bool) (map[string]any, error) {
	status := "unknown"
	if truthy(job["status"]) {
		status = fmt.Sprint(job["status"])
	}
	outcome := job["terminal_outcome"]
	switch outcome {
	case "success", "failure", "stale":
	default:
		outcome = "unknown"
	}
	fanout := job["fanout_status"]
	switch fanout {
	case "pending", "leased", "completed", "fenced":
	default:
		fanout = "unknown"
	}
	n, err := attempts(job["attempt_count"])
	if err != nil {
		return nil, err
	}
	retries, err := attempts(job["task_retry_count"])
	if err != nil {
		return nil, err
	}
	return map[string]any{"job_id": id, "status": status, "terminal": status == "completed" || status == "dead_letter", "retryable": fallback || status == "queued", "attempt_count": n, "task_retry_count": retries, "meeting_treatment_eligible": truthy(job["meeting_treatment_eligible"]), "terminal_outcome": outcome, "fanout_status": fanout}, nil
}
