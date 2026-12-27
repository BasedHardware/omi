package apidreplay

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

// The Python recorder hashes compact, key-sorted JSON before owner substitution.
func providerOrigin(t *testing.T, uid string, raw []byte) string {
	t.Helper()
	var c struct {
		Given struct {
			Providers []struct {
				Respond struct {
					Status int             `json:"status"`
					JSON   json.RawMessage `json:"json"`
				} `json:"respond"`
			} `json:"providers"`
		} `json:"given"`
		Then struct {
			Effects []struct {
				Method string `json:"method"`
				Path   string `json:"path"`
				Lane   string `json:"lane"`
				Digest string `json:"body_sha256"`
			} `json:"effects"`
		} `json:"then"`
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int64
	stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(calls.Add(1)) - 1
		if i >= len(c.Then.Effects) || len(c.Given.Providers) != 1 {
			t.Errorf("unexpected index request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		effect := c.Then.Effects[i]
		if effect.Method != r.Method || effect.Path != r.URL.Path {
			t.Errorf("unexpected index call %s %s", r.Method, r.URL.Path)
		}
		if effect.Lane == "conversation-index" && r.Header.Get("X-TYPESENSE-API-KEY") != "local-parity" {
			t.Error("missing local index header")
		}
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		if r.Method == http.MethodDelete {
			if r.URL.Query().Get("filter_by") != "id:=`note-"+uid+"` && userId:=`"+uid+"`" {
				t.Error("unexpected index filter")
			}
		} else {
			if effect.Lane == "conversation-index" && r.URL.Query().Get("action") != "upsert" {
				t.Error("expected upsert")
			}
			d := json.NewDecoder(bytes.NewReader(body))
			d.UseNumber()
			var value any
			if err := d.Decode(&value); err != nil {
				t.Error(err)
			}
			var canonical bytes.Buffer
			encoder := json.NewEncoder(&canonical)
			encoder.SetEscapeHTML(false)
			if err := encoder.Encode(value); err != nil {
				t.Error(err)
			}
			body = bytes.TrimSpace(canonical.Bytes())
		}
		digest := hashHex(strings.ReplaceAll(string(body), uid, caseUID))
		if digest != effect.Digest {
			t.Errorf("index payload differs: %s", body)
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(c.Given.Providers[0].Respond.Status)
		if _, err := w.Write(c.Given.Providers[0].Respond.JSON); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		stub.Close()
		if int(calls.Load()) != len(c.Then.Effects) {
			t.Errorf("index calls: Go %d Python %d", calls.Load(), len(c.Then.Effects))
		}
	})
	return stub.URL
}
