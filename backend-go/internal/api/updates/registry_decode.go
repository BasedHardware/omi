package updates

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"maps"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type body struct {
	data   object
	loc    []any
	issues []queryIssue
}

func readBody(in apix.Input) (body, *apix.Error) {
	b := body{loc: []any{"body"}}
	if len(in.Body) == 0 {
		b.issue("", "missing", "Field required", nil, nil)
		return b, b.refused()
	}
	decoder := json.NewDecoder(bytes.NewReader(in.Body))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return b, apix.BadJSON(syntax.Offset - 1)
		}
		return b, apix.BadJSON(int64(len(in.Body)))
	}
	if err := decoder.Decode(new(any)); err != io.EOF {
		return b, apix.BadJSON(decoder.InputOffset())
	}
	data, ok := value.(map[string]any)
	if !ok {
		b.issue("", "dict_type", "Input should be a valid dictionary", value, nil)
		return b, b.refused()
	}
	b.data = data
	return b, nil
}

func (b *body) issue(key, typ, msg string, value any, ctx object) {
	loc := slices.Clone(b.loc)
	if key != "" {
		loc = append(loc, key)
	}
	b.issues = append(b.issues, queryIssue{Type: typ, Loc: loc, Msg: msg, Input: value, Context: ctx})
}

func (b *body) refused() *apix.Error {
	if len(b.issues) == 0 {
		return nil
	}
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: b.issues}
}

func (b *body) field(key string, required bool) (any, bool) {
	value, exists := b.data[key]
	if !exists && required {
		b.issue(key, "missing", "Field required", nil, nil)
	}
	return value, exists
}

func (b *body) text(key string, required bool) *string {
	value, exists := b.field(key, required)
	if !exists || (value == nil && !required) {
		return nil
	}
	text, ok := value.(string)
	if !ok {
		b.issue(key, "string_type", "Input should be a valid string", value, nil)
		return nil
	}
	return &text
}

func (b *body) boundedText(key string, required bool, limit int) *string {
	text := b.text(key, required)
	if text == nil {
		return nil
	}
	n := utf8.RuneCountInString(*text)
	switch {
	case n == 0:
		b.issue(key, "string_too_short", "String should have at least 1 character", *text, object{"min_length": 1})
	case limit > 0 && n > limit:
		b.issue(key, "string_too_long", "String should have at most "+strconv.Itoa(limit)+" characters", *text, object{"max_length": limit})
	}
	return text
}

func number(value any) (int64, bool) {
	switch v := value.(type) {
	case json.Number:
		if n, err := v.Int64(); err == nil {
			return n, true
		}
		if f, err := v.Float64(); err == nil && f >= -9223372036854775808 && f < 9223372036854775808 {
			n := int64(f)
			return n, float64(n) == f
		}
	case string:
		if n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64); err == nil {
			return n, true
		}
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}

func (b *body) generation(required bool) *int64 {
	const key = "expected_generation"
	value, exists := b.field(key, required)
	if !exists || (value == nil && !required) {
		return nil
	}
	n, ok := number(value)
	switch {
	case !ok:
		b.issue(key, "int_type", "Input should be a valid integer", value, nil)
	case n < 0:
		b.issue(key, "greater_than_equal", "Input should be greater than or equal to 0", value, object{"ge": 0})
	}
	return &n
}

func (b *body) pattern(key string, matcher *regexp.Regexp) string {
	text := b.text(key, true)
	if text == nil {
		return ""
	}
	if !matcher.MatchString(*text) {
		b.issue(key, "string_pattern_mismatch", "String should match pattern '"+matcher.String()+"'", *text,
			object{"pattern": matcher.String()})
	}
	return *text
}

func (b *body) forbid(fields ...string) {
	for _, key := range slices.Sorted(maps.Keys(b.data)) {
		if !slices.Contains(fields, key) {
			b.issue(key, "extra_forbidden", "Extra inputs are not permitted", b.data[key], nil)
		}
	}
}

func deref[T any](p *T) (value T) {
	if p != nil {
		return *p
	}
	return value
}

var (
	promotePlatform = regexp.MustCompile(`^(macos|windows|linux)$`)
	promoteChannel  = regexp.MustCompile(`^(beta|stable)$`)
	candidateTag    = regexp.MustCompile(`^v[0-9]+\.[0-9]+\.[0-9]+\+[1-9][0-9]*-macos$`)
	macRelease      = regexp.MustCompile(`^v[0-9]+\.[0-9]+(?:\.[0-9]+)?\+[1-9][0-9]*-macos$`)
	incidentURL     = regexp.MustCompile(`^https://github\.com/BasedHardware/omi/(?:issues|discussions)/[1-9][0-9]*(?:[/?#].*)?$`)
	incidentRequest = regexp.MustCompile(`^https://github\.com/BasedHardware/omi/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*$`)
	releaseSHA      = regexp.MustCompile(`^[0-9a-f]{40}$`)
)

func decodeRegistryObject(in apix.Input) (object, *apix.Error) {
	b, err := readBody(in)
	return b.data, err
}

func decodeReleaseID(in apix.Input) (string, *apix.Error) { return in.Path("release_id"), nil }

