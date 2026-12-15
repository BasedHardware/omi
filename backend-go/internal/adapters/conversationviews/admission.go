package conversationviews

import (
	"log/slog"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// WithBatchStage selects the primary job collection for owner reads.
func (s *Store) WithBatchStage(stage string, log *slog.Logger) *Store {
	s.batchStage, s.log = stage, log
	return s
}

type captureWait struct {
	deadline                              time.Time
	closed, failed, projected, summarized bool
}

func seconds(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	}
	return 0
}

func readWait(fields map[string]any) captureWait {
	admitted := max(seconds(fields["record_admitted_at"]), seconds(fields["home_transcription_queue_observed_at"]))
	w := captureWait{
		closed:     admitted > 0 || fields["record_audio_closed"] == true || fields["server_batch_audio_closed"] == true,
		failed:     fields["record_upload_failed"] == true || fields["finalization_status"] == "dead_letter",
		projected:  seconds(fields["record_projection_revision"]) > 0,
		summarized: fields["summary_output_present"] == true || fields["summary_completed_at"] != nil,
	}
	for _, prefix := range []string{"home_transcription", "episode_transcription"} {
		due, ok := fields[prefix+"_deadline_at"].(time.Time)
		if !ok {
			continue
		}
		start, ok := fields[prefix+"_pending_at"].(time.Time)
		if !ok {
			start = due.Add(-2 * time.Hour)
		}
		if admitted > 0 && admitted < 253402300800 && time.Unix(int64(admitted), 0).After(start) {
			start = time.Unix(int64(admitted), 0)
		}
		w.deadline = start.Add(24 * time.Hour)
		break
	}
	return w
}

// present applies the wait clock to the owner copy and selects rows needing current job evidence.
func (w captureWait) present(d *Detail, row storedDetail, now time.Time) bool {
	if d.Locked || d.Discarded || d.Status != "completed" || w.projected || w.summarized || len(d.Segments) != 0 ||
		(row.RecordLaneOwner != "batch_live_v1" && row.RecordLaneOwner != "batch_sync_v1") ||
		(w.deadline.IsZero() && !w.closed) || row.Structured.hasNotes() {
		return false
	}
	if strings.TrimSpace(row.UserTitle) == "" {
		applyHoldTitle(d, row)
		if strings.TrimSpace(d.Title) != "" {
			return false
		}
		if !w.deadline.IsZero() {
			if w.failed || !now.Before(w.deadline) {
				d.Title, d.Overdue = "Couldn't transcribe", !w.failed
			} else {
				d.Status, d.Title, d.Transcribing = "processing", "Transcribing…", true
			}
		}
	}
	return !w.failed
}

func (s *Store) admissions(tx docstore.TenantReadTx, rows []Detail, pending map[string]string, now time.Time) {
	if len(pending) == 0 || (s.batchStage != "prod" && s.batchStage != "dev") {
		return
	}
	ids := make([]string, 0, len(pending))
	for i := range rows {
		if _, ok := pending[rows[i].ID]; ok {
			ids = append(ids, rows[i].ID)
		}
	}
	jobs := s.readJobs(tx, ids)
	for i := range rows {
		d := &rows[i]
		d.Admission = admission(jobs[d.ID], now, 24*60*60)
		if d.Admission == conversations.Processing {
			d.Status, d.Transcribing, d.Overdue = "processing", true, false
			d.Title = pending[d.ID]
			if strings.TrimSpace(d.Title) == "" {
				d.Title = "Transcribing…"
			}
		}
	}
}

func (s *Store) readJobs(tx docstore.TenantReadTx, ids []string) map[string][]docstore.BatchAdmission {
	remaining := 256
	jobs := make(map[string][]docstore.BatchAdmission)
	for batch := range slices.Chunk(ids, 30) {
		page, err := tx.BatchAdmissionJobs(s.batchStage, batch, remaining)
		if err != nil {
			s.log.Warn("batch admission unavailable, using conversation wait clock")
			break
		}
		// A truncated sibling set cannot rule out failure or cancellation.
		if len(page) == remaining {
			break
		}
		remaining -= max(1, len(page))
		for _, job := range page {
			jobs[job.Conversation] = append(jobs[job.Conversation], job)
		}
		if remaining == 0 {
			break
		}
	}
	return jobs
}

// admission is transcribing_hold._admission over one conversation's jobs; window is
// home_transcription_max_age_seconds.
func admission(jobs []docstore.BatchAdmission, now time.Time, window float64) conversations.Admission {
	var result conversations.Admission
	for _, job := range jobs {
		if job.State == "dead" || job.State == "quarantined" || job.State == "privacy_blocked" ||
			job.State == "committed" && slices.Contains([]string{"held", "failed_held", "cancelled"}, job.Recovery) {
			return ""
		}
		if job.Decision.Outcome == "held" && job.Decision.Reason == "allowance_exhausted" {
			if job.State == "allowance_held" || job.State == "retry" {
				result = conversations.AllowanceHeld
			}
			continue
		}
		if result == "" && activeJob(job, float64(now.Unix())+float64(now.Nanosecond())/1e9, window) {
			result = conversations.Processing
		}
	}
	return result
}

func activeJob(job docstore.BatchAdmission, now, window float64) bool {
	var stamp float64
	switch job.State {
	case "ready":
		stamp = job.Available
	case "leased":
		left := job.LeaseUntil - now
		return left > 0 && left <= window
	case "result_ready", "committed":
		stamp = job.Ready
	default:
		return false
	}
	return stamp > 0 && stamp <= now && now-stamp < window
}
