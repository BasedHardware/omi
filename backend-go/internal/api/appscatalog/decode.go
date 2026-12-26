package appscatalog

import (
	"strconv"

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
	issues []queryIssue
}

// last returns a parameter's last value, as Starlette does for a repeated parameter.
func (q *query) last(name string) (value string, present bool) {
	values := q.in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

// FastAPI includes constraint metadata on bound errors.
type queryIssue struct {
	Type    string         `json:"type"`
	Loc     []any          `json:"loc"`
	Msg     string         `json:"msg"`
	Input   any            `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}

func (q *query) add(issue apix.Issue) {
	q.issues = append(q.issues, queryIssue{Type: issue.Type, Loc: issue.Loc, Msg: issue.Msg, Input: issue.Input})
}

func (q *query) refuse(issue *rules.Issue, lowest, highest rules.Bound, decimal bool) {
	bound := func(n int) any {
		if decimal {
			return apix.Float(n)
		}
		return n
	}
	problem := queryIssue{Type: issue.Type, Loc: []any{"query", issue.Field}, Input: issue.Input}
	switch issue.Type {
	case "greater_than_equal":
		n := int(lowest.Value)
		problem.Msg = "Input should be greater than or equal to " + strconv.Itoa(n)
		problem.Context = map[string]any{"ge": bound(n)}
	case "less_than_equal":
		n := int(highest.Value)
		problem.Msg = "Input should be less than or equal to " + strconv.Itoa(n)
		problem.Context = map[string]any{"le": bound(n)}
	default:
		problem.Msg = "Input should be a valid number, unable to parse string as a number"
	}
	q.issues = append(q.issues, problem)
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
	value, issues := apix.QueryInt(q.in, name)
	if len(issues) != 0 {
		q.add(issues[0])
		return 0
	}
	if issue := rules.CheckBounds(name, raw, float64(value), lowest, highest); issue != nil {
		q.refuse(issue, lowest, highest, false)
		return 0
	}
	return value
}

func (q *query) flag(name string) *bool {
	if len(q.in.Query(name)) == 0 {
		return nil
	}
	value, issues := apix.QueryBool(q.in, name)
	if len(issues) != 0 {
		q.add(issues[0])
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
		q.refuse(issue, lowest, highest, true)
		return nil
	}
	return &value
}

func (q *query) refusal() *apix.Error {
	if len(q.issues) == 0 {
		return nil
	}
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: q.issues}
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
