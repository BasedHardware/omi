package main

import (
	"strconv"
	"testing"
	"time"
)

// deleted_ids refuses a source id with a slash before any read (conversation_markers.py:104-106)
// and every unreadable marker is ConversationMarkersUnavailable, which the app answers with
// 503 and Retry-After: 2 (utils/other/account_gate_app.py:93-97), list and detail alike.
func TestDevReadRecapMarkersUnavailable(t *testing.T) {
	c := openDevReads(t)
	root := "users/" + c.owner + "/"
	seed := func(id, date string, n int, extra ...string) {
		t.Helper()
		var refs []any
		for i := range n {
			refs = append(refs, map[string]any{"id": id + "-" + strconv.Itoa(i)})
		}
		for _, ref := range extra {
			refs = append(refs, map[string]any{"id": ref})
		}
		if _, err := c.fs.Raw.Doc(root+"daily_summaries/"+id).Set(t.Context(), map[string]any{
			"id": id, "date": date, "headline": "H", "conversation_refs": refs,
		}); err != nil {
			t.Fatal(err)
		}
	}
	refused := func(name, path string, pass int32) {
		t.Helper()
		c.tap.failMarkers.Store(pass >= 0)
		c.tap.markersPass.Store(pass)
		defer c.tap.failMarkers.Store(false)
		w, rpc := c.do(t, path, "Bearer "+c.token)
		if w.Code != 503 || detail(t, w) != "Conversation temporarily unavailable" || w.Header().Get("Retry-After") != "2" {
			t.Errorf("%s %s: %d %v %s RPC %v", name, path, w.Code, w.Header(), w.Body.String(), rpc)
		}
	}
	c.expect(t, "/v1/dev/user/profile", 200) // warm the credential cache
	// A recap naming a deleted conversation and an invalid id is refused, not hidden or served.
	seed("badref", "2029-01-01", 0, "gone", "bad/id")
	refused("invalid id", "/v1/dev/user/daily-summaries/badref", -1)
	refused("invalid id", "/v1/dev/user/daily-summaries?start_date=2029-01-01", -1)
	if _, err := c.fs.Raw.Doc(root + "daily_summaries/badref").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}

	seed("few", "2029-02-01", 3)
	refused("point read", "/v1/dev/user/daily-summaries/few", 0)
	refused("point read", "/v1/dev/user/daily-summaries?start_date=2029-02-01", 0)
	seed("wide", "2029-03-01", 40)
	refused("probe", "/v1/dev/user/daily-summaries/wide", 0)
	refused("probe", "/v1/dev/user/daily-summaries?start_date=2029-03-01", 0)
	// With a marker present the probe passes; then the detail's point read and the list's
	// grouped query fail.
	if _, err := c.fs.Raw.Doc(root+"deleted_conversations/elsewhere").Set(t.Context(), map[string]any{"deleted_at": time.Now()}); err != nil {
		t.Fatal(err)
	}
	refused("point read after probe", "/v1/dev/user/daily-summaries/wide", 1)
	refused("grouped query", "/v1/dev/user/daily-summaries?start_date=2029-03-01", 1)
	c.expect(t, "/v1/dev/user/daily-summaries/wide", 200)
}
