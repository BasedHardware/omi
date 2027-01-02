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

func TestDeveloperCardBudget(t *testing.T) {
	c, _ := openCards(t, false)
	// Six raw query hits after the lower date bound. Cold credentials add one query, the transaction's
	// marker and an existing-only stamp. A cold shell marker adds one read.
	for _, tc := range []struct {
		coldKey, coldGate     bool
		docs, markers, writes int
	}{
		{true, true, 7, 3, 1}, {false, false, 6, 1, 0}, {true, false, 7, 2, 1}, {false, true, 6, 2, 0},
	} {
		if tc.coldKey {
			c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
		}
		if tc.coldGate && !tc.coldKey {
			deletionmarkercachetest.Mark(t, c.redis, c.fs, c.owner, map[string]any{"wipe_status": "cancelled"})
		}
		_, rpc := c.request(t, "?start_date=2026-01-02T00:00:02Z", c.token, 200)
		t.Logf("cold credential=%v, cold marker=%v, RPC=%v", tc.coldKey, tc.coldGate, rpc)
		if rpc["query documents"] != tc.docs || rpc["account_deletions"] != tc.markers || rpc["writes"] != tc.writes || rpc["unparsed"] != 0 {
			t.Errorf("budget %+v: %v", tc, rpc)
		}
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
	c.fs.Mark(t, c.owner, map[string]any{"wipe_status": "pending"})
	c.request(t, "", c.token, 503)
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

// A withdrawn conversation is not listed and the next one takes its place. A conversation whose
// recording was withdrawn is not listed either.
func TestDeveloperCardsHideWithdrawnRows(t *testing.T) {
	c, _ := openCards(t, false)
	rows := "users/" + c.owner + "/conversations/"
	saved, err := c.fs.Raw.Doc(rows + "w").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	stored := map[string]map[string]any{"w": saved.Data()}
	listed := func(query string) string {
		w, _ := c.request(t, query, c.token, 200)
		var out []struct {
			ID string `json:"id"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &out); err != nil {
			t.Fatal(err)
		}
		ids := ""
		for _, row := range out {
			ids += row.ID
		}
		return ids
	}
	merge := func(id string, fields map[string]any) {
		row := stored[id]
		if row == nil {
			row = map[string]any{}
			stored[id] = row
		}
		maps.Copy(row, fields)
		if _, err := c.fs.Raw.Doc(rows+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	for _, field := range []string{"is_deleted", "v3_owner_deleted", "v3_recording_text_erased", "v3_text_erased"} {
		for _, value := range []any{true, time.Now()} {
			merge("w", map[string]any{field: value})
			if ids := listed(""); ids != "zvur" {
				t.Errorf("%s=%v: %q", field, value, ids)
			}
			if ids := listed("?limit=3"); ids != "zv" {
				t.Errorf("%s=%v limit 3: %q, want the live v in the place of w", field, value, ids)
			}
		}
		merge("w", map[string]any{field: false})
		if ids := listed(""); ids != "zwvur" {
			t.Errorf("%s=false: %q", field, ids)
		}
	}
	merge("w", map[string]any{"v3_recording_ids": []any{"source"}, "v3_derived": true})
	for _, value := range []any{true, time.Now()} {
		merge("source", map[string]any{"recording": true, "v3_owner_deleted": value})
		if ids := listed(""); ids != "zvur" {
			t.Errorf("recording withdrawn (%v): %q", value, ids)
		}
	}
	merge("source", map[string]any{"v3_owner_deleted": false})
	if ids := listed(""); ids != "zwvur" {
		t.Errorf("recording kept: %q", ids)
	}
}

// A full page reads every recording behind its cards, far more than an MCP page may.
func TestDeveloperCardsReadManyRecordings(t *testing.T) {
	c, _ := openCards(t, false)
	rows := "users/" + c.owner + "/conversations/"
	saved, err := c.fs.Raw.Doc(rows + "w").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	const cards = 150
	set := func(id string, row map[string]any) {
		if _, err := c.fs.Raw.Doc(rows+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	for i := range cards {
		row := saved.Data()
		id := fmt.Sprintf("many-%03d", i)
		row["id"], row["v3_derived"], row["v3_recording_ids"] = id, true, []any{id + "-a", id + "-b"}
		set(id, row)
		for _, source := range []string{id + "-a", id + "-b"} {
			set(source, map[string]any{"id": source, "recording": true, "v3_owner_deleted": i == 0 && source == id+"-b"})
		}
	}
	w, _ := c.request(t, "?limit=200", c.token, 200)
	if got := strings.Count(w.Body.String(), `"id":"many-`); got != cards-1 || strings.Contains(w.Body.String(), `"many-000"`) {
		t.Fatalf("%d cards, want %d", got, cards-1)
	}
}
