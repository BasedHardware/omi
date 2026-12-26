package memories

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// SearchQuery keeps timezone validation after authorization, as on the product route.
type SearchQuery struct {
	Query         string
	Limit, Offset int
	Naive         bool
}

// SearchPage carries a filtered page and the authorization observations for this request.
type SearchPage struct {
	Body      map[string]any
	Truncated bool
}

// SearchReader reads the default Omi chat view.
type SearchReader interface {
	Search(context.Context, apix.Call, SearchQuery) (SearchPage, error)
}

// SearchUnit serves the default product search.
func SearchUnit(reader SearchReader) apix.Unit {
	p := apix.FirstPartyReadPolicy(apix.DomainMemories, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	p.AuthActivity = apix.AuthWithActivityHooks
	r := apix.Route{Method: "GET", Pattern: "/memory/search", Policy: p, Handle: apix.Typed(searchQuery, reader.Search, func(page SearchPage) apix.Output {
		out := apix.Output{Body: page.Body}
		if page.Truncated {
			out.Header = map[string]string{"X-Omi-List-Truncated": "true"}
		}
		return out
	})}
	return apix.Unit{Name: "memory-search", Reasons: Reasons(), Routes: []apix.Route{r}}
}

func searchQuery(in apix.Input) (SearchQuery, *apix.Error) {
	q := SearchQuery{Limit: 100}
	q.Query, _ = apix.QueryString(in, "query")
	var issues []apix.Issue
	for _, key := range []string{"limit", "offset"} {
		if len(in.Query(key)) == 0 {
			continue
		}
		n, bad := apix.QueryInt(in, key)
		issues = append(issues, bad...)
		if key == "limit" {
			q.Limit = n
		} else {
			q.Offset = n
		}
	}
	q.Naive, issues = queryAnchor(in, issues)
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	if q.Limit < 1 || q.Limit > 500 {
		return q, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "limit must be between 1 and 500"}
	}
	if q.Offset < 0 {
		return q, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "offset must be non-negative"}
	}
	return q, nil
}
