package main

import (
	"encoding/json"
	"net/url"
	"testing"
)

func TestAProviderRowMatchesOnMethodPathQueryAndBodyAndAnUnplannedCallAnswers599(t *testing.T) {
	var rows []providerRow
	spec := `[
	  {"lane": "releases", "match": {"path": "/repos/x/releases", "query": {"page": "2"}}, "respond": {"status": 502, "json": {"page": 2}}},
	  {"lane": "releases", "match": {"method": "GET", "path": "/repos/x/releases"}, "respond": {"json": [{"tag": "v1"}]}},
	  {"lane": "llm.mini", "match": {"path": "/v1/chat", "body_contains": ["hello"]}, "respond": {"json": {"ok": true}}}
	]`
	if err := json.Unmarshal([]byte(spec), &rows); err != nil {
		t.Fatal(err)
	}
	stub := &providerStub{}
	stub.arm(rows)

	calls := []struct {
		method, path, query, body string
		want                      int
	}{
		{"GET", "/repos/x/releases", "per_page=100&page=1", "", 200},
		{"GET", "/repos/x/releases", "per_page=100&page=2", "", 502},
		{"POST", "/v1/chat", "", `{"prompt":"hello there"}`, 200},
		{"POST", "/v1/chat", "", `{"prompt":"other"}`, 599},
		{"POST", "/repos/x/releases", "page=1", "", 599},
	}
	for _, c := range calls {
		query, err := url.ParseQuery(c.query)
		if err != nil {
			t.Fatal(err)
		}
		if got, _ := stub.answer(c.method, c.path, query, []byte(c.body)); got != c.want {
			t.Errorf("%s %s?%s answered %d, want %d", c.method, c.path, c.query, got, c.want)
		}
	}
	taken, unmatched, prompt := stub.taken()
	if len(taken) != 3 || len(unmatched) != 2 {
		t.Fatalf("logged %d call(s) and %d unmatched, want 3 and 2", len(taken), len(unmatched))
	}
	if taken[0].Path != "/repos/x/releases" || taken[0] != taken[1] {
		t.Errorf("two pages of one call must log as the same effect: %+v, %+v", taken[0], taken[1])
	}
	if prompt != int64(len("hello there")) {
		t.Errorf("prompt bytes = %d, want only the llm lane's strings", prompt)
	}
}
