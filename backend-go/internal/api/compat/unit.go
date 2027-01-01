// Package compat serves released clients of retired APIs. No episode or journal data is stored.
package compat

import (
	"context"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Episodes records the marker and bounded migration metric before parameter validation.
type Episodes interface {
	EpisodeCall(context.Context, apix.Call, string, string, string)
}

type object = map[string]any

const list = "/v1/episodes"
const byID = list + "/{episode_id}"
const wrap = byID + "/wrap-up"
const speaker = byID + "/assign-speaker"

// Unit keeps the public redirect independent of authenticated compatibility traffic.
func Unit(p Episodes, limiter apix.Limiter) apix.Unit {
	read := apix.FirstPartyReadPolicy(apix.DomainConversations, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	read.Headers = []string{"X-Omi-App-Channel", "X-App-Build"}
	read.Effect = apix.EffectReadWithCache
	read.AuthActivity = apix.AuthWithActivityHooks
	write := read
	write.Effect = apix.EffectMutation
	write.MaxBodyBytes = 1 << 20
	write.JSONBody = true
	post := write
	post.RateLimit = apix.RateLimit{Name: "episodes:write", Subject: apix.SubjectUID, InHandler: true, Max: 60, Window: time.Hour, Outage: apix.OutageAllow}
	journal := apix.Policy{
		Deprecated: true, AuthActivity: apix.AuthWithActivityHooks, Auth: read.Auth,
		Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault, Surface: apix.SurfaceFirstPartyApp,
		DataDomain: apix.DomainSyncAudio, Effect: apix.EffectMutation, MaxBodyBytes: apix.BodyNone,
		RateLimit: apix.RateLimit{Name: "pendant_journal:v1", Subject: apix.SubjectUID, InHandler: true, Max: 240, Window: time.Minute, Outage: apix.OutageRefuse}}
	public := apix.Policy{
		Deprecated: true, Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone,
		Timeout: apix.TimeoutDefault, Surface: apix.SurfaceOAuth, DataDomain: apix.DomainUserProfile,
		Effect: apix.EffectPureRead, MaxBodyBytes: apix.BodyNone, RateLimit: apix.NoRateLimit(),
	}
	probe := journalHandler(limiter, journal.RateLimit)
	dismiss := post
	dismiss.MaxBodyBytes = apix.BodyNone
	dismiss.JSONBody = false
	return apix.Unit{Name: "compat", Reasons: []apix.Reason{"retired", "journal_capacity", "journal_unavailable"}, Routes: []apix.Route{
		episode(p, limiter, "GET", list, read),
		episode(p, limiter, "GET", list+"/live", read),
		episode(p, limiter, "GET", list+"/by-conversation/{conversation_id}", read),
		episode(p, limiter, "GET", byID, read),
		episode(p, limiter, "POST", wrap, post),
		episode(p, limiter, "POST", byID+"/items/{item_id}/dismiss", dismiss),
		episode(p, limiter, "PATCH", speaker, write),
		{Method: "GET", Pattern: "/v1/pendant-journal/capabilities", Policy: journal, Handle: probe},
		{Method: "POST", Pattern: "/v1/pendant-journal/epochs", Policy: journal, Handle: probe},
		{Method: "GET", Pattern: "/r/{code}", Policy: public, Handle: redirect},
	}}
}

func redirect(context.Context, apix.Call, apix.Input) (apix.Output, error) {
	return apix.Output{Status: 302, Header: map[string]string{"Location": "https://app.omi.me/login"}}, nil
}

func journalHandler(l apix.Limiter, limit apix.RateLimit) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
		count, err := l.Take(ctx, limit, c.Tenant())
		if err != nil {
			return apix.Output{}, &apix.Error{Status: 503, Detail: "journal_unavailable", Reason: "journal_unavailable"}
		}
		// Python calls check_rate_limit directly, so no global rate boost applies.
		if count.Current > int64(limit.Max) {
			return apix.Output{}, &apix.Error{Status: 429, Detail: "journal_capacity", Reason: "journal_capacity", Header: map[string]string{"Retry-After": strconv.FormatInt(max(0, count.TTLSeconds), 10)}}
		}
		return apix.Output{}, &apix.Error{Status: 403, Detail: "journal_unavailable", Reason: "retired"}
	}
}

func episode(p Episodes, limiter apix.Limiter, method, path string, policy apix.Policy) apix.Route {
	return apix.Route{Method: method, Pattern: path, Policy: policy, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		channel := strings.ToLower(strings.TrimSpace(in.Header("X-Omi-App-Channel")))
		if channel != "beta" && channel != "store" {
			channel = "unknown"
		}
		p.EpisodeCall(ctx, c, path, channel, in.Header("X-App-Build"))
		// The router dependency runs before the endpoint's write limiter.
		if policy.RateLimit.InHandler {
			count, err := limiter.Take(ctx, policy.RateLimit, c.Tenant())
			if err == nil && !count.Shadow && count.Current > count.Max {
				retry := strconv.FormatInt(max(0, count.TTLSeconds), 10)
				return apix.Output{}, &apix.Error{Status: 429, Reason: apix.ReasonRateLimited, Detail: "Rate limit exceeded. Try again in " + retry + "s.", Header: map[string]string{"Retry-After": retry, "X-RateLimit-Remaining": "0", "X-RateLimit-Limit": strconv.FormatInt(count.Max, 10)}}
			}
		}
		switch path {
		case list:
			if issues := listIssues(in); len(issues) > 0 {
				return apix.Output{}, apix.Invalid(issues...)
			}
			return apix.Output{Body: object{"enabled": false, "episodes": []any{}, "next_cursor": nil}}, nil
		case list + "/live", list + "/by-conversation/{conversation_id}":
			return apix.Output{Body: object{"enabled": false, "episode": nil}}, nil
		case wrap, speaker:
			if issues := bodyIssues(in.Body, path == speaker); len(issues) > 0 {
				return apix.Output{}, apix.Invalid(issues...)
			}
		}
		return apix.Output{}, &apix.Error{Status: 404, Detail: "Episodes are not available", Reason: "retired"}
	}}
}
