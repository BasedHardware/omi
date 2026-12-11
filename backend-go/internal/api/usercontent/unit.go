// Package usercontent serves owner-scoped content and shared recaps.
package usercontent

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Record is a stored or projected content document.
type Record = map[string]any

var (
	// ErrMissing denotes absent or inaccessible content.
	ErrMissing = errors.New("user content missing")
	// ErrRecap denotes an unavailable recap projection.
	ErrRecap = errors.New("daily recap unavailable")
	// ErrUnavailable denotes an unavailable dependency.
	ErrUnavailable = errors.New("user content dependency unavailable")
)

// Rating contains a legacy feedback submission.
type Rating struct {
	ID                     string
	Value                  int64
	Reason, Version, Build string
}

// Usage contains running counters for one device and day.
type Usage struct {
	Date, Zone, Device string
	Counters           map[string]int64
}

// Page selects a recap list or search window.
type Page struct {
	Limit, Offset int
	Query         string
}

// PersonOptions selects optional people projections.
type PersonOptions struct {
	Speech, Stats bool
}

// Ports groups dependencies by content family.
type Ports struct {
	Ratings  Ratings
	Usage    UsageWriter
	Recaps   Recaps
	Profiles Profiles
	People   People
}

// UsageWriter records desktop usage.
type UsageWriter interface {
	Usage(context.Context, apix.Call, Usage) error
}

// Ratings provides ratings operations.
type Ratings interface {
	SummaryRating(context.Context, apix.Call, string) (*int64, error)
	ChatRating(context.Context, apix.Call, Rating) error
}

// Profiles provides profiles operations.
type Profiles interface {
	Profile(context.Context, apix.Call) (Record, error)
	PatchProfile(context.Context, apix.Call, Record) (Record, error)
}

// Recaps provides recaps operations.
type Recaps interface {
	Recaps(context.Context, apix.Call, Page) ([]Record, error)
	Recap(context.Context, apix.Call, string) (Record, error)
	Visibility(context.Context, apix.Call, string, string) error
	Shared(context.Context, apix.Call, string) (Record, error)
}

// People provides people operations.
type People interface {
	People(context.Context, apix.Call, PersonOptions) ([]Record, error)
	Person(context.Context, apix.Call, string, PersonOptions) (Record, error)
	CreatePerson(context.Context, apix.Call, string) (Record, error)
	RenamePerson(context.Context, apix.Call, string, string) error
}

