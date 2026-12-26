package convwrite

import (
	"context"
	"errors"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Home errors distinguish account admission, projection readiness and cursor validation.
var (
	ErrHomeOff     = errors.New("home feed disabled")
	ErrUnavailable = errors.New("home account unavailable")
	ErrPrepare     = errors.New("home_feed_preparation_required")
	ErrCursor      = errors.New("invalid home cursor")
	ErrClock       = errors.New("home_feed_unknown_recorded_time")
)

// Feed is one page of compact cards. A supplied empty cursor is invalid.
type Feed struct {
	Limit  int
	Cursor *string
}

func decodeFeed(in apix.Input) (Feed, *apix.Error) {
	q := Feed{Limit: 50}
	var issues []apix.Issue
	if len(in.Query("limit")) > 0 {
		q.Limit, issues = pageLimit(in)
	}
	if raw, bad := apix.QueryString(in, "cursor"); bad == nil {
		q.Cursor = &raw
		if utf8.RuneCountInString(raw) > 4096 {
			issues = append(issues, apix.Issue{Loc: []any{"query", "cursor"}, Input: raw, Type: "string_too_long", Msg: "String should have at most 4096 characters", Context: map[string]any{"max_length": 4096}})
		}
	}
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	return q, nil
}

func homeRoutes(w Writer, p apix.Policy) []apix.Route {
	body := func(out map[string]any) apix.Output { return apix.Output{Body: out} }
	read := apix.Typed(decodeFeed, func(ctx context.Context, c apix.Call, q Feed) (map[string]any, error) {
		out, err := w.Feed(ctx, c, q)
		return out, homeError(err)
	}, body)
	prepare := apix.Typed(func(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }, func(ctx context.Context, c apix.Call, _ struct{}) (map[string]any, error) {
		out, err := w.PrepareFeed(ctx, c)
		return out, homeError(err)
	}, body)
	write := p
	write.RateLimit = apix.RateLimit{Name: "home:prepare", Subject: apix.SubjectUID, Max: 12, Window: time.Minute, Outage: apix.OutageAllow}
	return []apix.Route{{Method: "GET", Pattern: "/v1/home/feed", Policy: p, Handle: read}, {Method: "POST", Pattern: "/v1/home/feed/prepare", Policy: write, Handle: prepare}}
}

func homeError(err error) error {
	const reason = "home_feed"
	switch {
	case err == nil:
		return nil
	case errors.Is(err, ErrHomeOff):
		return &apix.Error{Status: 404, Reason: reason, Detail: "Home feed is unavailable"}
	case errors.Is(err, ErrUnavailable):
		return &apix.Error{Status: 403, Reason: reason, Detail: "Home feed account unavailable"}
	case errors.Is(err, ErrCursor):
		return &apix.Error{Status: 422, Reason: reason, Detail: "Invalid Home feed cursor"}
	case errors.Is(err, ErrPrepare), errors.Is(err, ErrClock):
		return &apix.Error{Status: 409, Reason: reason, Detail: err.Error()}
	default:
		return editError(err)
	}
}
