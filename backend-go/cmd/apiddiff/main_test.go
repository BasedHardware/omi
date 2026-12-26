package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
)

const manifest = `[
{"method":"GET","path":"/items/{id}","unit":"demo","effect":"pure_read","mountable_in_mode":true},
{"method":"GET","path":"/items/list","effect":"read_with_cache","mountable_in_mode":true},
{"method":"GET","path":"/items/blocked","effect":"mutation","mountable_in_mode":true},
{"method":"GET","path":"/items/off","effect":"pure_read","mountable_in_mode":false},
{"method":"HEAD","path":"/health","effect":"pure_read","mountable_in_mode":true},
{"method":"POST","path":"/items/list","effect":"pure_read","mountable_in_mode":true},
{"method":"GET","path":"/{$}","effect":"pure_read","mountable_in_mode":true}]`
const one = `{"method":"GET","path":"/items/7"}`

func invoke(t *testing.T, py, g, cases string, want int, extra ...string) apiddiff.Report {
	t.Helper()
	dir := t.TempDir()
	file, out := filepath.Join(dir, "cases"), filepath.Join(dir, "out")
	if err := os.WriteFile(file, []byte(cases), 0600); err != nil {
		t.Fatal(err)
	}
	args := []string{"--python-base", py, "--go-base", g, "--cases", file, "--json-out", out}
	var stdout, stderr bytes.Buffer
	got := run(t.Context(), append(args, extra...), strings.NewReader(manifest), &stdout, &stderr)
	if got != want {
		t.Fatalf("exit %d want %d: %s %s", got, want, &stdout, &stderr)
	}
	var r apiddiff.Report
	if got == 2 {
		return r
	}
	if !strings.Contains(stdout.String(), "unsupported_method") || !strings.Contains(stdout.String(), "excluded") {
		t.Fatal(&stdout)
	}
	data, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &r); err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(data, []byte("counters")) || bytes.Contains(data, []byte("private")) {
		t.Fatal("report leaked request or body")
	}
	return r
}

func server(t *testing.T, status int, media, body string) string {
	t.Helper()
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", media)
		w.WriteHeader(status)
		if _, err := io.WriteString(w, body); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(s.Close)
	return s.URL
}

func TestParity(t *testing.T) {
	const media = "application/json"
	for _, tc := range []struct {
		a, b        string
		code        int
		media, diff string
	}{
		{`{"a":1,"b":"private"}`, `{"b":"private","a":1}`, 200, media, ""},
		{"null", "[]", 200, media, "null vs []"},
		{"null", "{}", 200, media, "null vs {}"},
		{"{}", `{"x":null}`, 200, media, "missing vs null"},
		{"1", "1.0", 200, media, "int vs float"},
		{"true", "1", 200, media, "bool vs int"},
		{"1", "1", 404, media, "status"},
		{"1", "1", 200, "text/plain", "media_type"},
	} {
		want := 1
		if tc.diff == "" {
			want = 0
		}
		r := invoke(t, server(t, 200, media+"; charset=utf-8", tc.a), server(t, tc.code, tc.media, tc.b), "["+one+"]", want)
		if r.Failed != want || !strings.Contains(strings.Join(r.Results[0].Differences, ","), tc.diff) {
			t.Fatal(r)
		}
	}
}

func TestCoverageAndOrdering(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/items/list" {
			if !slices.Equal(r.URL.Query()["q"], []string{"a&b", "", "雪"}) || !slices.Equal(r.Header.Values("X-Test"), []string{"private", "second"}) {
				t.Error("missing query/header")
			}
			time.Sleep(10 * time.Millisecond)
		}
		w.Header().Set("X-Firestore-Read-Count", "4")
		w.WriteHeader(http.StatusNoContent)
	}))
	defer s.Close()
	cases := `{"method":"GET","path":"/items/list","query":{"q":["a&b","","雪"]},"headers":{"X-Test":["private","second"]}}
{"method":"HEAD","path":"/health"}
{"method":"GET","path":"/"}`
	r := invoke(t, s.URL, s.URL, cases, 0)
	for i, index := range []int{1, 4, 6} {
		v := r.Results[i]
		if v.RouteIndex != index || v.Case != i+1 || r.Routes[index].Cases != 1 {
			t.Fatal(r)
		}
	}
	if r.Routes[0].State != "uncovered" || r.Routes[5].State != "unsupported_method" || r.Routes[2].State != "excluded" || r.Routes[3].State != "excluded" {
		t.Fatal(r)
	}
}