// Unit declares the Slice A routes.
func Unit(s Ports, now clock.Clock) apix.Unit {
	query := apix.Policy{
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
	body := query
	body.MaxBodyBytes = 512 << 10
	usage := body
	usage.RateLimit = apix.RateLimit{Name: "users:desktop_usage_daily", Subject: apix.SubjectUID, Max: 600, Window: time.Hour, Outage: apix.OutageAllow}
	chat := query
	chat.Headers = []string{"X-App-Version", "X-App-Build"}
	public := query
	public.Auth, public.Deletion, public.Surface = []apix.AuthClass{apix.AuthNone}, apix.GateNone, apix.SurfaceSharedPublic

	const root = "/v1/users"
	const recap = "Daily summary not found"
	const person = "Person not found"
	return apix.Unit{Name: "user-content", Reasons: []apix.Reason{"content_missing", "content_unavailable", "invalid_visibility"}, Routes: []apix.Route{
		{Method: "POST", Pattern: root + "/analytics/memory_summary", Policy: query, Handle: route(rating("memory_id"), "", func(context.Context, apix.Call, Rating) (any, error) {
			return statusResponse("ok"), nil
		})},
		{Method: "GET", Pattern: root + "/analytics/memory_summary", Policy: query, Handle: route(required("memory_id"), "", func(ctx context.Context, c apix.Call, id string) (any, error) {
			value, err := s.Ratings.SummaryRating(ctx, c, id)
			return Record{"has_rating": value != nil && *value != -1, "rating": value}, err
		})},
		{Method: "POST", Pattern: root + "/analytics/chat_message", Policy: chat, Handle: route(rating("message_id"), "", func(ctx context.Context, c apix.Call, r Rating) (any, error) {
			return statusResponse("ok"), s.Ratings.ChatRating(ctx, c, r)
		})},
		{Method: "POST", Pattern: root + "/desktop-usage/daily", Policy: usage, Handle: route(func(in apix.Input) (Usage, *apix.Error) { return decodeUsage(in, now.Now()) }, "", func(ctx context.Context, c apix.Call, u Usage) (any, error) {
			return Record{"ok": true}, s.Usage.Usage(ctx, c, u)
		})},
		{Method: "GET", Pattern: root + "/daily-summaries", Policy: query, Handle: route(page(false), recap, listRecaps(s.Recaps))},
		{Method: "GET", Pattern: root + "/daily-summaries/search", Policy: query, Handle: route(page(true), recap, listRecaps(s.Recaps))},
		{Method: "GET", Pattern: root + "/daily-summaries/{summary_id}", Policy: query, Handle: route(path("summary_id"), recap, record(s.Recaps.Recap))},
		{Method: "PATCH", Pattern: root + "/daily-summaries/{summary_id}/visibility", Policy: query, Handle: route(change("summary_id"), recap, func(ctx context.Context, c apix.Call, r edit) (any, error) {
			if r.value != "shared" && r.value != "private" {
				return nil, &apix.Error{Status: 400, Reason: "invalid_visibility", Detail: "Invalid visibility value. Must be 'shared' or 'private'"}
			}
			return statusResponse("Ok"), s.Recaps.Visibility(ctx, c, r.id, r.value)
		})},
		{Method: "GET", Pattern: root + "/ai-profile", Policy: query, Handle: route(empty, "", func(ctx context.Context, c apix.Call, _ struct{}) (any, error) {
			return profileOutput(s.Profiles.Profile(ctx, c))
		})},
		{Method: "PATCH", Pattern: root + "/ai-profile", Policy: body, Handle: route(profilePatch, "", func(ctx context.Context, c apix.Call, r Record) (any, error) {
			return profileOutput(s.Profiles.PatchProfile(ctx, c, r))
		})},
		{Method: "GET", Pattern: root + "/people", Policy: query, Handle: route(peopleOptions(true), person, func(ctx context.Context, c apix.Call, r personRequest) (any, error) {
			return s.People.People(ctx, c, r.options)
		})},
		{Method: "GET", Pattern: root + "/people/{person_id}", Policy: query, Handle: route(peopleOptions(false), person, func(ctx context.Context, c apix.Call, r personRequest) (any, error) {
			return s.People.Person(ctx, c, r.id, r.options)
		})},
		{Method: "POST", Pattern: root + "/people", Policy: body, Handle: route(personName, person, record(s.People.CreatePerson))},
		{Method: "PATCH", Pattern: root + "/people/{person_id}/name", Policy: query, Handle: route(change("person_id"), person, func(ctx context.Context, c apix.Call, r edit) (any, error) {
			return statusResponse("ok"), s.People.RenamePerson(ctx, c, r.id, r.value)
		})},
		{Method: "GET", Pattern: "/v1/daily-summaries/{summary_id}/shared", Policy: public, Handle: route(path("summary_id"), recap, record(s.Recaps.Shared))},
	}}
}

func route[T any](decode func(apix.Input) (T, *apix.Error), missing string, run func(context.Context, apix.Call, T) (any, error)) apix.HandlerFunc {
	return apix.Typed(decode, func(ctx context.Context, c apix.Call, r T) (any, error) {
		result, err := run(ctx, c, r)
		switch {
		case errors.Is(err, ErrMissing):
			return nil, &apix.Error{Status: 404, Reason: "content_missing", Detail: missing}
		case errors.Is(err, ErrRecap):
			return nil, &apix.Error{Status: 503, Reason: "content_unavailable", Detail: "Daily recap data is temporarily unavailable"}
		case errors.Is(err, ErrUnavailable):
			return nil, &apix.Error{Status: 503, Reason: "content_unavailable", Detail: "User content unavailable"}
		default:
			return result, err
		}
	}, func(result any) apix.Output { return apix.Output{Body: result} })
}

func record(run func(context.Context, apix.Call, string) (Record, error)) func(context.Context, apix.Call, string) (any, error) {
	return func(ctx context.Context, c apix.Call, id string) (any, error) { return run(ctx, c, id) }
}
func listRecaps(s Recaps) func(context.Context, apix.Call, Page) (any, error) {
	return func(ctx context.Context, c apix.Call, p Page) (any, error) {
		rows, err := s.Recaps(ctx, c, p)
		return Record{"summaries": rows}, err
	}
}
func status(value string) Record               { return Record{"status": value} }
func statusResponse(value string) Record       { return Record{"status": value, "message": nil} }
func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }
func path(name string) func(apix.Input) (string, *apix.Error) {
	return func(in apix.Input) (string, *apix.Error) { return in.Path(name), nil }
}

