package memories

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// QueueQuery selects the ranked page and the matching legacy cursor.
type QueueQuery struct {
	Status string
	Limit  int
}

// QueueStore returns projected records after repairing stale and unranked rows.
type QueueStore interface {
	ReviewQueue(context.Context, apix.Call, QueueQuery) ([]map[string]any, error)
}

// QueueUnit requires the full binding because the GET performs versioned repairs.
func QueueUnit(store QueueStore) apix.Unit {
	r := apix.Route{Method: "GET", Pattern: "/v3/memories/review-queue", Policy: apix.Policy{
		Effect: apix.EffectMutation, AuthActivity: apix.AuthWithActivityHooks,
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		RateLimit: apix.RateLimit{Name: "memories:review", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow},
		Surface:   apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories,
	}, Handle: apix.Typed(queueQuery, store.ReviewQueue, func(rows []map[string]any) apix.Output { return apix.Output{Body: rows} })}
	return apix.Unit{Name: "memory-queue", Reasons: Reasons(), Routes: []apix.Route{r}}
}

func queueQuery(in apix.Input) (QueueQuery, *apix.Error) {
	q := QueueQuery{Status: "pending", Limit: 100}
	if status, bad := apix.QueryString(in, "status"); bad == nil {
		q.Status = status
	}
	if raw, bad := apix.QueryString(in, "limit"); bad == nil {
		n, issues := apix.QueryInt(in, "limit")
		if len(issues) > 0 {
			return q, apix.Invalid(issues...)
		}
		if n < 1 {
			return q, apix.Invalid(apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "greater_than_equal", Msg: "Input should be greater than or equal to 1", Context: map[string]any{"ge": 1}})
		}
		if n > 500 {
			return q, apix.Invalid(apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "less_than_equal", Msg: "Input should be less than or equal to 500", Context: map[string]any{"le": 500}})
		}
		q.Limit = n
	}
	return q, nil
}
