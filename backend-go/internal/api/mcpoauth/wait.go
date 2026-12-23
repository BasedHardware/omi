package mcpoauth

import (
	"context"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// WaitPath is the API-key-only voice notification endpoint.
const WaitPath = "/v1/mcp/chat/wait"

// VoiceWait waits on the admitted owner's leased stream. Recheck repeats
// credential, owner, scope and deletion checks without a second limiter charge.
type VoiceWait interface {
	Wait(context.Context, apix.Call, string, time.Duration) (string, []string, error)
	Recheck(context.Context, apix.Call) *apix.Error
}

// HostedReads serves only the audited read tools, transport probes and voice wait.
func HostedReads(voice VoiceWait, product HostedProduct, issuer string, fallback bool) apix.Unit {
	var r routes
	r.hostedRPC(product, issuer, fallback)
	for _, path := range []string{"/v1/mcp", "/v1/mcp/sse"} {
		r.stateless(path)
	}
	r.add("GET", WaitPath, []apix.AuthClass{apix.AuthMCPKey}, apix.SurfaceMCP, apix.DomainChat, apix.EffectReadWithCache, waitHandler(voice))
	policy := &r[len(r)-1].Policy
	policy.RateLimit = apix.RateLimit{Name: "mcp:read", Subject: apix.SubjectAppKey, Max: 300, Window: time.Hour, Outage: apix.OutageRefuse}
	policy.Timeout = apix.TimeoutStream
	return apix.Unit{Name: "mcp-hosted", Reasons: Reasons(), Routes: r}
}

const cursorPattern = "^[0-9]{1,19}-[0-9]{1,19}$"

var voiceCursor = regexp.MustCompile(cursorPattern)

func waitArgs(in apix.Input) (string, time.Duration, *apix.Error) {
	after, seconds := "0-1", 20
	var issues []apix.Issue
	if vs := in.Query("after"); len(vs) > 0 {
		after = last(vs)
		if !voiceCursor.MatchString(after) {
			issues = append(issues, apix.Issue{Type: "string_pattern_mismatch", Loc: []any{"query", "after"}, Input: after, Msg: "String should match pattern '" + cursorPattern + "'", Context: object{"pattern": cursorPattern}})
		}
	}
	if vs := in.Query("wait_seconds"); len(vs) > 0 {
		raw := last(vs)
		n, err := strconv.Atoi(strings.TrimSpace(raw))
		issue := apix.Issue{Loc: []any{"query", "wait_seconds"}, Input: raw}
		switch {
		case err != nil:
			issue.Type, issue.Msg = "int_parsing", "Input should be a valid integer"
		case n < 1:
			issue.Type, issue.Msg, issue.Context = "greater_than_equal", "Input should be greater than or equal to 1", object{"ge": 1}
		case n > 50:
			issue.Type, issue.Msg, issue.Context = "less_than_equal", "Input should be less than or equal to 50", object{"le": 50}
		default:
			seconds = n
		}
		if issue.Type != "" {
			issues = append(issues, issue)
		}
	}
	if len(issues) > 0 {
		return "", 0, apix.Invalid(issues...)
	}
	return after, time.Duration(seconds) * time.Second, nil
}

func waitHandler(voice VoiceWait) handler {
	return func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
		after, d, bad := waitArgs(in)
		if bad != nil {
			return output{}, bad
		}
		cursor, ids, err := voice.Wait(ctx, c, after, d)
		if err != nil {
			return output{}, &apix.Error{Status: 503, Detail: "Voice wake temporarily unavailable", Reason: rejected, Header: map[string]string{"Retry-After": "5"}}
		}
		if len(ids) > 0 {
			if refused := voice.Recheck(ctx, c); refused != nil {
				return output{}, refused
			}
		}
		if ids == nil {
			ids = []string{}
		}
		return output{Header: map[string]string{"Cache-Control": "private, no-store"}, Body: object{"cursor": cursor, "message_ids": ids}}, nil
	}
}
