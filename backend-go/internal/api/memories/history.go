package memories

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// HistoryQuery uses either keyset or offset paging.
type HistoryQuery struct {
	Limit, Offset int
	Cursor        string
}

// HistoryPage carries a continuation only when another bounded window is available.
type HistoryPage struct {
	Rows      []map[string]any
	Truncated bool
	Cursor    string
}

// HistoryReader returns canonical history after source visibility checks.
type HistoryReader interface {
	LedgerHistory(context.Context, apix.Call, HistoryQuery) (HistoryPage, error)
}

// HistoryFailure covers unreadable ledger rows and source checks.
const HistoryFailure apix.Reason = "history_unavailable"

// HistoryUnit keeps admission activity separate from the graduated review route.
func HistoryUnit(reader HistoryReader) apix.Unit {
	r := apix.Route{Method: "GET", Pattern: "/v3/memories/ledger-history", Policy: apix.Policy{
		Effect: apix.EffectPureRead, AuthActivity: apix.AuthWithActivityHooks,
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		RateLimit: apix.NoRateLimit(), Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories,
	}, Handle: apix.Typed(historyQuery, reader.LedgerHistory, historyResponse)}
	return apix.Unit{Name: "memory-history", Reasons: Reasons(), Routes: []apix.Route{r}}
}

func historyQuery(in apix.Input) (HistoryQuery, *apix.Error) {
	q := HistoryQuery{Limit: 100}
	var issues []apix.Issue
	for _, key := range []string{"limit", "offset"} {
		if len(in.Query(key)) == 0 {
			continue
		}
		n, bad := apix.QueryInt(in, key)
		issues = append(issues, bad...)
		if key == "offset" {
			q.Offset = max(n, 0)
		} else if n != 0 {
			q.Limit = max(1, min(n, 500))
		}
	}
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	if values := in.Query("cursor"); len(values) > 0 {
		q.Cursor = values[len(values)-1]
		if q.Cursor != "" {
			q.Offset = 0
		}
	}
	if q.Offset > 5000-q.Limit {
		return q, &apix.Error{Status: 413, Reason: apix.ReasonInvalidRequest, Detail: "Ledger history pagination window exceeded"}
	}
	return q, nil
}

func historyResponse(p HistoryPage) apix.Output {
	headers := map[string]string{"Cache-Control": "no-store"}
	if p.Truncated {
		headers["X-Omi-List-Truncated"] = "true"
	}
	if p.Cursor != "" {
		headers["X-Omi-Memory-Next-Cursor"] = p.Cursor
	}
	return apix.Output{Body: p.Rows, Header: headers}
}
