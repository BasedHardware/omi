package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache/deletionmarkercachetest"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type cardBench struct {
	fs                        docstoretest.Bench
	redis                     *redisx.Client
	tap                       *firestoreTap
	handler                   http.Handler
	owner, token, hash, keyID string
}

func openCards(t *testing.T, recordedOwner bool) (cardBench, [][]byte) {
	t.Helper()
	fs := docstoretest.Open(t)
	rc := redistest.Open(t, os.Getenv)
	cfg := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", cfg.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(fs.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("APID_READONLY_ACTIVITY", "off")
	t.Setenv("HOME_TRANSCRIPTION_PRESENTATION_GATE", "on")
	t.Setenv("DIRECTORY_ROUTING_MODE", "off")
	t.Setenv("ACCOUNT_CUTOVER_ENFORCEMENT", "off")
	tap, proxy := newFirestoreTap(t, os.Getenv("FIRESTORE_EMULATOR_HOST"))
	t.Setenv("FIRESTORE_EMULATOR_HOST", proxy)
	b := &batch{}
	t.Cleanup(func() {
		if e := b.close(); e != nil {
			t.Error(e)
		}
	})
	server, err := b.server(t.Context(), options{mode: ModeRoutes, names: []string{"developer-cards"}, writes: map[RouteKey]bool{{"GET", developer.CardsPath}: true}}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	id := redistest.Unique(t, "dev-")
	raw := fmt.Sprintf("%x", sha256.Sum256([]byte(id)))[:32]
	c := cardBench{fs: fs, redis: rc, tap: tap, handler: server.Handler(), token: "omi_dev_" + raw, hash: fmt.Sprintf("%x", sha256.Sum256([]byte(raw))), keyID: id}
	data, err := os.ReadFile("testdata/developercards/python.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	lines := bytes.Split(bytes.TrimSpace(data), []byte("\n"))
	c.seed(t, lines[0], recordedOwner)
	return c, lines[1:]
}

func fixtureValue[T any](t *testing.T, value any) T {
	t.Helper()
	v, ok := value.(T)
	if !ok {
		t.Fatalf("invalid card fixture, got %T want %T", value, v)
	}
	return v
}

func (c *cardBench) seed(t *testing.T, line []byte, recordedOwner bool) {
	t.Helper()
	var seed struct {
		Owner string           `json:"owner"`
		Rows  []map[string]any `json:"rows"`
	}
	if err := json.Unmarshal(line, &seed); err != nil {
		t.Fatal(err)
	}
	c.owner = seed.Owner
	if !recordedOwner {
		c.owner = c.keyID
	}
	c.grant(t, []string{"conversations:read"})
	for _, row := range seed.Rows {
		note := fixtureValue[map[string]any](t, row["structured"])
		var events []any
		if note["events"] != nil {
			events = fixtureValue[[]any](t, note["events"])
		}
		for _, raw := range events {
			event := fixtureValue[map[string]any](t, raw)
			stamp, err := time.Parse(time.RFC3339Nano, fixtureValue[string](t, event["start"]))
			if err != nil {
				t.Fatal(err)
			}
			event["start"] = stamp
		}
		for _, key := range []string{"created_at", "started_at", "finished_at"} {
			if raw, ok := row[key].(string); ok {
				stamp, e := time.Parse(time.RFC3339Nano, raw)
				if e != nil {
					t.Fatal(e)
				}
				row[key] = stamp
			}
		}
		row["transcript_segments"] = []any{map[string]any{"text": "must never escape"}}
		row["apps_results"] = []any{map[string]any{"content": "private"}}
		id := fmt.Sprint(row["id"])
		if _, err := c.fs.Raw.Doc("users/"+c.owner+"/conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := c.fs.Raw.Doc("users/foreign/conversations/other").Set(t.Context(), seed.Rows[0]); err != nil {
		t.Fatal(err)
	}
}

func (c *cardBench) grant(t *testing.T, scopes []string) {
	t.Helper()
	if _, err := c.fs.Raw.Doc("dev_api_keys/"+c.keyID).Set(t.Context(), map[string]any{"user_id": c.owner, "scopes": scopes, "hashed_key": c.hash}); err != nil {
		t.Fatal(err)
	}
}

func (c *cardBench) request(t *testing.T, query, key string, status int) (*httptest.ResponseRecorder, map[string]int) {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, developer.CardsPath+query, nil)
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	req.Header.Set("Origin", "https://untrusted.invalid")
	w := httptest.NewRecorder()
	c.tap.start()
	c.handler.ServeHTTP(w, req)
	rpc := c.tap.stop()
	if w.Code != status || w.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("%s got %d want %d RPC %v body %.240s", query, w.Code, status, rpc, w.Body.String())
	}
	return w, rpc
}

func TestDeveloperCardParity(t *testing.T) {
	c, lines := openCards(t, true)
	for _, line := range lines {
		var tc struct {
			Query   string            `json:"query"`
			Body    any               `json:"body"`
			Status  int               `json:"status"`
			Headers map[string]string `json:"headers"`
		}
		if err := json.Unmarshal(line, &tc); err != nil {
			t.Fatal(err)
		}
		w, _ := c.request(t, tc.Query, c.token, tc.Status)
		headers := map[string]string{}
		for k := range w.Header() {
			if strings.HasPrefix(strings.ToLower(k), "x-omi-") {
				headers[strings.ToLower(k)] = w.Header().Get(k)
			}
		}
		if !maps.Equal(headers, tc.Headers) {
			t.Errorf("%s headers %v want %v", tc.Query, headers, tc.Headers)
		}
		var got any
		if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
			t.Fatal(err)
		}
		canonical := func(v any) string {
			data, err := json.Marshal(v)
			if err != nil {
				t.Fatal(err)
			}
			return string(data)
		}
		if canonical(got) != canonical(tc.Body) {
			t.Errorf("%s got %s want %s", tc.Query, canonical(got), canonical(tc.Body))
		}
	}
}

