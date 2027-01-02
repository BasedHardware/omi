package actionitems

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type previewShares struct {
	Shares
	rows []rules.Fields
}

func (s previewShares) GetShare(context.Context, apix.Call, string) (Share, bool) {
	return Share{UID: "sharer", DisplayName: "Sam", TaskIDs: make([]string, len(s.rows))}, true
}

func (s previewShares) ReadGranted(context.Context, apix.Call, string, Share) ([]rules.Fields, error) {
	return s.rows, nil
}

func TestSharePreviewWithNothingToShow(t *testing.T) {
	t.Parallel()
	const locked = "All shared tasks are locked. A paid plan is required."
	lockedRow := rules.Fields{"description": "locked", "is_locked": true}
	deletedRow := rules.Fields{"description": "deleted", "deleted": true}
	for name, tc := range map[string]struct {
		rows   []rules.Fields
		status int
		detail string
		count  int
	}{
		"one locked":         {rows: []rules.Fields{lockedRow}, status: 402, detail: locked},
		"locked and deleted": {rows: []rules.Fields{lockedRow, deletedRow}, status: 402, detail: locked},
		"all deleted":        {rows: []rules.Fields{deletedRow, nil}, status: 404, detail: "Share link expired or not found"},
		"unlocked and locked": {
			rows: []rules.Fields{{"description": "open"}, lockedRow}, status: 200, count: 1,
		},
	} {
		u := unit{p: Ports{Shares: previewShares{rows: tc.rows}}}
		var routes []apix.Route
		for _, route := range u.routes() {
			if route.Method == http.MethodGet && route.Pattern == "/v1/action-items/shared/{token}" {
				routes = append(routes, route)
			}
		}
		kit := apitest.Open(t, apix.Unit{Name: "action-items", Reasons: Reasons(), Routes: routes},
			apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
		rec := httptest.NewRecorder()
		kit.Handler().ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/action-items/shared/token", nil))
		var body struct {
			Detail string `json:"detail"`
			Count  int    `json:"count"`
			Tasks  []any  `json:"tasks"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("%s: %v: %s", name, err, rec.Body)
		}
		if rec.Code != tc.status || body.Detail != tc.detail || body.Count != tc.count || len(body.Tasks) != tc.count {
			t.Errorf("%s: %d %s, want %d %q with %d tasks", name, rec.Code, rec.Body, tc.status, tc.detail, tc.count)
		}
	}
}
