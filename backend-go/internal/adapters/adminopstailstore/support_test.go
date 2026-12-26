package adminopstailstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"google.golang.org/api/idtoken"

	store "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPythonSupportIAM(t *testing.T) {
	type result struct {
		Status int               `json:"status"`
		Body   map[string]string `json:"body"`
	}
	var cases []struct {
		Headers  map[string]string `json:"headers"`
		Disabled string            `json:"disabled"`
		Claims   map[string]any    `json:"claims"`
		Expected result            `json:"expected"`
		Health   result            `json:"health"`
	}
	data, err := os.ReadFile("../../../parity/port_goldens/support_iam.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) != 24 {
		t.Fatalf("IAM cases %d: %v", len(cases), err)
	}
	b := docstoretest.Open(t)
	for i, c := range cases {
		caller := store.SupportCaller{Audience: "test", Callers: []string{"fixture@example.org"}, Validate: func(_ context.Context, token, aud string) (*idtoken.Payload, error) {
			if token != "fixture" || aud != "test" || c.Claims == nil {
				return nil, errors.New("unverified fixture")
			}
			audience, hasAudience := c.Claims["aud"].(string)
			issuer, hasIssuer := c.Claims["iss"].(string)
			if !hasAudience || !hasIssuer {
				return nil, errors.New("missing claims")
			}
			return &idtoken.Payload{Audience: audience, Issuer: issuer, Claims: c.Claims}, nil
		}}
		switch c.Disabled {
		case "audience":
			caller.Audience = ""
		case "callers":
			caller.Callers = nil
		}
		h := setupCaller(t, b, caller)
		count := 0
		for _, e := range examples() {
			want := c.Expected
			if e.name == "health" {
				want = c.Health
			} else if e.class != apix.AuthSupportCaller {
				continue
			}
			path, _, _ := strings.Cut(e.url, "?")
			r := httptest.NewRequestWithContext(t.Context(), e.method, path, nil)
			for k, v := range c.Headers {
				r.Header.Set(k, v)
			}
			w := httptest.NewRecorder()
			h.ServeHTTP(w, r)
			var body map[string]string
			if w.Code != want.Status || w.Header().Get("Content-Type") != "application/json" || json.Unmarshal(w.Body.Bytes(), &body) != nil || !maps.Equal(body, want.Body) {
				t.Fatalf("case %d %s: got %d %s %s, want %v", i, path, w.Code, w.Header().Get("Content-Type"), w.Body, want)
			}
			count++
		}
		if count != 16 {
			t.Fatal(count)
		}
	}
	if rows, err := b.Raw.Collection("support_actions").Documents(t.Context()).GetAll(); err != nil || len(rows) != 0 {
		t.Fatalf("unexpected audits %d: %v", len(rows), err)
	}
}
