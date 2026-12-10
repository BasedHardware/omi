package appscatalog

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The request headers the payment-link projection reads.
const (
	headerPlatform = "X-App-Platform"
	headerBuild    = "X-App-Build"
)

// query reads query parameters and collects every refusal, in declaration order, as
// FastAPI reports them.
type query struct {
	in     apix.Input
	issues []apix.Issue
}

// last returns a parameter's last value, as Starlette does for a repeated parameter.
func (q *query) last(name string) (value string, present bool) {
	values := q.in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

func (q *query) refuse(issue *rules.Issue) {
	q.issues = append(q.issues, apix.Issue{
		Type: issue.Type, Loc: []any{"query", issue.Field}, Msg: issue.Type, Input: issue.Input,
	})
}

func (q *query) text(name string) *string {
	value, present := q.last(name)
	if !present {
		return nil
	}
	return &value
}

func (q *query) whole(name string, fallback int, lowest, highest rules.Bound) int {
	raw, present := q.last(name)
	if !present {
		return fallback
	}
	value, issue := rules.QueryInt(name, raw, lowest, highest)
	if issue != nil {
		q.refuse(issue)
	}
	return value
}

func (q *query) flag(name string) *bool {
	raw, present := q.last(name)
	if !present {
		return nil
	}
	value, issue := rules.QueryBool(name, raw)
	if issue != nil {
		q.refuse(issue)
		return nil
	}
	return &value
}

func (q *query) flagOr(name string, fallback bool) bool {
	if value := q.flag(name); value != nil {
		return *value
	}
	return fallback
}

func (q *query) float(name string, lowest, highest rules.Bound) *float64 {
	raw, present := q.last(name)
	if !present {
		return nil
	}
	value, issue := rules.QueryFloat(name, raw, lowest, highest)
	if issue != nil {
		q.refuse(issue)
		return nil
	}
	return &value
}

func (q *query) refusal() *apix.Error {
	if len(q.issues) == 0 {
		return nil
	}
	return apix.Invalid(q.issues...)
}

func (q *query) paging() (offset, limit int) {
	const defaultLimit, maxLimit = 20, 100
	offset = q.whole("offset", 0, rules.Limit(0), rules.Bound{})
	limit = q.whole("limit", defaultLimit, rules.Limit(1), rules.Limit(maxLimit))
	return offset, limit
}

func client(in apix.Input) clientBuild {
	return clientBuild{platform: in.Header(headerPlatform), build: in.Header(headerBuild)}
}

func decodeNothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

// decodeList decodes a flat list request; include_reviews defaults to reviewsDefault.
func decodeList(reviewsDefault bool) func(apix.Input) (listRequest, *apix.Error) {
	return func(in apix.Input) (listRequest, *apix.Error) {
		q := &query{in: in}
		request := listRequest{reviews: q.flagOr("include_reviews", reviewsDefault), client: client(in)}
		return request, q.refusal()
	}
}

// decodeClient decodes a request that carries only the client's build headers.
func decodeClient(in apix.Input) (listRequest, *apix.Error) {
	return listRequest{client: client(in)}, nil
}

func decodeCatalog(in apix.Input) (catalogRequest, *apix.Error) {
	q := &query{in: in}
	request := catalogRequest{capability: text(q.text("capability")), category: text(q.text("category"))}
	request.offset, request.limit = q.paging()
	request.reviews = q.flagOr("include_reviews", false)
	return request, q.refusal()
}

func decodeGrouped(in apix.Input) (groupedRequest, *apix.Error) {
	q := &query{in: in}
	request := groupedRequest{capability: in.Path("capability_id"), reviews: q.flagOr("include_reviews", true)}
	return request, q.refusal()
}

func decodeSearch(in apix.Input) (searchRequest, *apix.Error) {
	const maxRating = 5
	q := &query{in: in}
	request := searchRequest{
		query: q.text("q"), category: q.text("category"),
		rating: q.float("rating", rules.Limit(0), rules.Limit(maxRating)), capability: q.text("capability"),
		sort: q.text("sort"), mine: q.flag("my_apps"), installed: q.flag("installed_apps"),
	}
	request.offset, request.limit = q.paging()
	return request, q.refusal()
}

func decodeDetail(in apix.Input) (detailRequest, *apix.Error) {
	return detailRequest{id: in.Path("app_id"), client: client(in)}, nil
}

func decodeAppID(in apix.Input) (string, *apix.Error) { return in.Path("app_id"), nil }