func last(in apix.Input, name string) (string, bool) {
	values := in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}
func invalid(where, name, kind string, value any) *apix.Error {
	loc := []any{where}
	if name != "" {
		loc = append(loc, name)
	}
	return apix.Invalid(apix.Issue{Type: kind, Loc: loc, Input: value, Msg: "Invalid value"})
}
func required(name string) func(apix.Input) (string, *apix.Error) {
	return func(in apix.Input) (string, *apix.Error) {
		value, ok := last(in, name)
		if !ok {
			return "", invalid("query", name, "missing", nil)
		}
		return value, nil
	}
}
func number(in apix.Input, name string, fallback int64) (int64, *apix.Error) {
	value, ok := last(in, name)
	if !ok {
		return fallback, nil
	}
	n, err := strconv.ParseInt(strings.TrimSpace(value), 10, 64)
	if err != nil {
		return 0, invalid("query", name, "int_parsing", value)
	}
	return n, nil
}
func rating(idKey string) func(apix.Input) (Rating, *apix.Error) {
	return func(in apix.Input) (Rating, *apix.Error) {
		id, err := required(idKey)(in)
		if err != nil {
			return Rating{}, err
		}
		if _, ok := last(in, "value"); !ok {
			return Rating{}, invalid("query", "value", "missing", nil)
		}
		value, err := number(in, "value", 0)
		reason, _ := last(in, "reason")
		r := Rating{ID: id, Value: value, Reason: reason}
		if idKey == "message_id" {
			r.Version, r.Build = in.Header("X-App-Version"), in.Header("X-App-Build")
		}
		return r, err
	}
}

type edit struct{ id, value string }

func change(name string) func(apix.Input) (edit, *apix.Error) {
	return func(in apix.Input) (edit, *apix.Error) {
		v, e := required("value")(in)
		return edit{in.Path(name), v}, e
	}
}
func page(search bool) func(apix.Input) (Page, *apix.Error) {
	return func(in apix.Input) (Page, *apix.Error) {
		var p Page
		fallback, ceiling := int64(30), int64(100)
		if search {
			fallback, ceiling = 10, 50
			q, e := required("query")(in)
			if e != nil {
				return p, e
			}
			if q == "" {
				return p, invalid("query", "query", "string_too_short", q)
			}
			p.Query = q
		}
		limit, e := number(in, "limit", fallback)
		if e != nil {
			return p, e
		}
		if limit < 1 {
			return p, invalid("query", "limit", "greater_than_equal", limit)
		}
		if limit > ceiling {
			return p, invalid("query", "limit", "less_than_equal", limit)
		}
		p.Limit = int(limit)
		if search {
			return p, nil
		}
		return withOffset(in, p)
	}
}

func withOffset(in apix.Input, p Page) (Page, *apix.Error) {
	offset, e := number(in, "offset", 0)
	if e != nil {
		return p, e
	}
	if offset < 0 {
		return p, invalid("query", "offset", "greater_than_equal", offset)
	}
	p.Offset = int(offset)
	return p, nil
}

type personRequest struct {
	id      string
	options PersonOptions
}

func peopleOptions(list bool) func(apix.Input) (personRequest, *apix.Error) {
	return func(in apix.Input) (personRequest, *apix.Error) {
		r := personRequest{options: PersonOptions{Speech: list}}
		if !list {
			r.id = in.Path("person_id")
		}
		for _, name := range []string{"include_speech_samples", "include_stats"} {
			if name == "include_stats" && !list {
				break
			}
			raw, ok := last(in, name)
			if !ok {
				continue
			}
			var value bool
			switch strings.ToLower(raw) {
			case "1", "true", "t", "on", "yes", "y":
				value = true
			case "0", "false", "f", "off", "no", "n":
			default:
				return r, invalid("query", name, "bool_parsing", raw)
			}
			if name == "include_stats" {
				r.options.Stats = value
			} else {
				r.options.Speech = value
			}
		}
		return r, nil
	}
}

