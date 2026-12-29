package chatextrasstore

import (
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"

	cx "github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
)

func (a *app) seed(t *testing.T, key, count string) {
	t.Helper()
	if _, err := a.store.Redis.Do(t.Context(), "SET", "rl:"+key+":"+a.uid, count, "EX", "60"); err != nil {
		t.Fatal(err)
	}
}

func TestGate(t *testing.T) {
	a := setup(t, true)
	const body = `{"ocr_text":"screen","app_name":"Mail"}`
	a.check(t, admission, "", 200, `"lease_seconds":55`)
	a.headers["User-Agent"] = "Omi/12434 CFNetwork/1 Darwin/1"
	a.check(t, admission, "", 409, "below_floor")
	a.check(t, gate, body, 409, "below_floor")
	a.p.Stopped = true
	a.check(t, admission, "", 200, `"enabled":false`)
	a.check(t, gate, body, 409, "stopped")
	a.p.Stopped = false
	a.headers["User-Agent"] = "Omi/12435 CFNetwork/1 Darwin/1"
	a.seed(t, "screen_task:gate", "29")
	a.seed(t, "screen_task:gate_daily", "5999")
	a.check(t, gate, body, 200, "passed")
	if !strings.HasSuffix(a.stub.prompt, "SCREEN OCR:\nscreen") {
		t.Fatal(a.stub.prompt)
	}
	o := a.check(t, gate, body, 429, "gate_budget_exhausted")
	if o.Header["Retry-After"] == "" || o.Header["X-Omi-Retryable"] != "false" {
		t.Fatal(o)
	}
	a.seed(t, "screen_task:gate", "0")
	a.check(t, gate, body, 429, "gate_budget_exhausted")
	a.seed(t, "screen_task:gate_daily", "0")
	a.stub.budget.Denial = "authorization_unavailable"
	a.check(t, gate, body, 503, "plan_gated")
	a.stub.budget.Denial = "plan"
	a.check(t, gate, body, 402, "plan_gated")
}

func TestGenerate(t *testing.T) {
	a := setup(t, true)
	const body = `{"text":"new","history":[{"text":"old","sender":"ai"}],"app_id":"null"}`
	a.check(t, generate, `{"text":""}`, 422, "detail")
	a.check(t, generate, `{"text":"ok","history":[{"text":"x","sender":"user"}]}`, 422, "detail")
	a.check(t, generate, `{"text":"ok","app_id":"missing"}`, 404, "app_not_found")
	a.check(t, generate, body, 200, `"text":"draft"`)
	if len(a.stub.draft.Turns) != 2 || a.stub.draft.AppID != nil || a.stub.draft.Turns[1].Sender != "human" {
		t.Fatal(a.stub.draft)
	}
	a.stub.reason = "failed"
	a.check(t, generate, body, 502, "failed")
	a.stub.reason = ""
	zero := 0.0
	a.stub.budget = cx.Budget{Limit: &zero}
	a.check(t, generate, body, 402, "quota_exceeded")
	a.stub.budget.ValidatedBYOK = true
	a.seed(t, "chat:send_message", "119")
	a.check(t, generate, body, 200, "draft")
	o := a.check(t, generate, body, 429, "Rate limit exceeded")
	if o.Header["X-RateLimit-Limit"] != "120" {
		t.Fatal(o)
	}
	if a.Exists(t, a.doc("/llm_usage/2026-12-12")) {
		t.Fatal("generation charged a question")
	}
	a.seed(t, "file:upload", "39")
	a.check(t, video, a.multipart(t, "[1]", "2"), 200, "signed")
	a.check(t, video, a.multipart(t, "[1]", "2"), 429, "Rate limit exceeded")
}

func (a *app) seal(t *testing.T, text string) string {
	t.Helper()
	v, err := a.store.Codec.Seal(a.uid, []byte(text))
	if err != nil {
		t.Fatal(err)
	}
	return v
}

func (a *app) receipt(t *testing.T, state string) {
	t.Helper()
	a.put(t, "", row{"name": "owner"})
	a.put(t, "/chat_receipts/"+a.id, row{"session_id": "__app_receipts__", "message_id": "public"})
	a.put(t, "/messages/auto", row{"id": "public", "content_blocks": []row{{"receiptId": a.id, "undoable": true}}})
	a.put(t, "/chat_receipt_payloads/"+a.id, row{"state": state, "id": a.id, "expires_at": a.store.Clock.Now().Add(time.Hour),
		"presentation": a.seal(t, `{"block":{"id":"b","receiptId":"`+a.id+`","targetKind":"task","targetId":"t","summary":"ok","action":"updated"}}`),
		"payload":      a.seal(t, `{"kind":"task","object_id":"t","before":{"_snapshot":{"completed":false}},"after":{"_snapshot":{"completed":true}}}`),
		"audit":        row{"tool": "edit", "before_hash": "before", "after_hash": "after"}})
}

