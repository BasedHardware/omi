package mcpkeys

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path"
	"slices"
	"strings"
	"testing"
	"time"

	items "github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type emulatorPorts struct {
	documents *docstore.Store
}

func (s emulatorPorts) StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]mcprest.Document, error) {
	scan := docstore.GroupScan{Collection: "goals", FullDocument: true, Limit: 500}
	if !includeInactive {
		scan.Filters = []docstore.Filter{{Field: "is_active", Operator: "==", Value: true}}
	}
	rows, err := s.scan(ctx, call, scan, 0)
	if err != nil {
		return nil, err
	}
	stored := make([]rules.StoredGoal, 0, len(rows))
	for _, row := range rows {
		stored = append(stored, rules.StoredGoal{ID: path.Base(row.Path), Fields: row.Fields})
	}
	return rules.NormalizeStoredGoals(stored, includeInactive), nil
}

func (s emulatorPorts) List(ctx context.Context, call apix.Call, q mcprest.ListQuery) ([]mcprest.Document, error) {
	parent, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return nil, err
	}
	need, window := items.Demand(q.Limit, q.Offset)
	var rows []mcprest.Document
	err = s.documents.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		ranked, listErr := listBuckets(tx, parent, q, need)
		if listErr != nil {
			return listErr
		}
		rows = nil
		for _, row := range items.Window(ranked, q.Offset, window) {
			row.Fields["id"] = row.ID
			rows = append(rows, row.Fields)
		}
		return nil
	})
	return rows, err
}

// Exercise the shared ranking rules in one snapshot. The emulator always
// scans the bounded legacy prefix when short, omitting the count optimization.
func listBuckets(tx *docstore.Tx, parent docstore.Ref, q mcprest.ListQuery, need int) ([]items.Row, error) {
	scan := func(completed *bool, bound int) ([]items.Row, error) {
		query := docstore.GroupScan{Collection: "action_items", Fields: items.ListProjection(), Limit: min(bound, 500)}
		if completed != nil {
			query.Filters = append(query.Filters, docstore.Filter{Field: "completed", Operator: "==", Value: *completed})
		}
		if q.DueStart != nil {
			query.Filters = append(query.Filters, docstore.Filter{Field: "due_at", Operator: ">=", Value: *q.DueStart})
		}
		if q.DueEnd != nil {
			query.Filters = append(query.Filters, docstore.Filter{Field: "due_at", Operator: "<=", Value: *q.DueEnd})
		}
		if q.DueStart != nil || q.DueEnd != nil {
			query.Orders = []docstore.ScanOrder{{Field: "due_at"}}
		}
		fetched, err := scanPages(tx, parent, query, bound)
		if err != nil {
			return nil, err
		}
		rows := make([]items.Row, 0, len(fetched))
		for _, row := range fetched {
			rows = append(rows, items.Row{ID: path.Base(row.Path), Fields: items.Normalize(row.Fields)})
		}
		return items.Live(rows), nil
	}
	completed := q.Completed != nil && *q.Completed
	rows, err := scan(&completed, items.ScanBudget(need))
	if err != nil {
		return nil, err
	}
	rows = items.Rank(rows, need)
	if q.Completed != nil || len(rows) == need {
		return rows, nil
	}
	legacy, err := scan(nil, items.LegacyScanBudget(need))
	if err != nil {
		return nil, err
	}
	rows = items.MergeLegacy(rows, legacy, need)
	if len(rows) == need {
		return rows, nil
	}
	completed = true
	done, err := scan(&completed, items.ScanBudget(need-len(rows)))
	if err != nil {
		return nil, err
	}
	return items.Join(rows, items.Rank(done, need-len(rows))), nil
}

func actionRows(fetched []docstore.ScanRow) []mcprest.Document {
	rows := make([]mcprest.Document, 0, len(fetched))
	for _, row := range fetched {
		fields := row.Fields
		fields["id"] = path.Base(row.Path)
		rows = append(rows, fields)
	}
	return rows
}

func (s emulatorPorts) SyncPage(ctx context.Context, call apix.Call, since time.Time, after *mcprest.Keyset, limit int) ([]mcprest.Document, *mcprest.Keyset, error) {
	scan := docstore.GroupScan{
		Collection: "action_items", Fields: items.ListProjection(), Limit: min(limit+1, 500),
		Filters: []docstore.Filter{{Field: "updated_at", Operator: ">=", Value: since}},
		Orders:  []docstore.ScanOrder{{Field: "updated_at"}},
	}
	if after != nil {
		scan.After = []any{after.At}
		scan.AfterPath = "users/" + call.Tenant() + "/action_items/" + after.ID
	}
	fetched, err := s.scan(ctx, call, scan, limit+1)
	if err != nil {
		return nil, nil, err
	}
	var resume *mcprest.Keyset
	if len(fetched) > limit {
		fetched = fetched[:limit]
		last := fetched[len(fetched)-1]
		at, ok := last.Fields["updated_at"].(time.Time)
		if !ok {
			return nil, nil, errors.New("stored watermark is not a timestamp")
		}
		resume = &mcprest.Keyset{At: at, ID: path.Base(last.Path)}
	}
	return actionRows(fetched), resume, nil
}