func (c *cardBench) redisDo(t *testing.T, args ...string) redisx.Value {
	t.Helper()
	res, err := c.redis.Do(t.Context(), args...)
	if err != nil {
		t.Fatal(err)
	}
	return res
}

// A conversation the owner deleted is not listed when its row outlives the delete, and takes no
// slot from the live one behind it.
func TestDeveloperCardsHideMarkedRows(t *testing.T) {
	c, _ := openCards(t, false)
	mark := func() {
		for _, id := range []string{"w", "u"} {
			if _, err := c.fs.Raw.Doc("users/"+c.owner+"/deleted_conversations/"+id).Set(t.Context(), map[string]any{"deleted_at": time.Now()}); err != nil {
				t.Fatal(err)
			}
		}
	}
	listed := func(query string) (string, map[string]int) {
		w, rpc := c.request(t, query, c.token, 200)
		var rows []struct {
			ID string `json:"id"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &rows); err != nil {
			t.Fatal(err)
		}
		ids := ""
		for _, row := range rows {
			ids += row.ID
		}
		return ids, rpc
	}
	before, _ := listed("")
	mark()
	// The recorded page lists z, w, v, u and r. y is locked: it takes a slot and is dropped.
	ids, rpc := listed("")
	if before != "zwvur" || ids != "zvr" || rpc["users/"+c.owner+"/deleted_conversations"] != 6 || rpc["RunQuery"] != 1 {
		t.Errorf("%q, marked %q, RPC %v", before, ids, rpc)
	}
	if ids, _ := listed("?limit=3"); ids != "zv" {
		t.Errorf("limit 3: %q, want the live v in the place of w", ids)
	}
}

// The marker budget is Python's: the gate's one read, and none while Redis holds an absent
// marker. The credential stamp and the check after the page share the gate's read. Before
// that they read the marker themselves: 3, 1, 2, 2 and 3 marker reads for these cases.
func TestDeveloperCardBudget(t *testing.T) {
	c, _ := openCards(t, false)
	// Six raw query hits after the lower date bound. A cold credential adds one query and an
	// existing-only stamp outside any transaction. A restored account's marker is never cached.
	for _, tc := range []struct {
		name                  string
		coldKey, restored     bool
		docs, markers, writes int
	}{
		{"cold credential, cold marker", true, false, 7, 1, 1},
		{"warm credential, warm marker", false, false, 6, 0, 0},
		{"cold credential, warm marker", true, false, 7, 0, 1},
		{"warm credential, restored account", false, true, 6, 1, 0},
		{"cold credential, restored account", true, true, 7, 1, 1},
	} {
		if tc.coldKey {
			c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
		}
		if tc.restored {
			deletionmarkercachetest.Mark(t, c.redis, c.fs, c.owner, map[string]any{"wipe_status": "cancelled"})
		}
		_, rpc := c.request(t, "?start_date=2026-01-02T00:00:02Z", c.token, 200)
		t.Logf("%s: RPC=%v", tc.name, rpc)
		if rpc["query documents"] != tc.docs || rpc["account_deletions"] != tc.markers || rpc["writes"] != tc.writes ||
			rpc["BeginTransaction"] != 1 || rpc["unparsed"] != 0 {
			t.Errorf("budget %+v: %v", tc, rpc)
		}
	}
}

// With no marker cache every check reads Firestore: three on a cold credential, never fewer
// than the gate and the check after the page.
func TestDeveloperCardsCheckFirestoreWithoutTheMarkerCache(t *testing.T) {
	t.Setenv("APID_DELETION_MARKER_CACHE", "off")
	c, _ := openCards(t, false)
	for _, want := range []int{3, 2} {
		if _, rpc := c.request(t, "", c.token, 200); rpc["account_deletions"] != want {
			t.Errorf("%d marker reads, want %d: %v", rpc["account_deletions"], want, rpc)
		}
	}
}

// From ten rows the deletion marks cost Python's one probe, and with marks stored, a query
// that bills the matches. A marked row is hidden either way.
func TestDeveloperCardsProbeDeletionMarksOnALargePage(t *testing.T) {
	c, _ := openCards(t, false)
	source, err := c.fs.Raw.Doc("users/" + c.owner + "/conversations/z").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	for i := range 35 {
		row, id := source.Data(), fmt.Sprintf("extra-%02d", i)
		row["id"] = id
		if _, err := c.fs.Raw.Doc("users/"+c.owner+"/conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	w, rpc := c.request(t, "?limit=100", c.token, 200)
	marks := "users/" + c.owner + "/deleted_conversations"
	if !strings.Contains(w.Body.String(), "extra-34") || rpc[marks] != 0 || rpc["RunQuery"] != 3 {
		t.Errorf("no marks: %v", rpc) // the credential, the page and the empty probe
	}
	unmarked := rpc["query documents"] - 1 // less the cold credential
	if _, err := c.fs.Raw.Doc(marks+"/extra-34").Set(t.Context(), map[string]any{"deleted_at": time.Now()}); err != nil {
		t.Fatal(err)
	}
	w, rpc = c.request(t, "?limit=100", c.token, 200)
	if strings.Contains(w.Body.String(), "extra-34") || !strings.Contains(w.Body.String(), "extra-33") {
		t.Error("the marked row was listed, or a live one was hidden")
	}
	if rpc[marks] != 0 || rpc["RunQuery"] != 4 || rpc["query documents"] != unmarked+2 {
		t.Errorf("one mark: %v, want the page's %d rows, the probe's mark and its match", rpc, unmarked)
	}
}

// A deletion that starts after the gate admitted the request refuses the page it raced.
func TestDeveloperCardsRefuseADeletionDuringThePage(t *testing.T) {
	c, _ := openCards(t, false)
	c.request(t, "", c.token, 200)
	reached, resume := make(chan struct{}), make(chan struct{})
	c.tap.hold("RunQuery", func() { close(reached); <-resume })
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, developer.CardsPath, nil)
	req.Header.Set("Authorization", "Bearer "+c.token)
	w, served := httptest.NewRecorder(), make(chan struct{})
	go func() { defer close(served); c.handler.ServeHTTP(w, req) }()
	<-reached
	deletionmarkercachetest.Mark(t, c.redis, c.fs, c.owner, map[string]any{"wipe_status": "pending"})
	close(resume)
	<-served
	if w.Code != 403 || !strings.Contains(w.Body.String(), "account_deletion_in_progress") || strings.Contains(w.Body.String(), "structured") {
		t.Fatalf("got %d %.240s", w.Code, w.Body.String())
	}
}

// A cold credential of a deleting account is refused, unstamped, for the gate's one read.
func TestDeveloperCardsRefuseADeletingAccountOnAColdCredential(t *testing.T) {
	for _, status := range []any{"pending", "pending_deletion", "running", "completed", "", nil, 7} {
		t.Run(fmt.Sprint(status), func(t *testing.T) {
			c, _ := openCards(t, false)
			c.request(t, "", c.token, 200)
			ref := c.fs.Raw.Doc("dev_api_keys/" + c.keyID)
			c.grant(t, []string{"conversations:read"}) // clears the first request's stamp
			c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
			deletionmarkercachetest.Mark(t, c.redis, c.fs, c.owner, map[string]any{"wipe_status": status})
			_, rpc := c.request(t, "", c.token, 403)
			if rpc["account_deletions"] != 1 || rpc["writes"] != 0 || rpc["RunQuery"] != 1 {
				t.Errorf("refusal cost %v, want the credential query and one marker read", rpc)
			}
			snap, err := ref.Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			if _, stamped := snap.Data()["last_used_at"]; stamped {
				t.Error("stamped a deleting account's credential")
			}
		})
	}
}

func TestDeveloperCardPolicyDrift(t *testing.T) {
	for name, value := range map[string]string{
		"ACCOUNT_CUTOVER_ENFORCEMENT": "on", "DIRECTORY_ROUTING_MODE": "new_owners", "LADDER_V1_MCP_DAILY_CAPS_ENABLED": "true",
	} {
		t.Setenv(name, value)
		if _, err := developerFence(name)(t.Context(), nil, apix.Input{}); err == nil || err.Status != 503 {
			t.Errorf("admitted %s", name)
		}
	}
}

func TestDeveloperCardFences(t *testing.T) {
	c, _ := openCards(t, false)
	for _, token := range []string{"", "omi_mcp_bad", "malformed"} {
		if _, rpc := c.request(t, "", token, 401); len(rpc) != 0 {
			t.Fatal(rpc)
		}
	}
	c.grant(t, []string{})
	c.request(t, "", c.token, 403)
	c.grant(t, []string{"conversations:read"})
	c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
	c.request(t, "", c.token, 200)
	for _, key := range []string{"include_transcript=true", "include_transcript=false", "offset=0", "folder_id=", "starred=false"} {
		if _, rpc := c.request(t, "?"+key, c.token, 503); rpc["RunQuery"] != 0 {
			t.Fatal(rpc)
		}
	}
	if _, rpc := c.request(t, "?include_transcript=true;limit=1", c.token, 400); rpc["RunQuery"] != 0 {
		t.Fatal(rpc)
	}
	c.testBuckets(t)
	deletionmarkercachetest.Mark(t, c.redis, c.fs, c.owner, map[string]any{"wipe_status": "pending"})
	c.request(t, "", c.token, 403)
	c.redisDo(t, "SET", "api_key:revoked:dev:"+c.hash, "1", "EX", "60")
	if _, rpc := c.request(t, "", c.token, 401); len(rpc) != 0 {
		t.Fatal(rpc)
	}
}

func (c *cardBench) testBuckets(t *testing.T) {
	t.Helper()
	subject := ":dev:" + c.owner + ":developer_api:" + c.keyID
	total, route := "rl:dev:conversation_reads_total"+subject, "rl:dev:conversations_read"+subject
	before := c.redisDo(t, "GET", route)
	c.redisDo(t, "SET", total, "60", "EX", "60")
	if _, rpc := c.request(t, "", c.token, 429); rpc["RunQuery"] != 0 {
		t.Fatal(rpc)
	}
	if after := c.redisDo(t, "GET", route); after.Nil || after.Str != before.Str {
		t.Fatal("aggregate denial consumed route bucket")
	}
	c.redisDo(t, "DEL", total)
	c.redisDo(t, "SET", route, "60", "EX", "60")
	c.request(t, "", c.token, 429)
	c.redisDo(t, "SET", route, "broken", "EX", "60")
	c.request(t, "", c.token, 503)
	c.redisDo(t, "DEL", route)
}

func TestDeveloperCardStandaloneRanges(t *testing.T) {
	c, _ := openCards(t, false)
	at := time.Unix(1000, 0).UTC()
	for id, key := range map[string]string{"w": "send_blocked_spans", "u": "deleted_spans", "v": "send_blocked_spans"} {
		ref := c.fs.Raw.Doc("users/" + c.owner + "/conversations/" + id)
		snap, err := ref.Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		row := snap.Data()
		row["started_at"] = at
		row["structured"] = map[string]any{"title": "withheld"}
		lines := []any{map[string]any{"start": 0., "end": 1., "text": "withheld"}}
		if id == "u" {
			row["dream_duplicate_of"] = "original"
		}
		if id == "v" || id == "u" {
			lines = append(lines, map[string]any{"start": 1., "end": 2., "text": "kept line"})
		}
		row["transcript_segments"] = lines
		row[key] = []any{map[string]any{"start": at, "end": at.Add(time.Second)}}
		if _, err := ref.Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	res, _ := c.request(t, "", c.token, 200)
	if strings.Contains(res.Body.String(), "withheld") || strings.Contains(res.Body.String(), "kept line") {
		t.Fatal("developer card exposed stored content")
	}
	var rows []struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(res.Body.Bytes(), &rows); err != nil {
		t.Fatal(err)
	}
	var ids string
	for _, row := range rows {
		ids += row.ID
	}
	if ids != "zvr" {
		t.Fatalf("got %q", ids)
	}
}
