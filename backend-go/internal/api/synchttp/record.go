package synchttp

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"regexp"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type recordSource interface {
	RecordMemo(context.Context, apix.Call, string) (RecordAnswer, error)
	Record(context.Context, apix.Call, Batch, [][]byte) (RecordAnswer, error)
}

// RecordAnswer is zero only when the ordinary intake still owns routing.
// A wait never conveys custody and never pauses the whole account.
type RecordAnswer struct {
	Wait, Path, Memo          string
	Covered, Precheck, Packet bool
	Status                    Status
	Seconds, Remaining        int
	Key, Owner                string
}

func memoEligible(files []clip, b Batch) bool {
	if len(b.Headers["X-Omi-Wal-Coverage-Recovery"]) > 0 {
		return false
	}
	for _, f := range files {
		stamp, ok := timestamp(f.Name)
		if ok && (stamp > float64(b.Received.Unix()+600) || strings.Contains(f.Name, "_clke")) {
			return false
		}
	}
	return true
}

func (p Ports) recordReply(ctx context.Context, c apix.Call, b Batch, a RecordAnswer, files []clip, trusted bool) output {
	if c.Err() != nil || ctx.Err() != nil {
		return workerError(ErrUnavailable)
	}
	if a.Covered {
		return recordJSON(200, struct {
			New     []string `json:"new_memories"`
			Updated []string `json:"updated_memories"`
			Failed  int      `json:"failed_segments"`
			Total   int      `json:"total_segments"`
			Errors  []string `json:"errors"`
			Outcome string   `json:"outcome"`
		}{[]string{}, []string{}, 0, 0, []string{}, "success"})
	}
	if s := a.Status; s.JobID != "" {
		return recordJSON(202, struct {
			Job      string `json:"job_id"`
			State    string `json:"status"`
			Files    int    `json:"total_files"`
			Segments int    `json:"total_segments"`
			Poll     *int   `json:"poll_after_ms"`
			Lane     string `json:"lane"`
		}{s.JobID, s.State, s.Files, s.Segments, s.Poll, s.Lane})
	}
	seconds := 30
	if a.Path == "coverage" && a.Memo == "hit" {
		seconds = max(30, a.Seconds)
	}
	out := recordJSON(503, fields{"code": "record_capture_pending", "detail": "Retain local audio until the registered record is complete", "retry_after_seconds": seconds})
	maps.Copy(out.Header, p.recordHeaders(c.Tenant(), b, a, files, trusted))
	if p.RecordLog != nil {
		p.logWait(b, a)
	}
	return out
}

func (p Ports) logWait(b Batch, a RecordAnswer) {
	switch a.Wait {
	case "record_jobs_missing", "reservation_pending", "owner_context_mismatch", "audio_coverage_unproven", "receipt_status_missing", "content_receipt_conflict", "alias_conflict", "target_unresolved":
	case "artifact_lookup_failed", "coverage_check_failed", "alias_write_failed", "receipt_status_read_failed":
		p.RecordLog("event=sync_record_upload outcome=pending reason=" + a.Wait)
		return
	default:
		return
	}
	trace := "-"
	if h := b.Headers["X-Cloud-Trace-Context"]; len(h) == 1 {
		if m := regexp.MustCompile(`^([0-9a-fA-F]{32})(/|$)`).FindStringSubmatch(h[0]); m != nil {
			trace = strings.ToLower(m[1])
		}
	}
	p.RecordLog(fmt.Sprintf("event=sync_record_upload outcome=pending reason=%s record=- path=%s memo=%s", a.Wait, a.Path, a.Memo))
	p.RecordLog("sync_upload_refused status=503 class=designed reason=record_wait_" + a.Wait + " trace=" + trace)
}

func (p Ports) recordHeaders(uid string, b Batch, a RecordAnswer, files []clip, trusted bool) headers {
	coverage := a.Wait == "audio_coverage_unproven" && a.Precheck && slices.Equal(b.Headers["X-Omi-Wal-Coverage"], []string{"1"})
	freshWait := a.Memo == "miss" || (a.Wait == "record_jobs_missing" && a.Memo == "off")
	retry := trusted && a.Path == "conversation" && freshWait && slices.Equal(b.Headers["X-Omi-Wal-Retry"], []string{"1"})
	h := headers{}
	if coverage {
		h["X-Omi-Wal-Coverage"] = "pending"
	}
	if (!coverage && !retry) || b.Device == "" {
		return h
	}
	var claims []Claim
	size := 0
	for _, f := range files {
		if f.original != f.Name || strings.Contains(f.Name, "\n") || len(f.Name) > 255 || (retry && f.Timestamp > float64(b.Received.UnixMicro())/1e6) {
			return h
		}
		size += f.Size
		claims = append(claims, Claim{Name: f.Name, SHA256: f.SHA256})
	}
	now := p.Clock.Now().Unix()
	if retry {
		slices.SortFunc(claims, func(a, b Claim) int { return strings.Compare(a.Name, b.Name) })
		data, err := proofJSON([]any{"wal-conversation-wait-v1", uid, b.Device, b.Conversation, claims, now + 120})
		if err == nil {
			h["X-Omi-Wal-Retry"] = fmt.Sprintf("%d.%s", now+120, sign(p.Secret, data))
		}
	}
	if coverage && a.Remaining > 1 && a.Key != "" {
		p.ticketHeader(h, uid, b, a, now, size)
	}
	return h
}

func (p Ports) ticketHeader(h headers, uid string, b Batch, a RecordAnswer, now int64, size int) {
	target := b.Conversation
	if target == "" {
		target = "-"
	}
	prefix := fmt.Sprintf("%d.%s.%s.%d", now+int64(min(5400, a.Remaining-1)), a.Owner, a.Key, size)
	version := "wal-coverage-wait-v1"
	if a.Packet {
		version = "wal-coverage-wait-packet-v1"
	}
	data, err := proofJSON([]string{version, uid, b.Device, target, b.ContentID, prefix})
	if err == nil {
		h["X-Omi-Wal-Coverage"] = prefix + "." + sign(p.Secret, data)
	}
}

func recordJSON(status int, body any) output {
	raw, err := json.Marshal(body)
	if err != nil {
		return uploadError()
	}
	return output{Status: status, Reason: "sync_response", Raw: raw, Header: headers{"Content-Type": "application/json"}}
}
