package reviewstore_test

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestReviewChangesKeepsStrictSourceChecks(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "left", "right")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "left", 0, "Red kite", "Red balloon")))
	b.row(t, journalOwner, "kept", b.now, seal(t, b.correction(t, "card", "kept", "right", 1, "Blue sail", "Blue boat")))
	handler := apitest.Open(t, review.ChangesUnit(b.store, nil, true, true), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	check := func(visible bool) {
		t.Helper()
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/review/changes", nil)
		req.Header.Set("Authorization", apitest.Bearer(journalOwner))
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		body := res.Body.String()
		if res.Code != 200 || strings.Contains(body, "Red") != visible || strings.Contains(body, "Blue") != visible {
			t.Fatalf("visibility %t, got %d %s", visible, res.Code, body)
		}
	}
	check(true)
	end := b.now.Add(10 * time.Second)
	source := map[string]any{"recording": false, "started_at": b.now, "finished_at": end,
		"claims":        []any{map[string]any{"conversation_id": "card", "start": b.now, "end": end}},
		"deleted_spans": []any{map[string]any{"start": b.now, "end": end.Add(-time.Second)}},
	}
	b.seed(t, journalRoot+"conversations/card-one", source)
	check(false)
	b.card(t, "card", "left", "right")
	b.seed(t, journalRoot+"deleted_conversations/card", map[string]any{"deleted_at": b.now})
	check(false)
}