func (s emulatorPorts) scan(ctx context.Context, call apix.Call, scan docstore.GroupScan, bound int) ([]docstore.ScanRow, error) {
	parent, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return nil, err
	}
	var rows []docstore.ScanRow
	err = s.documents.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var readErr error
		rows, readErr = scanPages(tx, parent, scan, bound)
		return readErr
	})
	return rows, err
}

func scanPages(tx *docstore.Tx, parent docstore.Ref, query docstore.GroupScan, bound int) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	for {
		page, err := tx.ScanChildren(parent, query)
		if err != nil {
			return nil, err
		}
		rows = append(rows, page...)
		if len(page) < query.Limit || bound > 0 && len(rows) >= bound {
			return rows, nil
		}
		last := page[len(page)-1]
		query.AfterPath = last.Path
		if len(query.Orders) > 0 {
			query.After = []any{last.Fields[query.Orders[0].Field]}
		}
		if bound > 0 {
			query.Limit = min(500, bound-len(rows))
		}
	}
}

func TestFencedReadPorts(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	now := time.Date(2026, 1, 2, 12, 0, 0, 123456000, time.UTC)
	seedGoalRows(t, fs, now)
	seedActionRows(t, fs, now)
	ports := emulatorPorts{documents: fs.Store}
	redis := redistest.Open(t, os.Getenv)
	const secret = "1111222233334444aaaabbbbccccdddd"
	hash := sha256.Sum256([]byte(secret))
	setDoc(t, fs, emulatorKeyCollection+"/rest-key", map[string]any{
		"id": "rest-key", "hashed_key": hex.EncodeToString(hash[:]), "app_id": app, "user_id": uid,
		"last_used_at": now.Add(-time.Hour), "explicit_scopes": true, "scopes": []string{"goals.read", "action_items.read"},
	})
	keys := New(Config{Docs: &emulatorKeys{docs: fs.Store}, Grants: FencedGrants{Docs: fs.Store}, Redis: redis, Clock: clock.Fixed{T: now}})
	page := func(raw string) *httptest.ResponseRecorder {
		return serveEmulator(t, ports, keys, "Bearer omi_mcp_"+secret, raw)
	}
	const goalsPath = "/v1/mcp/goals"
	const itemsPath = "/v1/mcp/action-items"
	const syncPath = itemsPath + "?updated_since=2026-01-01T00:00:00Z"
	active := page(goalsPath)
	assertIDs(t, active, "newer", "tie-a", "tie-b", "dateless")
	if !strings.Contains(active.Body.String(), `"stored_extra":{"detail":"kept"}`) ||
		!strings.Contains(active.Body.String(), `"created_at":"2026-01-02T12:00:00.123456Z"`) {
		t.Errorf("goal fields/datetime: %s", active.Body)
	}
	assertIDs(t, page(goalsPath+"?include_inactive=true"), "misflagged", "newer", "tie-a", "tie-b", "dateless", "inactive")
	assertIDs(t, page(itemsPath+"?completed=true"), "done")
	assertIDs(t, page(itemsPath+"?due_start_date=2026-01-02&due_end_date=2026-01-03"), "c")
	assertIDs(t, page(itemsPath+"?offset=1"), "done")
	first := page(syncPath + "&limit=2")
	assertIDs(t, first, "a")
	if !strings.Contains(first.Body.String(), `"deleted":true`) {
		t.Fatalf("missing tombstone: %s", first.Body)
	}
	cursor := first.Header().Get("X-Next-Cursor")
	if cursor == "" {
		t.Fatal("missing sync cursor")
	}
	second := page(syncPath + "&limit=2&cursor=" + url.QueryEscape(cursor))
	assertIDs(t, second, "c")
	if second.Header().Get("X-Next-Cursor") != "" {
		t.Fatal("lookahead on final page")
	}
	fs.Mark(t, uid, map[string]any{"wipe_status": "in_progress"})
	call := apitest.CallForTest(t, uid)
	if _, err := ports.StoredList(t.Context(), call, false); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("goal fence: %v", err)
	}
	if _, _, err := ports.SyncPage(t.Context(), call, now, nil, 2); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("sync fence: %v", err)
	}
}

type emulatorAuth func(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error)

func (fn emulatorAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	return fn(ctx, class, in)
}

type emulatorLimiter struct{}

