package paymentstail_test

import (
	"bytes"
	"encoding/json"
	"net/http/httptest"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestPythonReturnPages(t *testing.T) {
	data, err := os.ReadFile("testdata/pages.json")
	if err != nil {
		t.Fatal(err)
	}
	var pages map[string]struct {
		URLs    map[string]string `json:"urls"`
		Status  int               `json:"status"`
		Headers map[string]string `json:"headers"`
		Body    any               `json:"body"`
	}
	if err := json.Unmarshal(data, &pages); err != nil {
		t.Fatal(err)
	}
	unit := paymentstail.ReturnPages()
	apitest.CheckPolicies(t, unit)
	h := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	count := 0
	for key, p := range pages {
		for name, url := range p.URLs {
			count++
			t.Run(key+"/"+name, func(t *testing.T) {
				req := httptest.NewRequestWithContext(t.Context(), "GET", url, nil)
				if name == "malformed" {
					req.Header.Set("Authorization", "Bearer invalid")
				}
				w := httptest.NewRecorder()
				h.ServeHTTP(w, req)
				if w.Code != p.Status {
					t.Errorf("got %d want %d", w.Code, p.Status)
				}
				for k, v := range p.Headers {
					if w.Header().Get(k) != v {
						t.Errorf("%s got %q want %q", k, w.Header().Get(k), v)
					}
				}
				var got any = map[string]any{"$text": w.Body.String()}
				if p.Status == 422 {
					if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
						t.Fatal(err)
					}
				}
				actual, err := json.Marshal(got)
				if err != nil {
					t.Fatal(err)
				}
				expected, err := json.Marshal(p.Body)
				if err != nil {
					t.Fatal(err)
				}
				if !bytes.Equal(actual, expected) {
					t.Errorf("got %q want %q", got, p.Body)
				}
			})
		}
	}
	if count != 28 {
		t.Fatalf("replayed %d cases", count)
	}
}
