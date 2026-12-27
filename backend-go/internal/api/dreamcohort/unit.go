// Package dreamcohort records the app's release channel for the signed-in owner.
package dreamcohort

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	disabled   apix.Reason = "dream_disabled"
	outOfRange apix.Reason = "dream_build_out_of_range"
)

// Store merges channel and build when the operator switch permits it.
type Store interface {
	Record(context.Context, apix.Call, string, *json.Number) (bool, error)
}

// Enabled resolves the two Python default_off parsers for a global switch.
func Enabled(value, coverage string) bool {
	v := strings.ToLower(strings.TrimSpace(value))
	return v == "true" || strings.EqualFold(strings.TrimSpace(coverage), "serve") && slices.Contains([]string{"1", "yes", "on"}, v)
}

// Unit binds the release channel mutation independently of Dream execution.
func Unit(store Store) apix.Unit {
	policy := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	policy.Effect = apix.EffectMutation
	policy.AuthActivity = apix.AuthWithActivityHooks
	// FastAPI treats an untyped body as bytes, even if it looks like JSON.
	policy.MaxBodyBytes = 1 << 20
	policy.Headers = []string{"Content-Type"}
	return apix.Unit{Name: "dream-cohort", Reasons: Reasons(), Routes: []apix.Route{{
		Method: method, Pattern: path, Policy: policy,
		Handle: apix.Typed(decode, func(ctx context.Context, call apix.Call, body channel) (apix.Output, error) {
			ok, err := store.Record(ctx, call, body.name, body.build)
			if errors.Is(err, strconv.ErrRange) {
				return apix.Output{Status: 500, Reason: outOfRange, Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}, Raw: []byte("Internal Server Error")}, nil
			}
			if err != nil {
				return apix.Output{}, err
			}
			if !ok {
				return apix.Output{}, &apix.Error{Status: 404, Reason: disabled, Detail: "dream_disabled"}
			}
			return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}, nil
		}, func(out apix.Output) apix.Output { return out }),
	}}}
}

type channel struct {
	name  string
	build *json.Number
}

func decode(in apix.Input) (channel, *apix.Error) {
	raw := bytes.TrimSpace(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf}))
	if len(raw) == 0 {
		return channel{}, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "missing", Msg: "Field required"})
	}
	media, _, _ := strings.Cut(in.Header("Content-Type"), ";")
	media = strings.TrimSpace(strings.ToLower(media))
	jsonBody := media == "application/json" || strings.HasPrefix(media, "application/") && strings.HasSuffix(media, "+json")
	if jsonBody && !json.Valid(raw) {
		return channel{}, syntaxError(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf}))
	}
	if !jsonBody || raw[0] != '{' {
		var input any = string(in.Body)
		if jsonBody {
			if bytes.Equal(raw, []byte("null")) {
				return channel{}, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "missing", Msg: "Field required"})
			}
			input = json.RawMessage(raw)
		}
		return channel{}, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "model_attributes_type", Msg: "Input should be a valid dictionary or object to extract fields from", Input: input})
	}
	return decodeObject(raw)
}

func decodeObject(raw []byte) (channel, *apix.Error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if _, err := decoder.Token(); err != nil {
		return channel{}, apix.BadJSON(0)
	}
	fields := map[string]any{}
	var extras []string
	for decoder.More() {
		token, err := decoder.Token()
		key, ok := token.(string)
		if err != nil || !ok {
			return channel{}, apix.BadJSON(decoder.InputOffset())
		}
		if _, seen := fields[key]; !seen && key != "release_channel" && key != "app_build" {
			extras = append(extras, key)
		}
		var value any
		if err := decoder.Decode(&value); err != nil {
			return channel{}, apix.BadJSON(decoder.InputOffset())
		}
		fields[key] = value
	}
	return validate(fields, extras)
}

