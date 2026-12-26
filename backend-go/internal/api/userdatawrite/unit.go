// Package userdatawrite declares evidence ingestion and conversation action cleanup.
package userdatawrite

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document contains only decoded, allowlisted input or a public response.
type Document = map[string]any

// Command describes one authenticated mutation. The owner always comes from Call.
type Command struct {
	Op, ID                          string
	Platform, Agent, Build, Version string
	Fields                          Document
	Items                           []Document
}

// Store commits a complete mutation under the caller's deletion fence.
type Store interface {
	Write(context.Context, apix.Call, Command) (Document, error)
}

// Refusal reports a domain failure without exposing storage errors.
func Refusal(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: "userdata_refused", Detail: detail}
}

type definition struct {
	method, path, op, bucket string
	limit                    int
	body                     bool
}

func (d definition) policy() apix.Policy {
	p := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories}
	if d.body {
		p.MaxBodyBytes = 4 << 20
	}
	if d.limit > 0 {
		p.RateLimit = apix.RateLimit{Name: d.bucket, Subject: apix.SubjectUID, Max: d.limit, Window: time.Hour, Outage: apix.OutageAllow}
	} else {
		p.DataDomain = apix.DomainActionItems
	}
	return p
}

// Unit retains the separate conversation action-item mutation.
func Unit(s Store) apix.Unit {
	d := definition{"DELETE", "/v1/conversations/{conversation_id}/action-items", "actions", "", 0, false}
	return apix.Unit{Name: "userdatawrite", Reasons: []apix.Reason{"userdata_refused"}, Routes: []apix.Route{
		{Method: d.method, Pattern: d.path, Policy: d.policy(), Handle: handler(s, d.op)},
	}}
}

func handler(s Store, op string) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		c := Command{Op: op, Fields: Document{}}
		if op == "import" {
			var bad *apix.Error
			c, bad = importBody(c, in.Body)
			if in.Header != nil {
				c.Platform, c.Agent = in.Header("X-App-Platform"), in.Header("User-Agent")
				c.Build, c.Version = in.Header("X-App-Build"), in.Header("X-App-Version")
			}
			if bad != nil {
				return apix.Output{}, bad
			}
		} else {
			c.ID = in.Path("conversation_id")
		}
		body, err := s.Write(ctx, call, c)
		return apix.Output{Body: body}, err
	}
}
