package mcpoauth

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// countingGate fails parity on any deletion-gate lookup: the unit must read no Firestore.
type countingGate struct{ n *int }

func (g countingGate) Status(context.Context, string) (apix.Marker, error) {
	*g.n++
	return apix.Marker{}, nil
}

// TestMetadataMatchesPython replays the golden that scripts/parity/mcp_metadata_oracle.py
// records from backend/routers/mcp_sse.py for host api.omi.me: status, Content-Type,
// Content-Length and body bytes must be equal, with the load balancer's forwarded headers.
// The _prod golden pins the issuer and resource production serves (apid's chart must set them).
func TestMetadataMatchesPython(t *testing.T) {
	t.Run("defaults", func(t *testing.T) { matchGolden(t, "testdata/metadata_golden.json", MetadataConfig{}) })
	t.Run("production", func(t *testing.T) {
		matchGolden(t, "testdata/metadata_golden_prod.json",
			MetadataConfig{Issuer: "https://api.omi.me", Resource: "https://api.omi.me/v1/mcp/sse"})
	})
}

func matchGolden(t *testing.T, path string, cfg MetadataConfig) {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var golden struct {
		Cases []struct {
			Method         string  `json:"method"`
			Path           string  `json:"path"`
			Body           string  `json:"body"`
			Status         int     `json:"status"`
			ContentType    *string `json:"content_type"`
			ContentLength  *string `json:"content_length"`
			FirestoreReads int     `json:"firestore_reads"`
		} `json:"cases"`
	}
	if err = json.Unmarshal(raw, &golden); err != nil || len(golden.Cases) != 8 {
		t.Fatal("golden", err, len(golden.Cases))
	}
	unit, err := MetadataUnit(cfg)
	if err != nil {
		t.Fatal(err)
	}
	gateReads := 0
	kit := apitest.Open(t, unit, apitest.Deps{Gate: countingGate{&gateReads}, Limiter: apitest.Unlimited{}})
	for _, c := range golden.Cases {
		req := httptest.NewRequestWithContext(t.Context(), c.Method, c.Path, nil)
		req.Host = "api.omi.me"
		req.Header.Set("X-Forwarded-Host", "api.omi.me")
		req.Header.Set("X-Forwarded-Proto", "https")
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		name := c.Method + " " + c.Path
		if w.Code != c.Status || w.Body.String() != c.Body || c.FirestoreReads != 0 {
			t.Errorf("%s: got %d %q, want %d %q (python reads %d)", name, w.Code, w.Body.String(), c.Status, c.Body, c.FirestoreReads)
		}
		if got, want := header(w, "Content-Type"), c.ContentType; !same(got, want) {
			t.Errorf("%s: Content-Type %v, want %v", name, deref(got), deref(want))
		}
		// A GET body's length is net/http's to frame; HEAD sets it explicitly, as Starlette does.
		if got, want := header(w, "Content-Length"), c.ContentLength; c.Method == http.MethodHead && !same(got, want) {
			t.Errorf("%s: Content-Length %v, want %v", name, deref(got), deref(want))
		}
	}
	if gateReads != 0 {
		t.Fatalf("deletion gate read %d times; the unit must read no Firestore", gateReads)
	}
}

// TestMetadataDeclarationMatchesUnit is the seam check readUnit enforces at boot.
func TestMetadataDeclarationMatchesUnit(t *testing.T) {
	d := MetadataDeclaration()
	u, err := MetadataUnit(MetadataConfig{Issuer: "https://api.omiapi.com", Resource: "https://api.omiapi.com/v1/mcp/sse"})
	if err != nil || d.Name != "mcp-metadata" || len(d.Routes) != 8 || len(u.Routes) != len(d.Routes) {
		t.Fatal(err, d.Name, len(d.Routes), len(u.Routes))
	}
	for i, r := range d.Routes {
		got := u.Routes[i]
		if got.Method != r.Method || got.Pattern != r.Pattern || got.Policy.Effect != apix.EffectPureRead ||
			r.Policy.Effect != apix.EffectPureRead || got.Policy.AuthActivity != apix.AuthReadOnly ||
			r.Policy.AuthActivity != apix.AuthReadOnly || r.Policy.Auth[0] != apix.AuthNone || r.Policy.Deletion != apix.GateNone {
			t.Fatalf("route %d: %s %s differs or is not a public pure read", i, r.Method, r.Pattern)
		}
	}
	// A configured host flows into every document; nothing comes from the request.
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/.well-known/oauth-protected-resource/v1/mcp", nil))
	if want := `{"resource":"https://api.omiapi.com/v1/mcp","authorization_servers":["https://api.omiapi.com"],`; w.Body.Len() < len(want) || w.Body.String()[:len(want)] != want {
		t.Fatalf("configured host: %s", w.Body)
	}
}

func header(w *httptest.ResponseRecorder, name string) *string {
	if v, ok := w.Result().Header[name]; ok {
		return &v[0]
	}
	return nil
}
func same(a, b *string) bool { return (a == nil) == (b == nil) && (a == nil || *a == *b) }
func deref(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}
