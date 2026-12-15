package conversationviews

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Vectors from backend/utils/conversation_page_cursor.py encode_cursor with time.time patched
// to 1772357415.9 and the capture poll's query_scope for owner "owner-é".
func TestNextCursorMatchesPython(t *testing.T) {
	t.Parallel()
	s := New(nil, crypt.New("synthetic-fallback-secret-0123456789abcdef"))
	f := conversations.Filter{Now: time.Unix(1772357415, 900000000), Limit: 1, Statuses: []string{"in_progress"}}
	for _, tc := range []struct {
		nanos      int
		id, cursor string
	}{
		{0, "live", "SN03vgrNQKWJcXMOa-pTh3HM5LjIWW2pGH0PPisKDld7ImlkIjoibGl2ZSIsImlzc3VlZCI6MTc3MjM1NzQxNSwic2NvcGUiOiI1NWVjMjk3OWRhZDgxN2QyMTJkMThhNTE5NWEyNmRkM2VjMDFjOTJlMTY5YzU5YzQzODhkNmRkNWVlOTc1ZjVhIiwidHMiOiIyMDI2LTAzLTAxVDA5OjMwOjE1LjAwMDAwMFoiLCJ2IjoxfQ"},
		{123456000, `a"b`, "66u-qOmxdRFdwvQjC7mYopoDBCJBCAhWfZr2O9iWrQF7ImlkIjoiYVwiYiIsImlzc3VlZCI6MTc3MjM1NzQxNSwic2NvcGUiOiI1NWVjMjk3OWRhZDgxN2QyMTJkMThhNTE5NWEyNmRkM2VjMDFjOTJlMTY5YzU5YzQzODhkNmRkNWVlOTc1ZjVhIiwidHMiOiIyMDI2LTAzLTAxVDA5OjMwOjE1LjEyMzQ1NloiLCJ2IjoxfQ"},
		{500000000, "x😀", "HHA1O6BCffpRYI26KrncKWsSkXjla4RXk5PiFDL0E3N7ImlkIjoieFx1ZDgzZFx1ZGUwMCIsImlzc3VlZCI6MTc3MjM1NzQxNSwic2NvcGUiOiI1NWVjMjk3OWRhZDgxN2QyMTJkMThhNTE5NWEyNmRkM2VjMDFjOTJlMTY5YzU5YzQzODhkNmRkNWVlOTc1ZjVhIiwidHMiOiIyMDI2LTAzLTAxVDA5OjMwOjE1LjVaIiwidiI6MX0"},
	} {
		row := docstore.ScanRow{
			Path:   "users/owner-é/conversations/" + tc.id,
			Fields: map[string]any{"created_at": time.Date(2026, 3, 1, 9, 30, 15, tc.nanos, time.UTC)},
		}
		if got := s.nextCursor("owner-é", f, row); got != tc.cursor {
			t.Errorf("%s: cursor %s", tc.id, got)
		}
	}
	if got := s.nextCursor("owner-é", f, docstore.ScanRow{Path: "users/owner-é/conversations/x", Fields: map[string]any{}}); got != "" {
		t.Errorf("undated row minted %s", got)
	}
}
