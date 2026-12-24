package synchttp

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The degraded answers Ports.Fallback counts (Python record_fallback reasons).
const (
	FallbackTransport = "transport"
	FallbackLimiter   = "limiter"
)

func (p Ports) degraded(reason string) {
	if p.Fallback != nil {
		p.Fallback(reason)
	}
}

func (p Ports) throttle(ctx context.Context, c apix.Call, message string, header bool) output {
	ok, err := p.Cache.Poll(ctx, c)
	if err != nil {
		p.degraded(FallbackLimiter)
	}
	if err != nil || ok {
		return output{}
	}
	o := detail(429, message)
	if header {
		o.Header = headers{"Retry-After": "20"}
	}
	return o
}

func (p Ports) lookup(ctx context.Context, c apix.Call, q Probe) output {
	if o := p.throttle(ctx, c, "Receipt lookup throttled", true); o.Status != 0 {
		return o
	}
	for _, f := range q.Files {
		if strings.Contains(f.Name, "/") {
			return detail(422, "Invalid receipt lookup")
		}
	}
	id := "bp_" + p.identity(c.Tenant(), q.Files)
	s, found, err := p.readStatus(ctx, c, id, true, true)
	if err != nil {
		return workerError(err)
	}
	if !found || s.Reason == "batch_artifact_missing" || !slices.Contains([]string{"queued", "processing", "completed"}, s.State) {
		return reply(204, nil)
	}
	return start(s, true)
}

const heldPollMS = 300000

func held(reason string) bool {
	return slices.Contains([]string{"allowance_held", "batch_unit_held", "batch_artifact_missing", "source_alignment_pending", "capture_deletion_pending"}, reason)
}

func (p Ports) current(ctx context.Context, c apix.Call, id string, repair bool) (Status, bool, error) {
	return p.readStatus(ctx, c, id, repair, false)
}

func (p Ports) readStatus(ctx context.Context, c apix.Call, id string, repair, byContent bool) (Status, bool, error) {
	s, found, err := p.Processor.Lookup(ctx, c, id, repair)
	if err != nil {
		return Status{}, false, err
	}
	if !found && strings.HasPrefix(id, "bp_") && !SessionHandle(id) {
		var r receipt
		found, err = p.Store.Load(ctx, c, "sync_http_jobs", id, &r)
		if err != nil || !found || r.State == "staging" {
			return Status{}, false, err
		}
		if SessionHandle(r.JobID) {
			// Only a content lookup may follow a lease to a public handle.
			// Direct status and wait requests must name the exact job.
			if !byContent {
				return Status{}, false, nil
			}
			return p.current(ctx, c, r.JobID, true)
		}
		s = r.status()
	}
	if s.Lane == "" {
		s.Lane = "fresh"
	}
	if s.Reason == "allowance_held" {
		// The next billing period does not guarantee release of parked audio.
		s.Retry = nil
		// Only an existing receipt can carry result.held_audio.
		if s.Result != nil {
			result := *s.Result
			result.Held = new(true)
			s.Result = &result
		}
	}
	if s.State == "processing" && held(s.Reason) || s.State == "queued" && s.Reason == "allowance_held" {
		s.Poll = new(heldPollMS)
	}
	return s, found && s.JobID == id, err
}

func unavailable() output {
	return retryAfter(detail(503, "Sync recovery finalization is retrying; local audio remains available."), 10)
}

func (p Ports) status(ctx context.Context, c apix.Call, in apix.Input, path string) output {
	if path == wait {
		return p.wait(ctx, c, in)
	}
	if len(in.Query("surface_open")) > 0 && path == poll {
		if _, issues := apix.QueryBool(in, "surface_open"); issues != nil {
			return reply(422, fields{"detail": apix.Invalid(issues...).Detail})
		}
	}
	if o := p.throttle(ctx, c, "Sync job polling too frequent; retry later", path == poll); o.Status != 0 {
		return o
	}
	id := in.Path("job_id")
	if path == release {
		if !strings.HasPrefix(id, "bp_") || len(id) > 128 || strings.Contains(id, "/") {
			return detail(404, "Sync job not found")
		}
		if err := p.Processor.Release(ctx, c, id); err != nil {
			return workerError(err)
		}
		return reply(200, fields{"accepted": true})
	}
	s, found, err := p.current(ctx, c, id, in.Header("X-Omi-Custody-Repair-Protocol") == "1")
	if err != nil {
		return workerError(err)
	}
	if !found {
		return detail(404, "Sync job not found or expired")
	}
	return reply(200, s)
}

func backstop(version string) bool {
	if !matches(`^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(\+[0-9]{1,12})?$`, version) {
		return false
	}
	var a, b, d int
	_, err := fmt.Sscanf(version, "%d.%d.%d", &a, &b, &d)
	return err == nil && (a > 1 || a == 1 && (b > 0 || d >= 601))
}

// ReceiptLongPoll is the flag-store rule that opens receipts/wait for an account.
const ReceiptLongPoll = "receipt_long_poll"

func (p Ports) wait(ctx context.Context, c apix.Call, in apix.Input) output {
	requested, polls, o := waitFields(in.Body)
	if o.Status != 0 {
		return o
	}
	if !p.ReceiptWait || p.Gate != nil && !p.Gate.Enabled(ctx, c, ReceiptLongPoll) {
		return detail(404, "Not Found")
	}
	if o := p.throttle(ctx, c, "Receipt requests too frequent", true); o.Status != 0 {
		return o
	}
	slices.Sort(requested)
	ids := slices.Compact(requested)
	return p.collect(ctx, c, ids, !polls && !backstop(in.Header("X-App-Version")))
}

func (p Ports) collect(ctx context.Context, c apix.Call, ids []string, all bool) output {
	ready, err := p.Receipts.Wait(ctx, c, ids)
	if errors.Is(err, ErrTransportDown) {
		p.degraded(FallbackTransport)
		return p.receipts(ctx, c, []Status{}, ids)
	}
	if err != nil {
		return detail(503, "Receipt waiter unavailable")
	}
	results := []Status{}
	fallback := []string{}

	for _, id := range ids {
		if slices.Contains(ready, id) {
			s, found, e := p.current(ctx, c, id, false)
			if e == nil && found && !held(s.Reason) && slices.Contains([]string{"completed", "failed", "partial_failure"}, s.State) {
				results = append(results, s)
				continue
			}
		} else if !all {
			continue
		}
		fallback = append(fallback, id)
	}
	return p.receipts(ctx, c, results, fallback)
}
