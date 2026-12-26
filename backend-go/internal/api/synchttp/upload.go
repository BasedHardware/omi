package synchttp

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func sign(key []byte, s string) string {
	h := hmac.New(sha256.New, key)
	h.Write([]byte(s))
	return fmt.Sprintf("%x", h.Sum(nil))
}

func (p Ports) identity(uid string, claims []Claim) string {
	keys := make([]string, len(claims))
	for i, f := range claims {
		keys[i] = f.Name + ":" + strings.ToLower(f.SHA256)
	}
	slices.Sort(keys)
	return sign(p.Secret, uid+"\n"+strings.Join(keys, "\n"))
}

func (p Ports) upload(ctx context.Context, c apix.Call, in apix.Input, shared bool) output {
	return p.receive(ctx, c, in, shared, nil)
}

func (p Ports) receive(ctx context.Context, c apix.Call, in apix.Input, shared bool, intake UploadIntake) output {
	b := Batch{Received: p.Clock.Now(), Device: device(in), Conversation: query(in, "conversation_id"),
		Session: strings.TrimSpace(query(in, "recording_session_id")), Repair: query(in, "repair_job_id"),
		EndID: query(in, "end_id"), Headers: map[string][]string{}}
	for _, key := range uploadHeaders() {
		if values := in.HeaderValues(key); len(values) > 0 {
			b.Headers[key] = values
		}
	}
	if o := offsets(in, &b); o.Status != 0 {
		return o
	}
	files, o := parts(in, shared)
	if o.Status != 0 {
		return o
	}
	if shared {
		if o = p.expand(ctx, c, in, files, p.Blobs.Recover); o.Status != 0 {
			return o
		}
	}
	signed := p.verify(c, b, files, in.Header("X-Omi-Sync-Capture-Manifest"))
	files = canonical(files)
	if len(files) == 0 {
		if len(in.Query("repair_job_id")) != 0 {
			return coded(409, "sync_repair_bundle_changed", "The original complete upload is required; retain local audio")
		}
		return reply(200, fields{"new_memories": []string{}, "updated_memories": []string{}})
	}
	if o = p.earlyWait(ctx, c, in, b, files, intake); o.Status != 0 {
		return o
	}
	claims := make([]Claim, len(files))
	for i, f := range files {
		claims[i].Name = f.Name
	}
	trusted := signed != nil && p.trusted(ctx, c, b.Device, b.Conversation, claims)
	if o = validate(files, &b, float64(b.Received.UnixMicro())/1e6, trusted); o.Status != 0 {
		return o
	}
	for i, f := range files {
		if signed != nil && signed[f.original] != f.SHA256 {
			return coded(422, "capture_manifest_mismatch", "Fresh capture manifest did not match the uploaded audio")
		}
		claims[i].SHA256 = f.SHA256
		b.Files = append(b.Files, f.File)
	}
	b.ContentID = p.identity(c.Tenant(), claims)
	if intake != nil {
		return p.submitUpload(ctx, c, b, files, intake, len(in.Query("repair_job_id")) > 0, trusted)
	}
	b.JobID = "bp_" + b.ContentID
	return p.admit(ctx, c, b, files, len(in.Query("repair_job_id")) != 0)
}

type receipt struct {
	Token    string    `firestore:"token"`
	Expires  time.Time `firestore:"expires"`
	State    string    `firestore:"state"`
	JobID    string    `firestore:"job_id"`
	Lane     string    `firestore:"lane"`
	Files    int       `firestore:"total_files"`
	Segments int       `firestore:"total_segments"`
	Poll     int       `firestore:"poll_after_ms"`
}

func start(s Status, lookup bool) output {
	body := fields{"job_id": s.JobID, "status": s.State, "total_files": s.Files, "total_segments": s.Segments, "poll_after_ms": s.Poll}
	if !lookup && s.Reason == "allowance_held" {
		body["reason_code"], body["poll_after_ms"] = s.Reason, heldPollMS
	}
	o := reply(202, body)
	if lookup {
		if s.ReceiptFiles != nil {
			body["total_files"] = *s.ReceiptFiles
		}
		o.Header = headers{"X-Omi-Wal-Receipt": "found"}
	} else {
		body["lane"] = s.Lane
		if s.Reason == "owner_cancelled" {
			body["reason_code"] = s.Reason
		}
	}
	return o
}

func (r receipt) status() Status {
	return Status{JobID: r.JobID, State: r.State, Files: r.Files, Segments: r.Segments, Lane: r.Lane, Poll: &r.Poll}
}

