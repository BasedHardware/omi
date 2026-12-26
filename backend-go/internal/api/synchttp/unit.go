package synchttp

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	local      = "/v2/sync-local-files"
	sparse     = "/v2/capture-receipts/upload"
	audio      = "/v1/sync/audio/{conversation_id}/"
	manifest   = "/v2/sync-capture-manifest"
	captureEnd = "/v2/sync-capture-end"
	wait       = local + "/receipts/wait"
	release    = local + "/{job_id}/release-hold"
	poll       = local + "/{job_id}"
	jobs       = "/v2/sync-jobs/run"
	merge      = "/v2/audio-merge-jobs/run"
	census     = "/v2/batch-census/run"
	sweep      = "/v2/cap-hold-recovery/sweep"
	maxPart    = 200 << 20
)

type fields = map[string]any
type headers = map[string]string
type output = apix.Output

func reply(status int, body any) output {
	return output{Status: status, Body: body, Reason: "sync_response"}
}

func detail(status int, message string) output { return reply(status, fields{"detail": message}) }
func coded(status int, code, message string) output {
	return reply(status, fields{"code": code, "detail": message})
}

func invalid(loc, key, kind, msg string, input any) output {
	return reply(422, fields{"detail": []fields{{"loc": []string{loc, key}, "type": kind, "msg": msg, "input": input}}})
}

func missing(loc, key string) output { return invalid(loc, key, "missing", "Field required", nil) }

func query(in apix.Input, key string) string { v, _ := apix.QueryString(in, key); return v }

func uploadHeaders() []string {
	return strings.Fields("X-App-Platform X-Device-Id-Hash X-App-Version X-Request-ID X-Cloud-Trace-Context " +
		"X-Omi-Sync-Capture-Manifest X-Omi-Capture-Evidence X-Omi-Firmware-Version X-Omi-Device-Model " +
		"X-Omi-Conversation-Geolocation X-Omi-Wal-Retry X-Omi-Wal-Coverage X-Omi-Wal-Coverage-Recovery " +
		"X-Omi-Upload-Trace X-Omi-Upload-Provenance X-Omi-Upload-Measurement-Seal-Age-Ms X-Omi-Upload-Hold " +
		"X-Omi-Upload-Recovered X-Omi-Upload-Journal-Recovery X-Omi-Upload-Hold-Age-Ms X-Omi-Upload-Hold-Duration-Ms " +
		"X-Omi-Upload-Post-Release-Wait-Ms X-App-Build X-Omi-Upload-Wal-Seal-Age-Ms")
}

// Unit returns all sync.py routes without mounting them.
func Unit(p Ports) (apix.Unit, error) {
	if p.Store == nil || p.Cache == nil || p.Blobs == nil || p.Processor == nil || p.Aux == nil || p.Clock == nil || len(p.Secret) == 0 || p.ReceiptWait && p.Receipts == nil {
		return apix.Unit{}, errors.New("incomplete sync configuration")
	}
	u := apix.Unit{Name: "synchttp", Reasons: []apix.Reason{"sync_response"}}
	for _, r := range []struct{ method, path string }{
		{"POST", manifest}, {"PUT", local}, {"POST", captureEnd}, {"POST", audio + "precache"}, {"GET", audio + "urls"},
		{"GET", audio + "{audio_file_id}"}, {"POST", "/v1/sync-local-files"}, {"POST", sparse}, {"POST", local},
		{"POST", release}, {"GET", poll}, {"POST", wait}, {"POST", jobs}, {"POST", merge}, {"POST", sweep}, {"POST", census},
	} {
		policy := routePolicy(r.method, r.path)
		handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
			func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
				o := p.serve(ctx, c, in, r.method, r.path)
				if r.method == probeMethod {
					o = p.settleProbe(in, o)
				}
				return o, nil
			}, func(o output) output { return o })
		route := apix.Route{Method: r.method, Pattern: r.path, Policy: policy, Handle: handle}
		if r.method == "POST" && (r.path == local || r.path == sparse) {
			route.Refused = p.settle
		}
		u.Routes = append(u.Routes, route)
	}
	return u, nil
}

func routePolicy(method, path string) apix.Policy {
	p := apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, Surface: apix.SurfaceFirstPartyApp,
		DataDomain: apix.DomainSyncAudio, Effect: apix.EffectMutation, MaxBodyBytes: apix.BodyNone}
	switch path {
	case jobs, merge, census, sweep:
		p.Auth = []apix.AuthClass{apix.AuthInternalOIDC}
		p.Deletion = apix.GateNone
		p.Surface = apix.SurfaceInternalTask
		p.Timeout = apix.TimeoutSyncJob
		p.MaxBodyBytes = 1 << 20
		p.Headers = []string{"X-CloudTasks-TaskRetryCount"}
		if path == merge {
			p.Timeout = apix.TimeoutAudioMerge
		}
		if path == census {
			p.DataDomain = apix.DomainMetrics
			p.Effect = apix.EffectPureRead
		}
	case local, sparse, manifest, captureEnd:
		p.DataDomain = apix.DomainConversations
		p.MaxBodyBytes = 1 << 20
		p.Headers = append(uploadHeaders(), "Content-Type", "X-Omi-Shared-Receipt", "X-Omi-Wal-Receipt")
		if method == "POST" && (path == local || path == sparse) {
			p.MaxBodyBytes = maxPart + (64 << 10)
		}
	case poll, wait, release:
		p.DataDomain = apix.DomainConversations
		p.Headers = []string{"X-Omi-Custody-Repair-Protocol", "X-App-Version"}
		if path == wait {
			p.MaxBodyBytes = 1 << 20
			// Only the per-account poll counter changes: a derived cache. The unit charges it
			// after the receipt_long_poll check (Cache.Poll), so the shell does not.
			p.Effect = apix.EffectReadWithCache
		}
		if path != release {
			// Python charges admit_sync_job_poll in the handler; so does this package.
			p.RateLimit = pollLimit()
		}
	case "/v1/sync-local-files":
		p.Deprecated = true
		p.Effect = apix.EffectPureRead
	default:
		p.Headers = []string{"Range"}
	}
	return p
}

func (p Ports) serve(ctx context.Context, c apix.Call, in apix.Input, method, path string) output {
	switch path {
	case "/v1/sync-local-files":
		o := coded(410, "sync_v1_retired", "Use /v2/sync-local-files; local audio was not consumed")
		o.Header = headers{"Deprecation": "true", "Link": `</v2/sync-local-files>; rel="successor-version"`}
		return o
	case local, sparse, manifest:
		if method == "PUT" || path == manifest {
			return p.probe(ctx, c, in, method)
		}
		return p.upload(ctx, c, in, path == sparse)
	case captureEnd:
		return p.end(ctx, c, in)
	case poll, release, wait:
		return p.status(ctx, c, in, path)
	case jobs, merge, sweep, census:
		return p.task(ctx, c, in, path)
	default:
		return p.play(ctx, c, in, path)
	}
}

func internalFailure() (output, error) {
	return output{}, &apix.Error{Status: 500, Raw: []byte("Internal Server Error"), Header: headers{"Content-Type": "text/plain; charset=utf-8"}, Reason: "sync_response"}
}
