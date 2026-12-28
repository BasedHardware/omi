// Package speakerstail owns the remaining speaker HTTP routes.
package speakerstail

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Ports supplies the request services and recording rename switch.
type Ports struct {
	Speakers       Speakers
	RenameDisabled bool
}

// Speakers runs tenant-scoped speaker queries and mutations.
type Speakers interface {
	Cards
	Recordings
}

// Cards owns label decisions and prompt evidence.
type Cards interface {
	Reject(context.Context, apix.Call, Rejection) (Conversation, error)
	Matches(context.Context, apix.Call, string) ([]Match, error)
	Prompts(context.Context, apix.Call, bool) (PromptSet, error)
	Answer(context.Context, apix.Call, Answer) (AnswerResult, error)
	Clip(context.Context, apix.Call, Window) ([]byte, error)
	Restore(context.Context, apix.Call, Speaker) error
}

// Recordings owns profile preferences and recording-wide naming.
type Recordings interface {
	Settings(context.Context, apix.Call, Patch) (Settings, error)
	Transcript(context.Context, apix.Call, PickerQuery) (Transcript, error)
	Rename(context.Context, apix.Call, Edit) (Changes, error)
}

// Failure categories shared with the fenced adapter.
var (
	ErrWriteGate = errors.New("external write refused")
	ErrMarkers   = errors.New("conversation markers unavailable")
	ErrReceipt   = errors.New("invalid assignment receipt")
	ErrMissing   = errors.New("missing")
	ErrLocked    = errors.New("locked")
	ErrBusy      = errors.New("account gate busy")
	ErrStale     = errors.New("stale")
	ErrLimit     = errors.New("recording budget")
	ErrNoAudio   = errors.New("no audio")
	ErrMismatch  = errors.New("unverified speech")
)

func policy(effect apix.Effect, size int64) apix.Policy {
	return apix.Policy{Effect: effect, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: size, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations}
}

func promptPolicy(name string, budget int, size int64) apix.Policy {
	p := policy(apix.EffectMutation, size)
	p.RateLimit = apix.RateLimit{Name: "speaker_tag_prompts:" + name, Max: budget, Window: time.Hour, Subject: apix.SubjectUID, Outage: apix.OutageAllow}
	return p
}

// Mounted exposes owner voice preferences, ignored voice restoration, matches and the recording picker.
func Mounted(s Speakers) apix.Unit {
	p := Ports{Speakers: s}
	// Loading a person can reconcile pending learning jobs.
	matches := policy(apix.EffectMutation, apix.BodyNone)
	matches.BYOK = apix.BYOKValidate
	matches.AuthActivity = apix.AuthWithActivityHooks
	matches.DataDomain = apix.DomainUserProfile
	settings := matches
	settings.MaxBodyBytes = 1 << 20
	settings.JSONBody = true
	settings.Headers = []string{"Content-Type"}
	return apix.Unit{Name: "speakerstail", Reasons: []apix.Reason{"speaker_refused"}, Routes: []apix.Route{
		p.restoreRoute(),
		p.pickerRoute(),
		{Method: "PATCH", Pattern: "/v1/users/voice-profile-settings", Policy: settings, Handle: apix.Typed(patch, p.settings, jsonOut[Settings])},
		{Method: "GET", Pattern: "/v1/users/people/{person_id}/voice-matches", Policy: matches, Handle: apix.Typed(person, p.matches, jsonOut[Matches])},
	}}
}

// PickerQuery carries the client version used to decide history eligibility.
type PickerQuery struct{ ID, Platform, Version string }

func (p Ports) pickerRoute() apix.Route {
	read := policy(apix.EffectPureRead, apix.BodyNone)
	read.AuthActivity = apix.AuthWithActivityHooks
	read.BYOK = apix.BYOKValidate
	read.Headers = []string{"X-App-Platform", "X-App-Version"}
	return apix.Route{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/recording-speakers", Policy: read, Handle: apix.Typed(func(in apix.Input) (PickerQuery, *apix.Error) {
		q := PickerQuery{ID: in.Path("conversation_id")}
		if in.Header != nil {
			q.Platform = in.Header("X-App-Platform")
			q.Version = in.Header("X-App-Version")
		}
		return q, nil
	}, p.transcript, jsonOut[Transcript])}
}

func (p Ports) restoreRoute() apix.Route {
	write := policy(apix.EffectMutation, apix.BodyNone)
	write.BYOK = apix.BYOKValidate
	write.AuthActivity = apix.AuthWithActivityHooks
	return apix.Route{Method: "DELETE", Pattern: "/v1/speaker-tag-prompts/ignored-voices/{conversation_id}/{speaker_id}", Policy: write, Handle: apix.Typed(restoreInput, p.restore, func(struct{}) apix.Output { return apix.Output{Status: 204} })}
}

// Unit declares twelve routes without mounting them.
func Unit(p Ports) apix.Unit {
	read := policy(apix.EffectPureRead, apix.BodyNone)
	write := policy(apix.EffectMutation, 1<<20)
	matches := read
	matches.DataDomain = apix.DomainUserProfile
	pref := write
	pref.DataDomain = apix.DomainUserProfile
	return apix.Unit{Name: "speakerstail", Reasons: []apix.Reason{"speaker_refused"}, Routes: []apix.Route{
		{Method: "POST", Pattern: "/v1/conversations/{conversation_id}/speakers/{speaker_id}/reject", Policy: write, Handle: apix.Typed(reject, p.reject, jsonOut[Conversation])},
		{Method: "GET", Pattern: "/v1/users/people/{person_id}/voice-matches", Policy: matches, Handle: apix.Typed(person, p.matches, jsonOut[Matches])},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts", Policy: promptPolicy("list", 20, apix.BodyNone), Handle: apix.Typed(list, p.prompts, jsonOut[PromptSet])},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/answer", Policy: promptPolicy("answer", 60, 64<<10), Handle: apix.Typed(answer, p.answer, jsonOut[AnswerResult])},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts/clip", Policy: promptPolicy("clip", 60, apix.BodyNone), Handle: apix.Typed(window, p.clip, jsonOut[Audio])},
		p.restoreRoute(),
		{Method: "PATCH", Pattern: "/v1/users/voice-profile-settings", Policy: pref, Handle: apix.Typed(patch, p.settings, jsonOut[Settings])},
		p.pickerRoute(),
		{Method: "PATCH", Pattern: "/v1/conversations/{conversation_id}/recording-speakers", Policy: policy(apix.EffectMutation, 8<<20), Handle: apix.Typed(edit, p.rename, jsonOut[Changes])},
	}}
}

func jsonOut[T any](v T) apix.Output { return apix.Output{Body: v} }

func refusal(code int, detail any) *apix.Error {
	return &apix.Error{Status: code, Detail: detail, Reason: "speaker_refused"}
}

func mapped(err error, missing string) error {
	switch {
	case errors.Is(err, ErrMissing):
		return refusal(404, missing)
	case errors.Is(err, ErrLocked):
		return refusal(402, "A paid plan is required to access this conversation.")
	case errors.Is(err, ErrBusy):
		e := refusal(409, "account_gate_busy")
		if missing == "Person or conversation not found" {
			e.Status = 503
		}
		e.Header = map[string]string{"Retry-After": "2"}
		return e
	case errors.Is(err, ErrLimit):
		return refusal(413, "recording_speaker_limit_exceeded")
	}
	return err
}
