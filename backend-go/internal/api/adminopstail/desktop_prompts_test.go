package adminopstail

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type promptDocs []Object

func (d promptDocs) Prompts(context.Context, apix.Call) ([]Object, error) { return d, nil }

type uidAuth struct{}

func (uidAuth) Authenticate(_ context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	uid := strings.TrimPrefix(in.Header("Authorization"), "Bearer ")
	if uid == "" {
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "missing"}
	}
	return apix.Principal{Class: class, Tenant: uid}, nil
}

func TestPromptsSubset(t *testing.T) {
	if _, err := PromptsUnit(PromptsPorts{}); err == nil {
		t.Fatal("empty ports mounted")
	}
	decl := PromptsDeclaration()
	live, err := PromptsUnit(PromptsPorts{Prompts: promptDocs{}})
	if err != nil {
		t.Fatal(err)
	}
	if decl.Name != "desktop-prompts" || live.Name != decl.Name || len(decl.Routes) != 1 || len(live.Routes) != 1 {
		t.Fatal(decl.Name, len(decl.Routes), len(live.Routes))
	}
	d, l := decl.Routes[0], live.Routes[0]
	if d.Method != http.MethodGet || d.Pattern != "/v2/desktop/prompts" || d.Handle != nil || l.Handle == nil {
		t.Fatal(d.Method, d.Pattern)
	}
	if !slices.Equal(d.Policy.Auth, l.Policy.Auth) || d.Policy.Effect != l.Policy.Effect || d.Policy.AuthActivity != l.Policy.AuthActivity ||
		d.Policy.Effect != apix.EffectPureRead || d.Policy.AuthActivity != apix.AuthReadOnly ||
		!slices.Equal(d.Policy.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) || d.Policy.DataDomain != apix.DomainUserProfile || d.Policy.RateLimit != apix.NoRateLimit() ||
		d.Policy.Deletion != apix.GateEnforced || !d.AllowsReadOnly(func(string, string) bool { return false }) {
		t.Fatalf("%+v", d.Policy)
	}
}

// number restores Firestore's integer and double types from the Python vectors.
func firestoreTypes(v any) any {
	switch x := v.(type) {
	case map[string]any:
		for k, e := range x {
			x[k] = firestoreTypes(e)
		}
	case []any:
		for i, e := range x {
			x[i] = firestoreTypes(e)
		}
	case json.Number:
		if n, err := x.Int64(); err == nil && !strings.ContainsAny(x.String(), ".eE") {
			return n
		}
		if f, err := x.Float64(); err == nil {
			return f
		}
	}
	return v
}

// canonical re-encodes JSON with sorted keys, from raw bytes or an already decoded value.
func canonical(t *testing.T, raw []byte, decoded ...any) string {
	t.Helper()
	var v any
	if len(decoded) > 0 {
		v = decoded[0]
	} else if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatal(err)
	}
	out, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(out)
}

// TestPromptsPythonVectors replays answers recorded from backend/routers/desktop_prompts.py
// (testdata/prompts_vectors.py) through the mounted subset unit.
func TestPromptsPythonVectors(t *testing.T) {
	raw, err := os.ReadFile("testdata/prompts_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var vectors struct {
		Docs  []any `json:"docs"`
		Cases []struct {
			UID     string      `json:"uid"`
			Channel string      `json:"channel"`
			Build   json.Number `json:"build"`
			Want    any         `json:"want"`
		} `json:"cases"`
	}
	if err = dec.Decode(&vectors); err != nil {
		t.Fatal(err)
	}
	docs := promptDocs{}
	for _, d := range vectors.Docs {
		doc, ok := firestoreTypes(d).(map[string]any)
		if !ok {
			t.Fatal("vector doc is not an object")
		}
		docs = append(docs, doc)
	}
	u, err := PromptsUnit(PromptsPorts{Prompts: docs})
	if err != nil {
		t.Fatal(err)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = uidAuth{}
	h := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Auth: auth}).Handler()
	get := func(uid, query string) *httptest.ResponseRecorder {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/desktop/prompts"+query, nil)
		if uid != "" {
			r.Header.Set("Authorization", "Bearer "+uid)
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w
	}
	if len(vectors.Cases) == 0 {
		t.Fatal("no vectors")
	}
	for _, c := range vectors.Cases {
		w := get(c.UID, "?"+url.Values{"channel": {c.Channel}, "build": {c.Build.String()}}.Encode())
		if w.Code != 200 {
			t.Fatal(w.Code, w.Body.String())
		}
		got, want := canonical(t, w.Body.Bytes()), canonical(t, nil, c.Want)
		if got != want {
			t.Errorf("%s %s %s:\n got  %s\n want %s", c.UID, c.Channel, c.Build, w.Body.String(), want)
		}
	}
	// Defaults match FastAPI's channel='stable', build=0.
	if a, b := get("user-a", ""), get("user-a", "?channel=stable&build=0"); a.Code != 200 || a.Body.String() != b.Body.String() {
		t.Fatal(a.Code, a.Body.String(), b.Body.String())
	}
	for query, status := range map[string]int{"?build=abc": 422, "?build=1.5": 422, "?build=" + strconv.Itoa(7): 200} {
		if w := get("user-a", query); w.Code != status {
			t.Errorf("%s: %d %s", query, w.Code, w.Body.String())
		}
	}
	if w := get("", ""); w.Code != 401 {
		t.Fatal(w.Code)
	}
}