func bodyObject(in apix.Input) (map[string]json.RawMessage, *apix.Error) {
	var result map[string]json.RawMessage
	if err := json.Unmarshal(in.Body, &result); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return nil, apix.BadJSON(syntax.Offset - 1)
		}
		return nil, invalid("body", "", "model_attributes_type", nil)
	}
	if result == nil {
		return nil, invalid("body", "", "missing", nil)
	}
	return result, nil
}
func readField[T any](body map[string]json.RawMessage, name, kind string) (T, *apix.Error) {
	var v *T
	raw, ok := body[name]
	if !ok {
		return *new(T), invalid("body", name, "missing", nil)
	}
	if err := json.Unmarshal(raw, &v); err != nil || v == nil {
		var input any
		if err := json.Unmarshal(raw, &input); err != nil {
			input = nil
		}
		return *new(T), invalid("body", name, kind, input)
	}
	return *v, nil
}
func personName(in apix.Input) (string, *apix.Error) {
	body, e := bodyObject(in)
	if e != nil {
		return "", e
	}
	name, e := readField[string](body, "name", "string_type")
	if e != nil {
		return "", e
	}
	n := utf8.RuneCountInString(name)
	if n < 2 {
		return "", invalid("body", "name", "string_too_short", name)
	}
	if n > 40 {
		return "", invalid("body", "name", "string_too_long", name)
	}
	return name, nil
}
func profilePatch(in apix.Input) (Record, *apix.Error) {
	body, e := bodyObject(in)
	if e != nil {
		return nil, e
	}
	out := Record{}
	for _, field := range []string{"profile_text", "generated_at", "data_sources_used", "source"} {
		raw, ok := body[field]
		if !ok || string(raw) == "null" {
			continue
		}
		value, e := profileValue(body, field)
		if e != nil {
			return nil, e
		}
		out[field] = value
	}
	return out, nil
}
func profileValue(body map[string]json.RawMessage, field string) (any, *apix.Error) {
	if field == "data_sources_used" {
		n, e := readField[int64](body, field, "int_parsing")
		if e != nil {
			return nil, e
		}
		if n < 0 {
			return nil, invalid("body", field, "greater_than_equal", n)
		}
		return n, nil
	}
	value, e := readField[string](body, field, "string_type")
	if e != nil {
		return nil, e
	}
	switch field {
	case "profile_text":
		if utf8.RuneCountInString(value) > 50000 {
			return nil, invalid("body", field, "string_too_long", value)
		}
	case "source":
		if value != "user_edit" && value != "exploration" {
			return nil, invalid("body", field, "literal_error", value)
		}
	}
	return value, nil
}

func profileOutput(r Record, err error) (any, error) {
	if r == nil {
		return r, err
	}
	return Record{"profile_text": r["profile_text"], "generated_at": r["generated_at"], "data_sources_used": r["data_sources_used"], "source": r["source"], "refreshed_at": r["refreshed_at"]}, err
}

func decodeUsage(in apix.Input, now time.Time) (Usage, *apix.Error) {
	body, e := bodyObject(in)
	u := Usage{Counters: map[string]int64{}}
	if e != nil {
		return u, e
	}
	for _, field := range []struct {
		name string
		dest *string
	}{{"date", &u.Date}, {"timezone", &u.Zone}, {"client_device_id", &u.Device}} {
		value, e := readField[string](body, field.name, "string_type")
		if e != nil {
			return u, e
		}
		*field.dest = value
	}
	day, err := time.Parse(time.DateOnly, u.Date)
	if err != nil || day.Format(time.DateOnly) != u.Date {
		return u, invalid("body", "date", "value_error", u.Date)
	}
	loc, err := time.LoadLocation(u.Zone)
	if err != nil || u.Zone == "" || u.Zone == "Local" {
		return u, invalid("body", "timezone", "value_error", u.Zone)
	}
	local := now.In(loc)
	today := time.Date(local.Year(), local.Month(), local.Day(), 0, 0, 0, 0, time.UTC)
	if delta := day.Sub(today); delta < -48*time.Hour || delta > 48*time.Hour {
		return u, invalid("body", "", "value_error", nil)
	}
	if strings.TrimSpace(u.Device) == "" || strings.Contains(u.Device, "/") || utf8.RuneCountInString(u.Device) > 200 {
		return u, invalid("body", "client_device_id", "value_error", u.Device)
	}
	for _, field := range []struct {
		name string
		max  int64
	}{
		{"watching_seconds", 86400}, {"listening_seconds", 86400}, {"proactive_cards_shown", 10000}, {"proactive_cards_acted", 10000}, {"ptt_turns", 10000},
	} {
		value, e := readField[int64](body, field.name, "int_type")
		if e != nil {
			return u, e
		}
		if value < 0 {
			return u, invalid("body", field.name, "greater_than_equal", value)
		}
		if value > field.max {
			return u, invalid("body", field.name, "less_than_equal", value)
		}
		u.Counters[field.name] = value
	}
	return u, nil
}
