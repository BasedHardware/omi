package main

import (
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
)

type auditBench struct {
	*cardBench
	logs *strings.Builder
}

func openAudit(t *testing.T) auditBench {
	t.Helper()
	logs := &strings.Builder{}
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(logs, nil)))
	t.Cleanup(func() { slog.SetDefault(previous) })
	return auditBench{openDevReads(t), logs}
}

const auditAgent = "Mozilla/5.0 (X) Agent123456789 a.b@example.com"

func (a auditBench) get(t *testing.T, path string, status int) {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", "Bearer "+a.token)
	req.Header.Set("User-Agent", auditAgent)
	req.RemoteAddr = "203.0.113.9:4567"
	w := httptest.NewRecorder()
	a.handler.ServeHTTP(w, req)
	if w.Code != status {
		t.Fatalf("%s: %d %s", path, w.Code, w.Body.String())
	}
}

// records returns the audit lines written since the last call, without slog's own keys.
func (a auditBench) records(t *testing.T) []map[string]any {
	t.Helper()
	var out []map[string]any
	for line := range strings.Lines(a.logs.String()) {
		var r map[string]any
		if json.Unmarshal([]byte(line), &r) != nil || !strings.HasPrefix(r["msg"].(string), "developer_api_") {
			continue
		}
		delete(r, "time")
		out = append(out, r)
	}
	a.logs.Reset()
	return out
}

// Go writes Python's developer_api_read and developer_api_rate_limit_failure lines
// (backend/routers/developer.py:224-254, dependencies.py:375-395) with the key's record id
// only: no uid, no resource_id, and the route pattern for the path, so no line can carry a
// user id the caller put in the URL.
func TestDeveloperAuditLines(t *testing.T) {
	a := openAudit(t)
	identity := map[string]any{"app_id": "developer_api", "key_id": a.keyID}
	agent := "Moz***a/5.0 (X) Agen***6789 a***b@example.com"
	line := func(fields map[string]any) map[string]any {
		for k, v := range identity {
			fields[k] = v
		}
		return fields
	}
	expect := func(name string, want ...map[string]any) {
		t.Helper()
		if got := a.records(t); !reflect.DeepEqual(got, want) {
			t.Errorf("%s:\n got %v\nwant %v", name, got, want)
		}
	}
	a.get(t, "/v1/dev/user/daily-summaries?limit=5", 200)
	expect("list", line(map[string]any{"level": "INFO", "msg": "developer_api_read", "operation": "list_daily_summaries",
		"path": "/v1/dev/user/daily-summaries", "status": 200.0, "remote_ip": "203.0.113.9", "user_agent": agent,
		"limit": 5.0, "offset": 0.0, "include_transcript": nil, "returned_count": 1.0}))
	a.get(t, "/v1/dev/user/daily-summaries/"+a.owner, 404)
	expect("detail", line(map[string]any{"level": "INFO", "msg": "developer_api_read", "operation": "get_daily_summary",
		"path": "/v1/dev/user/daily-summaries/{summary_id}", "status": 404.0, "remote_ip": "203.0.113.9", "user_agent": agent,
		"limit": nil, "offset": nil, "include_transcript": nil, "returned_count": 0.0}))
	a.get(t, "/v1/dev/user/people", 200)
	expect("people has no read line")

	refused := func(policy, path string, attributed bool) map[string]any {
		r := line(map[string]any{"level": "WARN", "msg": "developer_api_rate_limit_failure", "policy": policy, "status": 429.0,
			"path": "unknown_path", "remote_ip": nil, "user_agent": nil})
		if attributed {
			r["path"], r["remote_ip"], r["user_agent"] = path, "203.0.113.9", agent
		}
		return r
	}
	full := func(path, bucket string) { a.redisDo(t, "SET", a.rateKey(path, bucket), "9999", "EX", "600") }
	full("/v1/dev/user/people", "conversations_read")
	a.get(t, "/v1/dev/user/people", 429)
	expect("shell limit", refused("dev:conversations_read", "/v1/dev/user/people", true))
	full("/v1/dev/user/daily-summaries", "conversation_reads_total")
	a.get(t, "/v1/dev/user/daily-summaries", 429)
	expect("aggregate limit", refused("dev:conversation_reads_total", "/v1/dev/user/daily-summaries", true))
	a.get(t, "/v1/dev/user/folders", 429)
	expect("folders has no request", refused("dev:conversation_reads_total", "", false))
	a.redisDo(t, "SET", a.rateKey("/v1/dev/user/folders", "conversation_reads_total"), "broken", "EX", "600")
	a.get(t, "/v1/dev/user/daily-summaries/"+a.owner, 503)
	r := refused("dev:conversation_reads_total", "/v1/dev/user/daily-summaries/{summary_id}", true)
	r["status"] = 503.0
	expect("limiter unavailable", r)
	full("/v1/dev/user/action-items", "action_items_read")
	a.get(t, "/v1/dev/user/action-items", 429)
	full("/v1/dev/key", "key_read")
	a.get(t, "/v1/dev/key", 429)
	expect("unaudited policies")
}

// Python's sanitize: tokens with a digit, "+" or "/" and email local parts are masked.
func TestSanitizeLogIsPythons(t *testing.T) {
	for in, want := range map[string]string{
		"":                             "",
		"curl/8.4.0":                   "curl/8.4.0",
		"python-requests/2.31.0":       "pyth***ts/2.31.0",
		"omi_dev_" + hexKey("s"):       "omi_***" + hexKey("s")[28:],
		"x jo@ex.io y":                 "x ***@ex.io y",
		"mail john.doe@example.com-x":  "mail john.doe@example.com-x",
		"see john.doe@example.com.":    "see j***e@example.com.",
		"alphabetical_only_words_here": "alphabetical_only_words_here",
	} {
		if got := sanitizeLog(in, true); got != want {
			t.Errorf("sanitize(%q) = %q, want %q", in, got, want)
		}
	}
	if sanitizeLog("", false) != "None" {
		t.Error("missing value")
	}
}
