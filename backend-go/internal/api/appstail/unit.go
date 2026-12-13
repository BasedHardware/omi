package appstail

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"mime"
	"mime/multipart"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	user               = "user"
	admin              = "admin"
	plugin             = "plugin"
	public             = "public"
	reason apix.Reason = "app_tail_refused"
)

// Reasons lists the unit's closed metric labels.
func Reasons() []apix.Reason { return []apix.Reason{reason} }
func fail(code int, msg string) *apix.Error {
	return &apix.Error{Status: code, Reason: reason, Detail: msg}
}
func unavailable() *apix.Error { return fail(503, "Integration unavailable") }
func body(v any) apix.Output   { return apix.Output{Body: v} }
func ok() apix.Output          { return body(data{"status": "ok"}) }
func str(d data, k string) string {
	v, ok := d[k].(string)
	if !ok {
		return ""
	}
	return v
}
func obj(v any) data {
	d, ok := v.(data)
	if !ok {
		return nil
	}
	return d
}
func list(v any) []any {
	a, ok := v.([]any)
	if !ok {
		return nil
	}
	return a
}

func (p Ports) route(method, path, op, auth string) apix.Route {
	pol := apix.Policy{Effect: apix.EffectMutation, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainApps}
	if (method == "GET" || method == "HEAD") && op != "callback" && op != "verify" {
		pol.Effect = apix.EffectPureRead
	}
	var verify apix.SignedVerifier
	switch auth {
	case user:
		pol.Auth = []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}
		pol.Deletion = apix.GateEnforced
	case admin:
		pol.Auth = []apix.AuthClass{apix.AuthAdminKey}
		pol.Surface = apix.SurfaceAdmin
	case plugin:
		pol.Auth = []apix.AuthClass{apix.AuthSignedToken}
		pol.Deletion = apix.GateEnforced
		verify = p.verifyPlugin(op)
	case public:
		pol.Auth = []apix.AuthClass{apix.AuthNone}
		pol.Surface = apix.SurfaceOAuth
	}
	switch op {
	case "grant", "revoke", "tester", "migrate", "add":
		pol.MaxBodyBytes = 1 << 20
	case "thumbnail":
		pol.MaxBodyBytes = 11 << 20
		pol.Headers = []string{"Content-Type"}
	}
	return apix.Route{Pattern: path, Method: method, Policy: pol, Verify: verify, Handle: apix.Typed(decode(op), p.handle, func(out apix.Output) apix.Output { return out })}
}

type request struct {
	op, id, conversation, uid, username, handle, persona, state, code string
	value                                                             bool
	fields                                                            data
	file                                                              []byte
}

func decode(op string) func(apix.Input) (request, *apix.Error) {
	return func(in apix.Input) (request, *apix.Error) {
		r := request{op: op, id: in.Path("app_id"), conversation: in.Path("conversation_id"), persona: in.Path("persona_id")}
		var issues []apix.Issue
		query := func(k string) string { v, i := apix.QueryString(in, k); issues = append(issues, i...); return v }
		switch op {
		case "verify":
			r.username = strings.TrimPrefix(query("username"), "@")
			r.persona, _ = apix.QueryString(in, "persona_id")
			fallthrough
		case "profile":
			r.handle = strings.TrimPrefix(query("handle"), "@")
		case "popular":
			r.value, issues = apix.QueryBool(in, "value")
		case "approve", "reject":
			r.uid = query("uid")
		case "callback":
			r.code = query("code")
			r.state = query("state")
		case "migrate":
			r.uid = query("old_id")
		case "thumbnail":
			var problem *apix.Error
			r.file, problem = upload(in)
			return r, problem
		}
		if len(issues) > 0 {
			return r, apix.Invalid(issues...)
		}
		switch op {
		case "tester", "grant", "revoke", "add", "migrate":
			if len(in.Body) > 0 && json.Unmarshal(in.Body, &r.fields) != nil {
				return r, apix.BadJSON(0)
			}
			return r, r.validate()
		}
		return r, nil
	}
}