func validate(fields map[string]any, extras []string) (channel, *apix.Error) {
	var result channel
	var issues []apix.Issue
	value, exists := fields["release_channel"]
	name, ok := value.(string)
	switch {
	case !exists:
		issues = append(issues, apix.Issue{Loc: []any{"body", "release_channel"}, Type: "missing", Msg: "Field required", Input: fields})
	case !ok || !slices.Contains([]string{"testflight", "app_store", "dev"}, name):
		const expected = "'testflight', 'app_store' or 'dev'"
		issues = append(issues, apix.Issue{Loc: []any{"body", "release_channel"}, Type: "literal_error", Msg: "Input should be " + expected, Input: value, Context: map[string]any{"expected": expected}})
	default:
		result.name = name
	}
	if raw := fields["app_build"]; raw != nil {
		n, isNumber := raw.(json.Number)
		switch {
		case !isNumber || strings.ContainsAny(n.String(), ".eE"):
			issues = append(issues, apix.Issue{Loc: []any{"body", "app_build"}, Type: "int_type", Msg: "Input should be a valid integer", Input: raw})
		case n == "0" || strings.HasPrefix(n.String(), "-"):
			issues = append(issues, apix.Issue{Loc: []any{"body", "app_build"}, Type: "greater_than_equal", Msg: "Input should be greater than or equal to 1", Input: raw, Context: map[string]any{"ge": 1}})
		default:
			result.build = &n
		}
	}
	for _, key := range extras {
		issues = append(issues, apix.Issue{Loc: []any{"body", key}, Type: "extra_forbidden", Msg: "Extra inputs are not permitted", Input: fields[key]})
	}
	if len(issues) > 0 {
		return channel{}, apix.Invalid(issues...)
	}
	return result, nil
}

// Reasons lists the outcomes declared by this unit.
func Reasons() []apix.Reason { return []apix.Reason{disabled, outOfRange} }

const (
	method = "PUT"
	path   = "/v1/users/release-channel"
)

// Firebase checks key families only on the three get_current_user_uid routes in this slice.
type Firebase struct{ apix.Authenticator }

// Authenticate rejects mismatched key families before invoking the verifier.
func (f Firebase) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if refusal := wrongKey(in); refusal != nil {
		return apix.Principal{}, refusal
	}
	return f.Authenticator.Authenticate(ctx, class, in)
}

// wrongKey mirrors the family-specific refusal before Firebase verification.
func wrongKey(in apix.Input) *apix.Error {
	switch in.Method + " " + in.URLPath {
	case method + " " + path, "POST /v1/mobile/device-diagnostics", "GET /v1/fair-use/status":
	default:
		return nil
	}
	_, token, ok := strings.Cut(in.Header("Authorization"), " ")
	if !ok || strings.Contains(token, " ") {
		return nil
	}
	var usage string
	switch {
	case strings.HasPrefix(token, "omi_mcp_"):
		usage = "MCP API keys (omi_mcp_...) only authenticate the MCP endpoints under /v1/mcp/ " +
			"(for example GET /v1/mcp/memories, GET /v1/mcp/conversations) and the MCP server at /v1/mcp/sse"
	case strings.HasPrefix(token, "omi_dev_"):
		usage = "Developer API keys (omi_dev_...) only authenticate the Developer API under /v1/dev/ " +
			"(for example GET /v1/dev/user/memories)"
	default:
		return nil
	}
	return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: usage + ". This endpoint requires a Firebase ID token from a signed-in Omi app."}
}

// syntaxError uses character offsets, as FastAPI does for JSONDecodeError.
func syntaxError(body []byte) *apix.Error {
	if !utf8.Valid(body) {
		return &apix.Error{Status: 400, Reason: apix.ReasonBadJSON, Detail: "There was an error parsing the body"}
	}
	var raw json.RawMessage
	err := json.Unmarshal(body, &raw)
	pos := len(body)
	msg := "Expecting value"
	if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
		if syntax.Error() != "unexpected end of JSON input" {
			pos = int(syntax.Offset) - 1
		}
		switch {
		case strings.Contains(syntax.Error(), "after top-level value"):
			msg = "Extra data"
		case strings.HasSuffix(syntax.Error(), "after object key"):
			msg = "Expecting ':' delimiter"
		case strings.Contains(syntax.Error(), "after object key:value pair"), strings.Contains(syntax.Error(), "after array element"):
			msg = "Expecting ',' delimiter"
		case strings.Contains(syntax.Error(), "beginning of object key string"), bytes.HasSuffix(bytes.TrimSpace(body[:pos]), []byte("{")):
			msg = "Expecting property name enclosed in double quotes"
		}
	}
	return apix.Invalid(apix.Issue{Type: "json_invalid", Loc: []any{"body", utf8.RuneCount(body[:pos])}, Msg: "JSON decode error", Input: struct{}{}, Context: map[string]any{"error": msg}})
}
