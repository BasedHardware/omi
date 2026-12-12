// Package speakerstail owns the remaining speaker and journal HTTP routes.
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
	Journal        Journal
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
	Transcript(context.Context, apix.Call, string) (Transcript, error)
	Rename(context.Context, apix.Call, Edit) (Changes, error)
}

// Failure categories shared with the fenced adapter.
var (
	ErrMissing  = errors.New("missing")
	ErrLocked   = errors.New("locked")
	ErrBusy     = errors.New("account gate busy")
	ErrStale    = errors.New("stale")
	ErrLimit    = errors.New("recording budget")
	ErrNoAudio  = errors.New("no audio")
	ErrMismatch = errors.New("unverified speech")
)

func policy(effect apix.Effect, size int64) apix.Policy {
	return apix.Policy{Effect: effect, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: size, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations}
}

func promptPolicy(name string, budget int, size int64) apix.Policy {
	p := policy(apix.EffectMutation, size)
	p.RateLimit = apix.RateLimit{Name: "speaker_tag_prompts:" + name, Max: budget, Window: time.Hour, Subject: apix.SubjectUID, Outage: apix.OutageAllow}
	return p
}

// Unit declares twelve routes without mounting them.
func Unit(p Ports) apix.Unit {
	read := policy(apix.EffectPureRead, apix.BodyNone)
	write := policy(apix.EffectMutation, 1<<20)
	matches := read
	matches.DataDomain = apix.DomainUserProfile
	pref := write
	pref.DataDomain = apix.DomainUserProfile
	return apix.Unit{Name: "speakerstail", Reasons: []apix.Reason{"speaker_refused", "journal_refused"}, Routes: []apix.Route{
		{Method: "POST", Pattern: "/v1/conversations/{conversation_id}/speakers/{speaker_id}/reject", Policy: write, Handle: apix.Typed(reject, p.reject, jsonOut[Conversation])},
		{Method: "GET", Pattern: "/v1/users/people/{person_id}/voice-matches", Policy: matches, Handle: apix.Typed(person, p.matches, jsonOut[Matches])},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts", Policy: promptPolicy("list", 20, apix.BodyNone), Handle: apix.Typed(list, p.prompts, jsonOut[PromptSet])},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/answer", Policy: promptPolicy("answer", 60, 64<<10), Handle: apix.Typed(answer, p.answer, jsonOut[AnswerResult])},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts/clip", Policy: promptPolicy("clip", 60, apix.BodyNone), Handle: apix.Typed(window, p.clip, jsonOut[Audio])},
		{Method: "DELETE", Pattern: "/v1/speaker-tag-prompts/ignored-voices/{conversation_id}/{speaker_id}", Policy: policy(apix.EffectMutation, apix.BodyNone), Handle: apix.Typed(speaker, p.restore, func(struct{}) apix.Output { return apix.Output{Status: 204} })},
		{Method: "PATCH", Pattern: "/v1/users/voice-profile-settings", Policy: pref, Handle: apix.Typed(patch, p.settings, jsonOut[Settings])},
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/recording-speakers", Policy: read, Handle: apix.Typed(conversation, p.transcript, jsonOut[Transcript])},
		{Method: "PATCH", Pattern: "/v1/conversations/{conversation_id}/recording-speakers", Policy: policy(apix.EffectMutation, 8<<20), Handle: apix.Typed(edit, p.rename, jsonOut[Changes])},
		{Method: "GET", Pattern: "/v1/pendant-journal/capabilities", Policy: journalPolicy(apix.EffectPureRead, apix.BodyNone), Handle: apix.Typed(discover, p.capability, jsonOut[Capability])},
		{Method: "POST", Pattern: "/v1/pendant-journal/epochs", Policy: journalPolicy(apix.EffectMutation, 4096), Handle: apix.Typed(register, p.capability, jsonOut[Capability])},
		{Method: "POST", Pattern: "/v1/pendant-journal", Policy: journalPolicy(apix.EffectMutation, MaxEnvelope+1), Handle: p.upload},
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
