package synchttp

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// StatusPollName is the focused unit that serves GET /v2/sync-local-files/{job_id} for Go
// Batch session handles only.
const StatusPollName = "synchttp-status-poll"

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

// StatusPollUnit serves the status poll for well-formed bp_go_ handles, read-only: the
// session status through Processor.Lookup and the per-account poll counter through
// Cache.Poll. It reads no Firestore. Any other id is a misrouted poll and gets the retrying
// 503, never a 404 the phone would take as durable. Polled, when set, counts each validated
// poll and whether it was throttled.
func StatusPollUnit(p Ports) (apix.Unit, error) {
	if p.Cache == nil || p.Processor == nil {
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
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			return p.sessionPoll(ctx, c, in), nil
		},
		func(o output) output { return o })
	return apix.Unit{Name: StatusPollName, Reasons: []apix.Reason{"sync_response"},
		Routes: []apix.Route{{Method: "GET", Pattern: poll, Policy: policy, Handle: handle}}}
}

// sessionPoll is Python's get_sync_job_status for a bp_go_ handle
// (routers/sync.py get_sync_job_status, utils/sync/go_batch_status.py read_go_sync_job_status):
// workerd's session status unchanged, 404 only when the session is absent or erased, and
// the retrying 503 for any read failure.
func (p Ports) sessionPoll(ctx context.Context, c apix.Call, in apix.Input) output {
	// A misrouted poll reads nothing and is retried, never answered with a durable 404.
	id := in.Path("job_id")
	if !SessionHandle(id) {
		return unavailable()
	}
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
	s, found, err := p.Processor.Lookup(ctx, c, id, false)
	switch {
	case err != nil:
		return unavailable()
	case !found:
		return detail(404, "Sync job not found")
	}
	return reply(200, s)
}