func TestUndo(t *testing.T) {
	a := setup(t, true)
	a.check(t, undo, "", 404, "Receipt not found")
	a.receipt(t, "ready")
	a.put(t, "/action_items/t", row{"completed": true, "other": "preserved"})
	a.check(t, undo, "", 200, `"status":"undone"`)
	a.check(t, undo, "", 200, "already_undone")
	task := a.read(t, "/action_items/t")
	if task["completed"] != false || task["other"] != "preserved" {
		t.Fatal(task)
	}
	if a.read(t, "/chat_receipt_payloads/"+a.id)["payload"] != nil || a.read(t, "/chat_edit_audit/undo_"+a.id)["before_hash"] != "after" {
		t.Fatal("incomplete finalization")
	}
	blocks := value[[]any](a.read(t, "/messages/auto")["content_blocks"])
	if len(blocks) != 1 || value[row](blocks[0])["undoable"] != false {
		t.Fatal(blocks)
	}
	v, ok, err := a.store.Redis.Get(t.Context(), "ail:ver:"+a.uid)
	if v != "1" || !ok || err != nil {
		t.Fatal(v, ok, err)
	}
}

func TestUndoConflict(t *testing.T) {
	a := setup(t, false)
	a.id = "invalid"
	a.check(t, undo, "", 404, "not found")
	a.id = strings.Repeat("b", 32)
	a.receipt(t, "ready")
	a.put(t, "/action_items/t", row{"completed": false})
	a.check(t, undo, "", 409, "no longer")
	a.check(t, undo, "", 200, "unavailable")
	a.receipt(t, "ready")
	a.put(t, "", row{"deleted": true})
	a.check(t, undo, "", 409, "no longer")
}