func TestRefusalsBeforeDispatch(t *testing.T) {
	var calls atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls.Add(1) }))
	defer s.Close()
	for _, bad := range []string{"", "https://api.omi.me", "http://API.OMI.ME.:8080", "http://localhost@api.omi.me", "http://example.org", "http://[::1]:0", "http://127.0.0.1/path"} {
		invoke(t, bad, s.URL, one, 2)
		invoke(t, s.URL, bad, one, 2)
	}
	for _, bad := range []string{
		`{"method":"GET","path":"/items/list","tolerance_tags":["ignored"]}`,
		`{"method":"POST","path":"/items/list"}`, `{"method":"DELETE","path":"/items/7"}`,
		`{"method":"HEAD","path":"/items/7"}`, `{"method":"GET","path":"/items/off"}`,
		`{"method":"GET","path":"/items/blocked"}`, `{"method":"GET","path":"/unknown"}`,
		`{"method":"GET","path":"//api.omi.me"}`, `{"method":"GET","path":"/items/%2f"}`,
		`{"method":"GET","path":"/items/7","headers":{"X-HTTP-Method-Override":"POST"}}`,
		`{"method":"GET","path":"/items/7","headers":{"X-Test":["a","b\nc"]}}`,
		`{"method":"GET","path":"/items/7","query":{"q":[null]}}`, "null", "{",
	} {
		invoke(t, s.URL, s.URL, one+"\n"+bad, 2)
	}
	invoke(t, s.URL, s.URL, "[]", 2)
	invoke(t, s.URL, s.URL, one, 2, "--concurrency", "0")
	if calls.Load() != 0 {
		t.Fatal("request sent")
	}
}

func TestTimeoutAndRedirect(t *testing.T) {
	slow := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) { <-r.Context().Done() }))
	defer slow.Close()
	r := invoke(t, slow.URL, slow.URL, one, 1, "--timeout", "30ms")
	if r.Results[0].Python.Error != "timeout" || r.Routes[0].Samples != 0 {
		t.Fatal(r)
	}
	var calls atomic.Int32
	redirect := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		http.Redirect(w, r, "/elsewhere", http.StatusFound)
	}))
	defer redirect.Close()
	r = invoke(t, redirect.URL, redirect.URL, one, 0)
	if calls.Load() != 2 || r.Results[0].Go.Status != http.StatusFound {
		t.Fatal(r)
	}
}

func TestDeterministicJSON(t *testing.T) {
	r := apiddiff.Summarize([]apiddiff.Route{{}}, []apiddiff.Result{{Python: apiddiff.Response{Micros: 10}, Go: apiddiff.Response{Micros: 4}}})
	file := filepath.Join(t.TempDir(), "out")
	var first []byte
	for range 10 {
		if err := writeReport(io.Discard, file, r); err != nil {
			t.Fatal(err)
		}
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if first != nil && !bytes.Equal(first, data) {
			t.Fatal("unstable report")
		}
		first = data
	}
}

func TestRequireCoverage(t *testing.T) {
	url := server(t, 200, "application/json", "{}")
	if r := invoke(t, url, url, one, 1, "--require-coverage"); r.Uncovered != 3 || r.Failed != 0 {
		t.Fatal(r)
	}
	all := one + `
{"method":"GET","path":"/items/list"}
{"method":"GET","path":"/"}
{"method":"HEAD","path":"/health"}`
	if r := invoke(t, url, url, all, 0, "--require-coverage"); r.Uncovered != 0 {
		t.Fatal(r)
	}
}

func TestStripAcceptEncoding(t *testing.T) {
	var calls atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if _, ok := r.Header["Accept-Encoding"]; ok {
			t.Error("compression requested")
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer s.Close()
	invoke(t, s.URL, s.URL, `{"method":"GET","path":"/items/7","headers":{"accept-encoding":"gzip"}}`, 0)
	if calls.Load() != 2 {
		t.Fatal(calls.Load())
	}
}

func TestCoverageOnly(t *testing.T) {
	file := filepath.Join(t.TempDir(), "cases")
	if err := os.WriteFile(file, []byte(one), 0600); err != nil {
		t.Fatal(err)
	}
	args := []string{"--coverage-only", "--require-coverage", "--cases", file}
	for _, tc := range []struct {
		dump string
		want int
	}{
		{manifest, 1},
		{manifest[:strings.Index(manifest, "},")+1] + "]", 0},
		{"[]", 2},
	} {
		var out bytes.Buffer
		if got := run(t.Context(), args, strings.NewReader(tc.dump), &out, io.Discard); got != tc.want || strings.Contains(out.String(), "match") {
			t.Errorf("got %d want %d: %s", got, tc.want, &out)
		}
	}
	if got := run(t.Context(), append(args, "--python-base", "http://127.0.0.1"), strings.NewReader(manifest), io.Discard, io.Discard); got != 2 {
		t.Fatal("ignored supplied parity origin")
	}
}
