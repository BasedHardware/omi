package voiceproxy

import (
	"context"
	_ "embed"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

//go:embed guide.md
var guide string

// LeadAgent resolves the caller's current supported agent.
type LeadAgent interface {
	LeadAgentID(context.Context, apix.Call) (*string, error)
}

// Inbox exposes the public setup document and the owner's selection.
func Inbox(store LeadAgent) apix.Unit {
	public := apix.Policy{
		Effect: apix.EffectPureRead, Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceMCP, DataDomain: apix.DomainChat,
	}
	return apix.Unit{Name: "voice-inbox", Reasons: []apix.Reason{VoiceStoreUnavailable}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/mcp/voice-inbox/guide", Policy: public,
			Handle: func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
				return apix.Output{Raw: []byte(guide), Header: map[string]string{"Content-Type": "text/markdown; charset=utf-8"}}, nil
			}},
		{Method: "GET", Pattern: "/v1/users/lead-agent", Policy: voicePolicy(),
			Handle: apix.Typed(nothing, func(ctx context.Context, call apix.Call, _ empty) (map[string]*string, error) {
				id, err := store.LeadAgentID(ctx, call)
				return map[string]*string{"lead_agent_key_id": id}, err
			}, jsonOutput)},
	}}
}