func (r request) validate() *apix.Error {
	d := r.fields
	switch r.op {
	case "migrate":
		if d["source_token"] != nil && !isString(d["source_token"]) {
			return fail(422, "Invalid source_token")
		}
	case "add":
		if strings.TrimSpace(str(d, "name")) == "" {
			return fail(422, "App name is required")
		}
		if strings.TrimRight(strings.TrimSpace(str(d, "mcp_server_url")), "/") == "" {
			return fail(422, "MCP server URL is required")
		}
		if d["description"] != nil && !isString(d["description"]) {
			return fail(422, "Invalid description")
		}
	default:
		return r.validateTester()
	}
	return nil
}
func (r request) validateTester() *apix.Error {
	d := r.fields
	if str(d, "uid") == "" {
		return fail(422, "uid is required")
	}
	if r.op != "tester" && str(d, "app_id") == "" {
		return fail(422, "app_id is required")
	}
	if r.op == "tester" {
		if len(list(d["apps"])) == 0 {
			return fail(422, "apps is required")
		}
		for _, v := range list(d["apps"]) {
			if !isString(v) {
				return fail(422, "Invalid app id")
			}
		}
	}
	return nil
}
func isString(v any) bool { _, ok := v.(string); return ok }

func upload(in apix.Input) ([]byte, *apix.Error) {
	kind, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	missing := apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", "file"}, Msg: "Field required"})
	if err != nil || kind != "multipart/form-data" || params["boundary"] == "" {
		return nil, missing
	}
	reader := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	for {
		part, e := reader.NextPart()
		if e != nil {
			return nil, missing
		}
		if part.FormName() != "file" || part.FileName() == "" {
			continue
		}
		b, e := io.ReadAll(part)
		if e != nil || len(b) > 10<<20 {
			return nil, fail(422, "Invalid file")
		}
		return b, nil
	}
}

func (p Ports) handle(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if err := c.Err(); err != nil {
		return apix.Output{}, err
	}
	switch r.op {
	case "tester", "grant", "revoke":
		if r.op == "tester" {
			r.fields["added_at"] = p.Clock.Now().UTC().Format("2006-01-02T15:04:05.999999-07:00")
		}
		return ok(), p.Store.Tester(ctx, c, r.op, r.fields)
	case "pending", "personas", "mine":
		return p.records(ctx, c, r)
	case "include", "exclude", "summaries":
		return p.summary(ctx, c, r)
	case "audio", "head", "zapier":
		return p.plugin(ctx, c, r)
	case "profile", "verify":
		return p.twitter(ctx, c, r)
	case "migrate":
		return p.migrate(ctx, c, r)
	case "add":
		return p.add(ctx, c, r)
	case "callback":
		return p.callback(ctx, c, r)
	case "thumbnail":
		if p.Media == nil {
			return apix.Output{}, unavailable()
		}
		id := p.NewID()
		url, err := p.Media.Thumbnail(ctx, c, id, r.file)
		return body(data{"thumbnail_url": url, "thumbnail_id": id}), err
	default:
		return p.existing(ctx, c, r)
	}
}

func (p Ports) verifyPlugin(op string) apix.SignedVerifier {
	return func(in apix.Input, now time.Time) (apix.Principal, *apix.Error) {
		if p.Plugins == nil {
			return apix.Principal{}, unavailable()
		}
		headers := in.HeaderValues("Authorization")
		if len(headers) != 1 {
			return apix.Principal{}, fail(401, "Expected one plugin credential")
		}
		purpose := "audio"
		if op == "zapier" {
			purpose = "setup"
		}
		grant, problem := p.Plugins.Verify(purpose, in.Path("app_id"), in.Path("conversation_id"), headers[0], now)
		if problem != nil {
			return apix.Principal{}, problem
		}
		if grant.UID == "" || !grant.Expires.After(now) {
			return apix.Principal{}, fail(401, "Invalid or expired plugin credential")
		}
		return apix.Principal{Class: apix.AuthSignedToken, Tenant: grant.UID, Scopes: []string{grant.Nonce, grant.Binding, grant.Expires.UTC().Format(time.RFC3339Nano)}}, nil
	}
}