func TestMountedAdmission(t *testing.T) {
	a := app{uid: "owner"}
	kit := apitest.Open(t, cx.Unit(a.p), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct {
		auth, agent string
		status      int
	}{
		{"", "", 401}, {apitest.Bearer(a.uid), "Omi/12434 CFNetwork/1 Darwin/1", 409}, {apitest.Bearer(a.uid), "", 200},
	} {
		r := httptest.NewRequestWithContext(t.Context(), "GET", admission, nil)
		r.Header.Set("Authorization", tc.auth)
		r.Header.Set("User-Agent", tc.agent)
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		if w.Code != tc.status {
			t.Fatalf("unexpected %d %s", w.Code, w.Body)
		}
	}
}

func TestMonthlyLimit(t *testing.T) {
	a := setup(t, false)
	capAt := 2.0
	a.stub.budget = cx.Budget{Unit: "questions", Limit: &capAt, ValidatedBYOK: true}
	a.put(t, "/llm_usage/2026-11-30", row{"desktop_chat": row{"quota_questions": 100}})
	a.put(t, "/llm_usage/2026-12-01", row{"chat.legacy.call_count": 1})
	a.check(t, usage, `{"provider":"gemini","input_text_tokens":3,"turn_id":"last"}`, 204, "null")
	a.check(t, usage, `{"provider":"gemini","input_text_tokens":3,"turn_id":"last"}`, 402, `"used":2`)
	a.stub.budget = cx.Budget{Unit: "cost_usd", Limit: &capAt}
	a.put(t, "/llm_usage/2026-12-02", row{"desktop_chat": row{"cost_usd": 2.0}})
	a.check(t, session, `{"provider":"openai"}`, 402, "cost_usd")
	a.stub.budget = cx.Budget{Shared: true, ValidatedBYOK: true, Overage: true, Used: 2, Limit: &capAt}
	a.check(t, session, `{"provider":"openai"}`, 402, "chat_at_cap")
	a.stub.budget = cx.Budget{RealtimeExhausted: true}
	a.check(t, session, `{"provider":"openai"}`, 402, "desktop_chat_realtime")
}

func TestCacheEviction(t *testing.T) {
	a := setup(t, true)
	key := "urls:chat_files/files/" + a.uid + "/thumb"
	if _, err := a.store.Redis.Do(t.Context(), "SET", key, "cached", "EX", "172900"); err != nil {
		t.Fatal(err)
	}
	a.check(t, video, a.multipart(t, "[0]", "1"), 200, "cached")
	a.Mark(t, a.uid, row{"wipe_status": "pending"})
	if _, err := a.call(t, video, a.multipart(t, "[0]", "1")); err == nil {
		t.Fatal("missing fence")
	}
	if _, ok, err := a.store.Redis.Get(t.Context(), key); ok || err != nil {
		t.Fatal(ok, err)
	}
}

func TestCounterOutage(t *testing.T) {
	a := setup(t, true)
	if err := a.store.Redis.Close(); err != nil {
		t.Fatal(err)
	}
	a.check(t, gate, `{"ocr_text":"test"}`, 503, "gate_admission_denied")
	a.check(t, generate, `{"text":"test"}`, 200, "draft")
}

func TestLinkedReceiptFence(t *testing.T) {
	a := setup(t, false)
	a.receipt(t, "ready")
	m := a.read(t, "/chat_receipt_payloads/"+a.id)
	a.put(t, "/chat_receipts/"+a.id, row{"session_id": "session"})
	a.put(t, "/chat_sessions/session", row{"channel_link_id": "revoked", "link_generation": 2})
	a.put(t, "/chat_sessions/session/channel_undo/"+a.id, m)
	a.check(t, undo, "", 409, "no longer")
	if a.read(t, "/chat_sessions/session/channel_undo/"+a.id)["state"] != "ready" {
		t.Fatal("revoked link was claimed")
	}
}

func TestUndoExpiry(t *testing.T) {
	a := setup(t, false)
	a.receipt(t, "running")
	a.check(t, undo, "", 200, "unavailable")
	a.receipt(t, "ready")
	path := "/chat_receipt_payloads/" + a.id
	m := a.read(t, path)
	m["expires_at"] = a.store.Clock.Now()
	a.put(t, path, m)
	a.check(t, undo, "", 200, "unavailable")
	if a.read(t, path)["state"] != "ready" {
		t.Fatal("expired receipt claimed")
	}
}

func TestUndoConversationSummary(t *testing.T) {
	a := setup(t, false)
	a.receipt(t, "ready")
	path := "/chat_receipt_payloads/" + a.id
	receipt := a.read(t, path)
	receipt["payload"] = a.seal(t, `{"kind":"conversation","object_id":"c","before":{"_snapshot":{"structured":{"title_provenance":"server_minimum"}}},"after":{"_snapshot":{"user_title":"manual"}}}`)
	a.put(t, path, receipt)
	early := row{"user_title": "manual", "status": "completed", "pre_pairing_quarantined": true}
	a.put(t, "/conversations/c", early)
	a.check(t, undo, "", 409, "no longer")
	if got := a.read(t, "/conversations/c"); fmt.Sprint(got) != fmt.Sprint(early) {
		t.Fatal(got)
	}
	a.put(t, path, receipt)
	a.put(t, "/conversations/c", row{"user_title": "manual", "status": "completed", "summary_title_provenance": "server_minimum", "summary_first_pending_at": 100.5})
	a.check(t, undo, "", 200, `"status":"undone"`)
	if got := a.read(t, "/conversations/c")["summary_due_at"]; got != 220.5 {
		t.Fatal(got)
	}
}

func TestRestoreSummaryRefusals(t *testing.T) {
	for k, v := range (row{"deleted": true, "discarded": true, "is_locked": true, "status": "processing", "data_protection_level": "private", "summary_title_provenance": "model", "finalization_status": "queued", "summary_first_pending_at": true, "user_overview": ""}) {
		d := row{"status": "completed", "summary_title_provenance": "server_minimum", "summary_first_pending_at": int64(20)}
		d[k] = v
		restoreSummary(d)
		if d["summary_due_at"] != nil {
			t.Fatal(k)
		}
	}
	d := row{"status": "completed", "summary_title_provenance": "server_minimum", "summary_first_pending_at": int64(20), "first_summary_policy": row{"first_summary_deadline_seconds": int64(60)}}
	restoreSummary(d)
	if d["summary_due_at"] != 80.0 {
		t.Fatal(d)
	}
	d["summary_due_at"] = 42.0
	restoreSummary(d)
	if d["summary_due_at"] != 42.0 {
		t.Fatal(d)
	}
}

func TestRestoreSummaryUnknownProvenance(t *testing.T) {
	d := row{"status": "completed", "summary_first_pending_at": int64(20),
		"structured": row{"title_provenance": "server_minimum"}}
	restoreSummary(d)
	if d["summary_due_at"] != nil {
		t.Fatal("structured provenance alone rearmed summary delivery")
	}
}
