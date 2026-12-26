package convwrite

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Search retains date strings until the speaker check has passed.
type Search struct {
	Query, Speaker, Start, End string
	Page, PerPage              int
	Discarded                  bool
}

// Page exposes a lookahead, not an exact count.
type Page struct {
	Items   []json.RawMessage `json:"items"`
	Total   int               `json:"total_pages"`
	Current int               `json:"current_page"`
	PerPage int               `json:"per_page"`
	Partial bool              `json:"-"`
}

// Search failures preserve the order of person and date checks.
var (
	ErrSpeaker = errors.New("speaker not found")
	ErrStart   = errors.New("invalid start_date")
	ErrEnd     = errors.New("invalid end_date")
	ErrSearch  = errors.New("search unavailable")
)

func decodeSearch(in apix.Input) (Search, *apix.Error) {
	var v any
	if len(in.Body) > 0 && json.Unmarshal(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf}), &v) != nil {
		v = string(in.Body)
	}
	q := Search{Discarded: true}
	if v == nil {
		return q, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var issues bodyIssues
	m := issues.object(v)
	if _, ok := m["query"]; ok {
		issues.text(m, "query", 0)
	}
	q.Query = description(m, "query")
	if m["page"] != nil {
		q.Page = issues.index(m["page"], "page")
	}
	if m["per_page"] != nil {
		q.PerPage = issues.index(m["per_page"], "per_page")
	}
	if val, ok := m["include_discarded"]; ok {
		q.Discarded = val != nil && issues.boolean(val, "include_discarded")
	}
	for _, k := range []string{"start_date", "end_date", "speaker_id"} {
		if m[k] != nil {
			issues.text(m, k, 0)
		}
	}
	if len(issues) != 0 {
		return q, apix.Invalid(issues...)
	}
	q.Start, q.End, q.Speaker = description(m, "start_date"), description(m, "end_date"), description(m, "speaker_id")
	q.Page = max(q.Page, 1)
	if q.PerPage == 0 {
		q.PerPage = 10
	}
	q.PerPage = max(1, min(q.PerPage, 250))
	return q, nil
}

func search(r Reader) apix.HandlerFunc {
	return apix.Typed(decodeSearch, func(ctx context.Context, c apix.Call, q Search) (Page, error) {
		ctx, cancel := context.WithTimeout(ctx, 5750*time.Millisecond)
		defer cancel()
		p, err := r.Search(ctx, c, q)
		const reason = "conversation_search"
		switch {
		case err == nil:
			return p, nil
		case errors.Is(err, ErrSpeaker):
			return p, &apix.Error{Reason: reason, Status: 404, Detail: "Speaker not found"}
		case errors.Is(err, ErrStart), errors.Is(err, ErrEnd):
			key := "start_date"
			if errors.Is(err, ErrEnd) {
				key = "end_date"
			}
			return p, &apix.Error{Reason: reason, Status: 400, Detail: "Invalid " + key + "; expected an ISO 8601 datetime string"}
		case errors.Is(err, ErrSearch):
			return p, &apix.Error{Reason: reason, Status: 503, Detail: "Search temporarily unavailable"}
		case errors.Is(err, context.DeadlineExceeded), errors.Is(err, ErrMarkers):
			return p, &apix.Error{Reason: reason, Status: 503, Detail: "Search temporarily unavailable", Header: map[string]string{"Retry-After": "2"}}
		default:
			return p, editError(err)
		}
	}, func(p Page) apix.Output {
		out := apix.Output{Body: p}
		if p.Partial {
			out.Header = map[string]string{"X-Omi-List-Truncated": "true"}
		}
		return out
	})
}
