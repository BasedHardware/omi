package synchttp

import (
	"context"
	"errors"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// StatusPollName is the focused unit that serves GET /v2/sync-local-files/{job_id}.
const StatusPollName = "synchttp-status-poll"

// ErrInvalidStatus is a legacy job that fails Python response validation.
var ErrInvalidStatus = errors.New("sync: invalid stored status")

// pollLimit is Python's admit_sync_job_poll: rl:sync_job_poll:{uid}, 40 per 20 s, shared with
// release-hold and receipts/wait, failing open. The unit charges it through Cache.Poll.
func pollLimit() apix.RateLimit {
	return apix.RateLimit{Name: "sync_job_poll", Subject: apix.SubjectCustom, Max: 40, Window: 20 * time.Second, Outage: apix.OutageAllow}
}

// SessionHandle reports whether id is a well-formed Go Batch session handle,
// bp_go_<64 lowercase hex> (Python go_session.is_handle).
func SessionHandle(id string) bool {
	if len(id) != len("bp_go_")+64 || id[:len("bp_go_")] != "bp_go_" {
		return false
	}
	for _, r := range id[len("bp_go_"):] {
		if (r < '0' || r > '9') && (r < 'a' || r > 'f') {
			return false
		}
	}
	return true
}

// StatusPollUnit charges the shared counter once, after query validation.
func StatusPollUnit(p Ports) (apix.Unit, error) {
	if p.Cache == nil || p.Processor == nil || p.StatusReadBudget > 0 && p.Clock == nil {
		return apix.Unit{}, errors.New("incomplete status poll configuration")
	}
	return statusPoll(p), nil
}

// StatusPollDeclaration declares the route without dependencies or handlers.
func StatusPollDeclaration() apix.Unit {
	u := statusPoll(Ports{})
	u.Routes[0].Handle = nil
	return u
}

func statusPoll(p Ports) apix.Unit {
	policy := routePolicy("GET", poll)
	// Only the per-account poll counter changes: a derived cache.
	policy.Effect = apix.EffectReadWithCache
	timeout := apix.DefaultTimeouts()[policy.Timeout]
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			return p.sessionPoll(ctx, c, in, timeout), nil
		},
		func(o output) output { return o })
	return apix.Unit{Name: StatusPollName, Reasons: []apix.Reason{"sync_response"},
		Routes: []apix.Route{{Method: "GET", Pattern: poll, Policy: policy, Handle: handle}}}
}

func (p Ports) sessionPoll(ctx context.Context, c apix.Call, in apix.Input, timeout time.Duration) output {
	var deadline time.Time
	if p.StatusReadBudget > 0 {
		// apid arms the default route timeout before authentication. Python
		// charges that elapsed time to its shorter poll budget too.
		now := p.Clock.Now()
		start := now
		if end, ok := ctx.Deadline(); ok {
			start = end.Add(-timeout)
		}
		deadline = start.Add(p.StatusReadBudget)
		if !now.Before(deadline) {
			return retryAfter(reply(503, fields{"detail": fields{"code": "auth_deadline_exceeded", "retryable": true}}), 1)
		}
	}
	id := in.Path("job_id")
	if len(in.Query("surface_open")) > 0 {
		if _, issues := apix.QueryBool(in, "surface_open"); issues != nil {
			return reply(422, fields{"detail": apix.Invalid(issues...).Detail})
		}
	}
	o := p.throttle(ctx, c, "Sync job polling too frequent; retry later", true)
	if p.Polled != nil {
		p.Polled(o.Status == 429)
	}
	if o.Status != 0 {
		return o
	}
	return p.readJob(ctx, c, in, id, deadline)
}

func (p Ports) readJob(ctx context.Context, c apix.Call, in apix.Input, id string, deadline time.Time) output {
	batch := strings.HasPrefix(id, "bp_")
	if batch && (utf8.RuneCountInString(id) > 128 || strings.Contains(id, "/")) {
		return detail(404, "Sync job not found")
	}
	bounded := !deadline.IsZero() && batch && !strings.HasPrefix(id, "bp_go_")
	if bounded {
		var cancel context.CancelFunc
		ctx, cancel = context.WithDeadline(ctx, deadline)
		defer cancel()
	}
	s, found, err := p.Processor.Lookup(ctx, c, id, in.Header("X-Omi-Custody-Repair-Protocol") == "1")
	switch {
	case bounded && errors.Is(ctx.Err(), context.DeadlineExceeded):
		return pollReply(Status{JobID: id, State: "processing", Lane: "fresh", Poll: new(3000)})
	case errors.Is(err, ErrSyncDisabled), errors.Is(err, ErrPrivacyBlocked), errors.Is(err, ErrWrongOwner):
		return workerError(err)
	case errors.Is(err, ErrInvalidStatus):
		return output{Status: 500, Raw: []byte("Internal Server Error"), Header: headers{"Content-Type": "text/plain; charset=utf-8"}, Reason: "sync_response"}
	case err != nil:
		return unavailable()
	case !found && !batch:
		return detail(404, "Sync job not found or expired")
	case !found:
		return detail(404, "Sync job not found")
	}
	if !SessionHandle(id) {
		if batch && s.Reason == "batch_artifact_missing" && in.Header("X-Omi-Custody-Repair-Protocol") != "1" {
			s.State = "processing"
		}
		if s.State == "processing" && held(s.Reason) && s.Reason != "allowance_held" {
			s.Poll = new(heldPollMS)
		}
	}
	// SyncJobStatus omits the worker speech duration on the public GET.
	s.SpeechSeconds = nil
	return pollReply(s)
}

func pollReply(s Status) output {
	if s.EmptyReason || s.EmptyError {
		optional := func(v string, empty bool) *string {
			if empty || v != "" {
				return &v
			}
			return nil
		}
		return reply(200, struct {
			Status
			Reason *string `json:"reason_code,omitempty"`
			Error  *string `json:"error,omitempty"`
		}{s, optional(s.Reason, s.EmptyReason), optional(s.Error, s.EmptyError)})
	}
	return reply(200, s)
}
