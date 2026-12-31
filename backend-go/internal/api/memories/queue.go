package memories

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ReviewQuery selects one status or, for an empty status, the entire queue.
type ReviewQuery struct {
	Status string
	Limit  int
}

// ReviewQueue returns visible items and maintains their persisted projections.
type ReviewQueue interface {
	ListReviews(context.Context, apix.Call, ReviewQuery) ([]map[string]any, error)
}

// ReviewQueueUnit repairs stale candidates and tracks sparse rows even on GET.
func ReviewQueueUnit(store ReviewQueue) apix.Unit {
	p := apix.FirstPartyReadPolicy(apix.DomainMemories, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		apix.RateLimit{Name: "memories:review", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow})
	p.Effect = apix.EffectMutation
	p.AuthActivity = apix.AuthWithActivityHooks
	const unavailable apix.Reason = "review_queue_unavailable"
	list := func(ctx context.Context, call apix.Call, q ReviewQuery) ([]map[string]any, error) {
		rows, err := store.ListReviews(ctx, call, q)
		if err != nil {
			return nil, &apix.Error{Status: 503, Reason: unavailable, Header: map[string]string{"Retry-After": "2"},
				Detail: map[string]string{"code": "conversation_processing_retryable", "message": "Conversation processing is temporarily unavailable. Please retry."}}
		}
		return rows, nil
	}
	r := apix.Route{Method: "GET", Pattern: "/v3/memories/review-queue", Policy: p,
		Handle: apix.Typed(reviewQuery, list, func(rows []map[string]any) apix.Output { return apix.Output{Body: rows} })}
	return apix.Unit{Name: "memory-review-writes", Reasons: []apix.Reason{unavailable}, Routes: []apix.Route{r}}
}

func reviewQuery(in apix.Input) (ReviewQuery, *apix.Error) {
	q := ReviewQuery{Status: "pending", Limit: 100}
	if status, issues := apix.QueryString(in, "status"); len(issues) == 0 {
		q.Status = status
	}
	raw, missing := apix.QueryString(in, "limit")
	if len(missing) > 0 {
		return q, nil
	}
	n, issues := apix.QueryInt(in, "limit")
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	if n < 1 || n > 500 {
		issue := apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "greater_than_equal", Msg: "Input should be greater than or equal to 1", Context: map[string]any{"ge": 1}}
		if n > 500 {
			issue.Type = "less_than_equal"
			issue.Msg = "Input should be less than or equal to 500"
			issue.Context = map[string]any{"le": 500}
		}
		return q, apix.Invalid(issue)
	}
	q.Limit = n
	return q, nil
}
