package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"
)

func TestRawBodyDelivery(t *testing.T) {
	t.Parallel()
	raw := "name=caf%C3%A9&duplicate=1&duplicate=2\n"
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got, err := io.ReadAll(r.Body)
		if err != nil || string(got) != raw || r.Header.Get("Content-Type") != "application/x-www-form-urlencoded" {
			t.Errorf("body=%q header=%q err=%v", got, r.Header.Get("Content-Type"), err)
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer srv.Close()
	d := daemon{base: srv.URL, client: srv.Client()}
	request := when{Method: http.MethodPost, Path: "/", Headers: [][2]string{{"Content-Type", "application/x-www-form-urlencoded"}}, Text: &raw}
	if status, _, _, err := d.send(t.Context(), request); status != http.StatusNoContent || err != nil {
		t.Fatalf("status=%d err=%v", status, err)
	}
	request.JSON = json.RawMessage(`{}`)
	if _, _, _, err := d.send(t.Context(), request); err == nil {
		t.Fatal("ambiguous body was sent")
	}
}

func TestProviderQueryContains(t *testing.T) {
	t.Parallel()
	var row providerRow
	if err := decodeJSON([]byte(`{"match":{"method":"GET","query":{"old":"1"},"query_contains":{"new":""}}}`), &row); err != nil {
		t.Fatal(err)
	}
	query := url.Values{"old": {"1"}, "new": {"different", ""}, "extra": {"2"}}
	if !rowMatches(row, "GET", "/", query, nil) || rowMatches(row, "POST", "/", query, nil) {
		t.Fatal("expected only GET to match")
	}
	delete(query, "new")
	if rowMatches(row, "GET", "/", query, nil) {
		t.Fatal("missing query parameter matched")
	}
}

func TestD1ReadAllowance(t *testing.T) {
	t.Parallel()
	for _, tt := range []struct {
		name               string
		rules              []string
		reads, fence, gate int64
		over               bool
	}{
		{"declared", []string{"D1"}, 2, 1, 0, false},
		{"undeclared", nil, 2, 1, 0, true},
		{"extra ordinary read", []string{"D1"}, 3, 1, 0, true},
		{"extra gate read", []string{"D1"}, 3, 1, 1, true},
		{"retried fence", []string{"D1"}, 3, 2, 0, false},
	} {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			one := caseFile{Then: &outcome{Cost: cost{Reads: 1}}, Rules: tt.rules}
			compared, err := one.compare(&outcome{Cost: cost{Reads: tt.reads, FenceReads: tt.fence, GateReads: tt.gate}}, window{})
			if err != nil || reports(compared, kindCostReads) != tt.over {
				t.Fatalf("comparison=%+v error=%v, want over=%v", compared, err, tt.over)
			}
		})
	}
}

func TestNormalizationScopeAndGoOnlyHeader(t *testing.T) {
	t.Parallel()
	one := syntheticCases()[2]
	got := cloneOutcome(one.Then)
	got.Headers = map[string]string{"x-omi-catalog-age": "0"}
	gotBody := map[string]any{"members": []any{"b", "a"}, "id": "0123456789abcdef0123456789abcdef"}
	got.Body = gotBody
	clean, err := one.compare(got, window{})
	if err != nil || len(clean.differences) != 0 {
		t.Fatalf("comparison=%+v error=%v", clean, err)
	}
	got.Headers["x-undeclared"] = "1"
	one.Then.Body = map[string]any{"members": []any{"a", "b"}, "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "ordered": []any{"a", "b"}}
	gotBody["ordered"] = []any{"b", "a"}
	compared, err := one.compare(got, window{})
	if err != nil || !reports(compared, kindExtra) || !reports(compared, kindValue) {
		t.Fatalf("comparison=%+v error=%v", compared, err)
	}
}