func decodeMove(in apix.Input) (rules.Move, *apix.Error) {
	b, err := readBody(in)
	if err != nil {
		return rules.Move{}, err
	}
	move := rules.Move{
		Platform:           rules.Platform(b.pattern("platform", promotePlatform)),
		Channel:            rules.Channel(b.pattern("channel", promoteChannel)),
		ReleaseID:          strings.TrimSpace(deref(b.text("release_id", true))),
		ExpectedGeneration: b.generation(false), ExpectedCurrent: b.text("expected_current_release_id", false),
		Transition: rules.Promote,
	}
	if operation, exists := b.data["operation"]; exists {
		switch operation {
		case "promote":
		case "repoint":
			move.Transition = rules.Repoint
		default:
			b.issue("operation", "literal_error", "Input should be 'promote' or 'repoint'", operation, object{"expected": "'promote' or 'repoint'"})
		}
	}
	if b.data["serving_backends"] != nil {
		move.Serving = b.serving()
	}
	b.forbid("platform", "channel", "release_id", "expected_generation", "expected_current_release_id", "operation", "serving_backends")
	return move, b.refused()
}

func (b *body) child(key string) body {
	child := body{loc: append(slices.Clone(b.loc), key)}
	if value, ok := b.field(key, true); ok {
		if fields, valid := value.(map[string]any); valid {
			child.data = fields
		} else {
			b.issue(key, "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", value, nil)
		}
	}
	return child
}

func (b *body) serving() *rules.ServingBackends {
	s := b.child("serving_backends")
	if s.data == nil {
		return nil
	}
	desktop := s.backend("desktop_backend", true)
	api := s.backend("api_backend", false)
	at := deref(s.boundedText("captured_at", true, 0))
	captured, err := time.Parse(time.RFC3339Nano, at)
	if err != nil && at != "" {
		s.issue("captured_at", "value_error", "Value error, captured_at must be ISO-8601 UTC", at, object{"error": object{}})
	}
	s.forbid("desktop_backend", "api_backend", "captured_at")
	b.issues = append(b.issues, s.issues...)
	return &rules.ServingBackends{Desktop: desktop, API: api, CapturedAt: rules.RFC3339Z(captured)}
}

func optionalText(text *string) rules.Text {
	return rules.Text{Set: text != nil, Value: deref(text)}
}

func (b *body) backend(key string, desktop bool) rules.BackendServing {
	child := b.child(key)
	if child.data == nil {
		return rules.BackendServing{}
	}
	sha := child.text("release_sha", false)
	if sha != nil && !releaseSHA.MatchString(*sha) {
		child.issue("release_sha", "value_error", "Value error, release_sha must be 40 lowercase hex or null", *sha, object{"error": object{}})
	}
	view := rules.BackendServing{ReleaseSHA: optionalText(sha)}
	fields := []string{"release_sha", "health_url"}
	if desktop {
		view.ReleaseChannel = optionalText(child.text("release_channel", false))
		view.ChatContractVersion = optionalText(child.text("chat_contract_version", false))
		fields = append(fields, "release_channel", "chat_contract_version")
	}
	view.HealthURL = deref(child.boundedText("health_url", true, 0))
	child.forbid(fields...)
	b.issues = append(b.issues, child.issues...)
	return view
}

func decodeCandidate(in apix.Input) (string, *apix.Error) {
	b, err := readBody(in)
	if err != nil {
		return "", err
	}
	tag := b.pattern("tag", candidateTag)
	b.forbid("tag")
	return tag, b.refused()
}

func decodeAdmission(in apix.Input) (bool, *apix.Error) {
	b, err := readBody(in)
	if err != nil {
		return false, err
	}
	value, exists := b.field("promotion_enabled", true)
	enabled, ok := value.(bool)
	if exists && !ok {
		b.issue("promotion_enabled", "bool_type", "Input should be a valid boolean", value, nil)
	}
	b.forbid("promotion_enabled")
	return enabled, b.refused()
}

func decodeIncident(in apix.Input) (rules.Incident, *apix.Error) {
	b, err := readBody(in)
	if err != nil {
		return rules.Incident{}, err
	}
	raw, exists := b.field("operation", true)
	var operation rules.Operation
	switch raw {
	case "rollback":
		operation = rules.Rollback
	case "rollout":
		operation = rules.Rollout
	default:
		if exists {
			b.issue("operation", "literal_error", "Input should be 'rollback' or 'rollout'", raw, object{"expected": "'rollback' or 'rollout'"})
		}
	}
	i := rules.Incident{
		Operation:             operation,
		CurrentReleaseID:      b.pattern("current_release_id", macRelease),
		TargetReleaseID:       b.pattern("target_release_id", macRelease),
		ExpectedGeneration:    deref(b.generation(true)),
		Actor:                 deref(b.boundedText("actor", true, 128)),
		Reason:                deref(b.boundedText("reason", true, 1000)),
		IncidentURL:           b.pattern("incident_url", incidentURL),
		RequestID:             b.pattern("request_id", incidentRequest),
		NormalPathUnavailable: optionalText(b.boundedText("normal_path_unavailable", false, 1000)),
	}
	b.forbid("operation", "current_release_id", "target_release_id", "expected_generation", "actor",
		"reason", "incident_url", "request_id", "normal_path_unavailable")
	return i, b.refused()
}

func decodePublish(in apix.Input) (publishRequest, *apix.Error) {
	b, err := readBody(in)
	if err != nil {
		return publishRequest{}, err
	}
	fields := object{}
	for _, key := range []string{"slug", "source_sha", "dmg_url", "dmg_sha256", "app_name",
		"bundle_id", "url_scheme", "built_at", "signer", "notarization"} {
		fields[key] = deref(b.text(key, true))
	}
	for _, key := range []string{"notes", "backend_url"} {
		if text := b.text(key, false); text != nil {
			fields[key] = *text
		}
	}
	return publishRequest{fields: fields, expected: b.generation(false)}, b.refused()
}

func decodeDelist(in apix.Input) (delistRequest, *apix.Error) {
	b, err := readBody(in)
	if err != nil {
		return delistRequest{}, err
	}
	return delistRequest{slug: in.Path("slug"), expected: deref(b.generation(true))}, b.refused()
}
