package apidreplay

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

func indexJobID(uid string) string {
	return hashHex("search-index\x00" + uid + "\x00note-" + uid)[:40]
}

func conversationStub(t *testing.T, c *parityCase, uid string) string {
	t.Helper()
	if len(c.Given.Providers) != 1 {
		return ""
	}
	provider := c.Given.Providers[0]
	if provider.Lane != "conversation-index" && provider.Lane != "conversation-owner" && provider.Lane != "conversation-task" && provider.Lane != "conversation-reminder" {
		return ""
	}
	expected := c.Then.Effects
	var count atomic.Int64
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := count.Add(1)
		if n > int64(len(expected)) {
			t.Error("unexpected provider request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if r.Method != provider.Match.Method || r.URL.Path != provider.Match.Path || provider.Lane == "conversation-index" && r.Header.Get("X-TYPESENSE-API-KEY") != "local-parity" {
			t.Error("provider request mismatch")
		}
		for key, value := range provider.Match.Query {
			if r.URL.Query().Get(key) != value {
				t.Errorf("provider query %s does not match", key)
			}
		}
		raw, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		text := strings.ReplaceAll(string(raw), uid, caseUID)
		if len(text) > 0 {
			var data any
			if e := json.Unmarshal([]byte(text), &data); e != nil {
				t.Error(e)
			}
			b, e := json.Marshal(data)
			if e != nil {
				t.Error(e)
			}
			text = string(b)
		}
		if hashHex(text) != expected[n-1].Digest {
			t.Errorf("provider body differs from Python: %s", text)
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(provider.Respond.Status)
		if _, err = w.Write(provider.Respond.JSON); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if n := count.Load(); n != int64(len(expected)) {
			t.Errorf("provider requests %d, Python %d", n, len(expected))
		}
	})
	return server.URL
}
