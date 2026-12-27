package integrationstail

import (
	"bytes"
	"context"
	"encoding/json"
	"regexp"
	"time"
	"unicode/utf8"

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

const channelPattern = "^[a-z0-9_-]+$"

func linkRequest(in apix.Input) (LinkRequest, *apix.Error) {
	var r LinkRequest
	fields, err := linkBody(in)
	if err != nil {
		return r, err
	}
	channelID := regexp.MustCompile(channelPattern)
	var issues []apix.Issue
	for _, field := range []struct {
		name string
		dest *string
	}{{"channel", &r.Channel}, {"provider", &r.Provider}, {"kind", &r.Kind}} {
		k := field.name
		value, found := fields[k]
		v, ok := value.(string)
		issue := apix.Issue{Loc: []any{"body", k}, Input: value}
		switch {
		case !found:
			issue.Type, issue.Msg, issue.Input = "missing", "Field required", fields
		case k == "kind" && v != "token" && v != "code":
			issue.Type, issue.Msg, issue.Context = "literal_error", "Input should be 'token' or 'code'", map[string]any{"expected": "'token' or 'code'"}
		case !ok:
			issue.Type, issue.Msg = "string_type", "Input should be a valid string"
		case v == "":
			issue.Type, issue.Msg, issue.Context = "string_too_short", "String should have at least 1 character", map[string]any{"min_length": 1}
		case utf8.RuneCountInString(v) > 80:
			issue.Type, issue.Msg, issue.Context = "string_too_long", "String should have at most 80 characters", map[string]any{"max_length": 80}
		case !channelID.MatchString(v):
			issue.Type, issue.Msg, issue.Context = "string_pattern_mismatch", "String should match pattern '"+channelPattern+"'", map[string]any{"pattern": channelPattern}
		default:
			*field.dest = v
			continue
		}
		issues = append(issues, issue)
	}
	if len(issues) > 0 {
		return r, apix.Invalid(issues...)
	}
	return r, nil
}

func linkBody(in apix.Input) (map[string]any, *apix.Error) {
	raw := bytes.TrimSpace(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf}))
	if len(raw) == 0 || bytes.Equal(raw, []byte("null")) {
		return nil, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "missing", Msg: "Field required"})
	}
	var fields map[string]any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if decoder.Decode(&fields) != nil {
		return nil, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "model_attributes_type", Msg: "Input should be a valid dictionary or object to extract fields from", Input: json.RawMessage(raw)})
	}
	return fields, nil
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
		proofRoute(p.mint),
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

// ProofUnit admits first-party link requests without accepting provider events.
func ProofUnit(mint func(context.Context, apix.Call, LinkRequest) (Proof, error)) apix.Unit {
	r := proofRoute(mint)
	r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	r.Policy.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: "messaging-proofs", Reasons: Reasons(), Routes: []apix.Route{r}}
}

func proofRoute(mint func(context.Context, apix.Call, LinkRequest) (Proof, error)) apix.Route {
	r := route("POST", "/v1/messaging/link-proofs", 1<<20, apix.Typed(linkRequest, mint, body[Proof]))
	r.Policy.DataDomain = apix.DomainChat
	r.Policy.JSONBody = true
	return limited(r, "chat:send_message", 120, time.Hour, apix.OutageAllow)
}
