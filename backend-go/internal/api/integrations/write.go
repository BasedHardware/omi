package integrations

import (
	"bytes"
	"context"
	"encoding/json"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Writer commits one authenticated change under the account deletion fence.
type Writer interface {
	Save(context.Context, apix.Call, string, map[string]any, time.Time) error
	Disconnect(context.Context, apix.Call, string) (bool, error)
}

// Writes declares the separately selected connection mutations.
func Writes(store Writer, c clock.Clock) apix.Unit {
	p := userPolicy()
	p.Effect = apix.EffectMutation
	put := p
	put.JSONBody = true
	put.MaxBodyBytes = 1 << 20
	const path = "/v1/integrations/{app_key}"
	w := writes{store, c}
	return apix.Unit{Name: "integration-writes", Reasons: []apix.Reason{ReadFailed}, Routes: []apix.Route{
		{Method: "PUT", Pattern: path, Policy: put, Handle: w.connect},
		{Method: "DELETE", Pattern: path, Policy: p, Handle: w.disconnect},
		{Method: "PUT", Pattern: "/v1/integrations/apple-health/sync", Policy: put, Handle: w.syncHealth},
	}}
}

type writes struct {
	store Writer
	clock clock.Clock
}

func requestObject(in apix.Input) (map[string]any, error) {
	var raw any
	decoder := json.NewDecoder(bytes.NewReader(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})))
	decoder.UseNumber()
	if len(in.Body) > 0 {
		if err := decoder.Decode(&raw); err != nil {
			return nil, apix.BadJSON(decoder.InputOffset())
		}
	}
	if raw == nil {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	obj, ok := raw.(map[string]any)
	if !ok {
		return nil, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Input: raw, Msg: "Input should be a valid dictionary or object to extract fields from"})
	}
	return obj, nil
}

func fieldError(name, kind, message string, input any) apix.Issue {
	return apix.Issue{Loc: []any{"body", name}, Type: kind, Msg: message, Input: input}
}

func connection(raw any) (bool, []apix.Issue) {
	kind, msg := "bool_type", "Input should be a valid boolean"
	switch v := raw.(type) {
	case bool:
		return v, nil
	case json.Number:
		n, err := v.Float64()
		if err == nil && (n == 0 || n == 1) {
			return n == 1, nil
		}
		if err == nil && math.Trunc(n) == n {
			kind, msg = "bool_parsing", msg+", unable to interpret input"
		}
	case string:
		switch strings.ToLower(v) {
		case "true", "t", "1", "yes", "y", "on":
			return true, nil
		case "false", "f", "0", "no", "n", "off":
			return false, nil
		}
		kind, msg = "bool_parsing", msg+", unable to interpret input"
	}
	return false, []apix.Issue{fieldError("connected", kind, msg, raw)}
}

func (w writes) connect(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	obj, err := requestObject(in)
	if err != nil {
		return apix.Output{}, err
	}
	fields := map[string]any{"connected": true}
	var issues []apix.Issue
	if raw, ok := obj["connected"]; ok {
		fields["connected"], issues = connection(raw)
	}
	for _, name := range []string{"access_token", "refresh_token"} {
		if obj[name] == nil {
			continue
		}
		if value, ok := obj[name].(string); ok {
			fields[name] = value
		} else {
			issues = append(issues, fieldError(name, "string_type", "Input should be a valid string", obj[name]))
		}
	}
	if len(issues) > 0 {
		return apix.Output{}, apix.Invalid(issues...)
	}
	key := in.Path("app_key")
	if googleProvider(key) {
		return apix.Output{}, &apix.Error{Status: 409, Reason: apix.ReasonInvalidRequest, Detail: "oauth_integration_requires_authorization_flow"}
	}
	if err = w.store.Save(ctx, call, key, fields, w.clock.Now()); err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: map[string]string{"status": "ok", "app_key": key}}, nil
}

func (w writes) disconnect(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	key := in.Path("app_key")
	if key == "gmail" {
		key = "google_calendar"
	}
	found, err := w.store.Disconnect(ctx, call, key)
	if err != nil {
		return apix.Output{}, err
	}
	if !found {
		return apix.Output{}, &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Integration not found"}
	}
	return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}, nil
}

func googleProvider(key string) bool {
	switch strings.ReplaceAll(strings.ToLower(strings.TrimSpace(key)), "-", "_") {
	case "google_calendar", "calendar", "gmail", "google_mail", "email", "contacts", "google_contacts":
		return true
	}
	return false
}
