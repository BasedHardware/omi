package integrationstail

import (
	"context"
	"encoding/json"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Messaging owns entitlement, capacity, proof minting and complete link revocation.
type Messaging interface {
	Mint(context.Context, apix.Call, LinkRequest) (Proof, error)
	Unlink(context.Context, apix.Call, string) error
}

// Webhook authenticates the original bytes before admitting any provider work.
type Webhook interface {
	Verify(apix.Input, time.Time) *apix.Error
	Accept(context.Context, apix.Call, []byte) error
}

// LinkRequest identifies the desired provider challenge.
type LinkRequest struct {
	Channel  string `json:"channel"`
	Provider string `json:"provider"`
	Kind     string `json:"kind"`
}

// Proof is returned only to the authenticated owner.
type Proof struct {
	Proof   string    `json:"proof"`
	Kind    string    `json:"kind"`
	Expires time.Time `json:"expires_at"`
	Link    *string   `json:"deep_link"`
	Address *string   `json:"address"`
}

// Settings applies a partial update to the mirror and identity together.
type Settings interface {
	Patch(context.Context, apix.Call, string, map[string]bool) error
}

func linkRequest(in apix.Input) (LinkRequest, *apix.Error) {
	var r LinkRequest
	valid := regexp.MustCompile("^[a-z0-9_-]{1,80}$")
	if json.Unmarshal(in.Body, &r) != nil || !valid.MatchString(r.Channel) || !valid.MatchString(r.Provider) || r.Kind != "token" && r.Kind != "code" {
		return r, invalid()
	}
	return r, nil
}
func linkID(in apix.Input) (string, *apix.Error) {
	id := in.Path("link_id")
	if !regexp.MustCompile("^[a-f0-9]{64}$").MatchString(id) {
		return "", reject(404, "Link not found")
	}
	return id, nil
}

type patch struct {
	id     string
	fields map[string]bool
}

func settings(in apix.Input) (patch, *apix.Error) {
	var fields map[string]json.RawMessage
	r := patch{fields: map[string]bool{}}
	if json.Unmarshal(in.Body, &fields) != nil {
		return r, invalid()
	}
	for _, k := range []string{"visible_in_app", "voice_notes", "keep_private_memories_in_app", "insights"} {
		if v := fields[k]; v != nil && string(v) != "null" {
			var b bool
			if json.Unmarshal(v, &b) != nil {
				return r, invalid()
			}
			r.fields[k] = b
		}
	}
	if len(r.fields) == 0 {
		return r, invalid()
	}
	id, err := linkID(in)
	r.id = id
	return r, err
}
func (p Ports) patch(ctx context.Context, c apix.Call, r patch) (result, error) {
	return result{"status": "updated"}, p.Settings.Patch(ctx, c, r.id, r.fields)
}
func (p Ports) unlink(ctx context.Context, c apix.Call, id string) (result, error) {
	return result{"status": "unlinked"}, p.Messaging.Unlink(ctx, c, id)
}

type delivery struct {
	hook Webhook
	data []byte
}

func (p Ports) delivery(in apix.Input) (delivery, *apix.Error) {
	h := p.Hooks[in.Path("adapter_id")]
	if h == nil {
		return delivery{}, reject(404, "Adapter unavailable")
	}
	if len(in.Body) > 1000000 {
		return delivery{}, reject(413, "Webhook too large")
	}
	return delivery{h, in.Body}, nil
}
func (p Ports) verify(in apix.Input, now time.Time) (apix.Principal, *apix.Error) {
	d, err := p.delivery(in)
	if err != nil {
		return apix.Principal{}, err
	}
	return apix.Principal{Class: apix.AuthSignedToken}, d.hook.Verify(in, now)
}
func accept(ctx context.Context, c apix.Call, d delivery) (result, error) {
	if c.Principal().Class != apix.AuthSignedToken {
		return nil, reject(401, "Invalid webhook signature")
	}
	return result{"status": "accepted"}, d.hook.Accept(ctx, c, d.data)
}
func (p Ports) mint(ctx context.Context, c apix.Call, r LinkRequest) (Proof, error) {
	return p.Messaging.Mint(ctx, c, r)
}
func (p Ports) messageRoutes() []apix.Route {
	hook := route("POST", "/v1/messaging/webhooks/{adapter_id}", 1000000, apix.Typed(p.delivery, accept, func(v result) apix.Output { return apix.Output{Status: 202, Body: v} }))
	hook.Policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
	hook.Policy.Deletion = apix.GateNone
	hook.Policy.Surface = apix.SurfaceWebhook
	hook.Verify = p.verify
	routes := []apix.Route{
		limited(route("POST", "/v1/messaging/link-proofs", 8192, apix.Typed(linkRequest, p.mint, body[Proof])), "chat:send_message", 120, time.Hour, apix.OutageAllow),
		route("DELETE", "/v1/messaging/links/{link_id}", apix.BodyNone, apix.Typed(linkID, p.unlink, body[result])),
		route("PATCH", "/v1/messaging/links/{link_id}", 8192, apix.Typed(settings, p.patch, body[result])), hook,
	}
	for i := range routes {
		routes[i].Policy.DataDomain = apix.DomainChat
		if routes[i].Verify == nil {
			routes[i].Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
		}
	}
	return routes
}