// A staging lease has no public job yet. The phone adopts any job_id in a
// 409 as queued, so it must retry the upload until the worker has committed.
func busy() output {
	o := reply(409, fields{"code": "sync_content_in_progress", "detail": "The same audio is already processing", "poll_after_ms": 10000})
	o.Header = headers{"Retry-After": "10"}
	return o
}

func uploadError() output {
	return detail(500, "Sync upload could not be accepted; local audio remains available.")
}

func (p Ports) admit(ctx context.Context, c apix.Call, b Batch, files []clip, repair bool) output {
	a, err := p.Processor.Preflight(ctx, c, b)
	if err != nil {
		return workerError(err)
	}
	if o := policyResult(a, &b); o.Status != 0 {
		return o
	}
	return p.claim(ctx, c, b, files, repair)
}

func (p Ports) claim(ctx context.Context, c apix.Call, b Batch, files []clip, repair bool) output {
	var r receipt
	found, err := p.Store.Load(ctx, c, "sync_http_jobs", b.JobID, &r)
	if err != nil {
		return uploadError()
	}
	if repair && (!found || r.JobID != b.Repair || r.State == "staging") {
		return coded(409, "sync_repair_bundle_changed", "Retain the original complete local upload")
	}
	if found && !repair {
		if r.State != "staging" {
			if r.JobID != b.JobID && !SessionHandle(r.JobID) {
				return workerError(ErrUnavailable)
			}
			return p.replay(ctx, c, r)
		}
		if b.Received.Before(r.Expires) {
			return busy()
		}
	}
	token := c.Operation("stage") + "-" + fmt.Sprint(b.Received.UnixNano())
	row := fields{"job_id": b.JobID, "token": token, "state": "staging", "expires": b.Received.Add(5 * time.Minute)}
	if !repair {
		won, e := p.Store.Claim(ctx, c, b.JobID, r.Token, row)
		if e != nil {
			return uploadError()
		}
		if !won {
			return busy()
		}
	} else {
		token = r.Token
	}
	return p.stage(ctx, c, b, files, token)
}

func (p Ports) stage(ctx context.Context, c apix.Call, b Batch, files []clip, token string) output {
	for _, f := range files {
		if c.Err() != nil {
			return uploadError()
		}
		obj, e := p.Blobs.Stage(ctx, c, b.JobID, f.File, f.data)
		if e != nil || obj.Key == "" || obj.Generation <= 0 || obj.File != f.File {
			return detail(500, "Unable to stage sync file")
		}
		b.Objects = append(b.Objects, obj)
	}
	if c.Err() != nil {
		return uploadError()
	}
	if err := p.Store.Check(ctx, c); err != nil {
		return uploadError()
	}
	accepted, err := p.Processor.Admit(ctx, c, b)
	if err != nil {
		return workerError(err)
	}
	s := accepted.Status
	if accepted.ContentID != b.ContentID || (s.JobID != b.JobID && !SessionHandle(s.JobID)) ||
		(b.Repair != "" && s.JobID != b.Repair) || s.State == "" || s.Poll == nil {
		return workerError(ErrUnavailable)
	}
	s.Files, s.Lane = len(files), b.Lane
	done := fields{"job_id": s.JobID, "token": token + "-accepted", "state": s.State, "total_files": s.Files,
		"total_segments": s.Segments, "poll_after_ms": *s.Poll, "lane": s.Lane, "objects": b.Objects, "received_at": b.Received}
	won, err := p.Store.Claim(ctx, c, b.JobID, token, done)
	if err != nil || !won {
		return uploadError()
	}
	return start(s, false)
}

// A replay must not acknowledge a cancelled or privacy-blocked projection
// solely on the strength of a historical admission receipt.
func (p Ports) replay(ctx context.Context, c apix.Call, r receipt) output {
	s, found, err := p.Processor.Lookup(ctx, c, r.JobID, false)
	if err != nil {
		return workerError(err)
	}
	if !found {
		if SessionHandle(r.JobID) {
			return workerError(ErrUnavailable)
		}
		return start(r.status(), false)
	}
	if s.JobID != r.JobID || s.Poll == nil {
		return unavailable()
	}
	return start(s, false)
}

func (p Ports) earlyWait(ctx context.Context, c apix.Call, in apix.Input, b Batch, files []clip, intake UploadIntake) output {
	if intake != nil && b.Conversation != "" && len(in.Query("repair_job_id")) == 0 && memoEligible(files, b) {
		answer, err := intake.RecordMemo(ctx, c, b.Conversation)
		if err != nil {
			return workerError(err)
		}
		if answer.Wait != "" {
			return p.recordReply(ctx, c, b, answer, files, false)
		}
	}
	return output{}
}