func (emulatorLimiter) Take(ctx context.Context, _ apix.Call, limit apix.RateLimit, key string) (apix.Count, error) {
	return apitest.Unlimited{}.Take(ctx, limit, key)
}

func serveEmulator(t *testing.T, ports emulatorPorts, keys *Authenticator, credential, raw string) *httptest.ResponseRecorder {
	t.Helper()
	var identity Identity
	deps := mcprest.Deps{Goals: ports, ActionItems: ports, KeyUse: keys, Limits: emulatorLimiter{},
		Key: func(context.Context, apix.Call) (mcprest.KeyRef, bool) {
			return identity.Key, identity.Key.ID != ""
		}}
	unit, err := mcprest.Unit(deps)
	if err != nil {
		t.Fatal(err)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthMCPKey] = emulatorAuth(func(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
		got, refused := keys.Authenticate(ctx, in)
		identity = got
		return got.Principal, refused
	})
	kit, err := apitest.Mount(unit, apitest.Deps{Auth: auth, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, raw, nil)
	r.Header.Set("Authorization", credential)
	rec := httptest.NewRecorder()
	kit.Handler().ServeHTTP(rec, r)
	return rec
}

func seedGoalRows(t *testing.T, fs docstoretest.Bench, now time.Time) {
	t.Helper()
	for id, doc := range map[string]mcprest.Document{
		"misflagged":   {"created_at": now.Add(time.Hour), "is_active": true, "status": "achieved"},
		"newer":        {"created_at": now, "is_active": true, "stored_extra": map[string]any{"detail": "kept"}},
		"tie-a":        {"created_at": now.Add(-time.Hour), "is_active": true, "goal_type": "scale", "target_value": 12},
		"tie-b":        {"created_at": now.Add(-time.Hour), "is_active": true, "metric": map[string]any{"type": "bad"}},
		"dateless":     {"is_active": true},
		"inactive":     {"is_active": false},
		"bad-criteria": {"created_at": now, "is_active": true, "success_criteria": "broken"},
		"bad-metric":   {"created_at": now, "is_active": true, "goal_type": []string{"scale"}},
	} {
		seedRow(t, fs, "goals", id, doc)
	}
}

func seedActionRows(t *testing.T, fs docstoretest.Bench, now time.Time) {
	t.Helper()
	for id, doc := range map[string]mcprest.Document{
		"a":    {"created_at": now, "updated_at": now, "deleted": true, "description": "gone"},
		"b":    {"created_at": now, "updated_at": now, "description": 123, "conversation_id": 777},
		"c":    {"created_at": now, "updated_at": now, "description": "last", "due_at": now},
		"done": {"created_at": now, "description": "complete", "completed": true, "status": "completed", "deleted": false},
	} {
		seedRow(t, fs, "action_items", id, doc)
	}
}

func seedRow(t *testing.T, fs docstoretest.Bench, collection, id string, doc mcprest.Document) {
	t.Helper()
	if _, err := fs.Raw.Collection("users").Doc(uid).Collection(collection).Doc(id).Set(t.Context(), doc); err != nil {
		t.Fatal(err)
	}
}

func assertIDs(t *testing.T, rec *httptest.ResponseRecorder, want ...string) {
	t.Helper()
	var rows []struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &rows); err != nil || rec.Code != 200 {
		t.Fatalf("status %d, body %s, parse %v", rec.Code, rec.Body, err)
	}
	got := make([]string, 0, len(rows))
	for _, row := range rows {
		got = append(got, row.ID)
	}
	if !slices.Equal(got, want) {
		t.Fatalf("ids=%v want=%v body=%s", got, want, rec.Body)
	}
}

func TestFullPageLookahead(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	at := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	for i := range 501 {
		seedRow(t, fs, "action_items", fmt.Sprintf("item-%03d", i), mcprest.Document{"completed": false, "deleted": false, "updated_at": at})
	}
	ports := emulatorPorts{documents: fs.Store}
	call := apitest.CallForTest(t, uid)
	rows, err := ports.List(t.Context(), call, mcprest.ListQuery{Limit: 501})
	if err != nil || len(rows) != 501 {
		t.Errorf("list rows=%d err=%v", len(rows), err)
	}
	rows, resume, err := ports.SyncPage(t.Context(), call, at, nil, 500)
	if err != nil || len(rows) != 500 || resume == nil || resume.ID != "item-499" || !resume.At.Equal(at) {
		t.Fatalf("sync rows=%d resume=%v err=%v", len(rows), resume, err)
	}
	rows, resume, err = ports.SyncPage(t.Context(), call, at, resume, 500)
	if err != nil || len(rows) != 1 || rows[0]["id"] != "item-500" || resume != nil {
		t.Fatalf("final sync rows=%d resume=%v err=%v", len(rows), resume, err)
	}
}
