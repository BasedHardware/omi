package synchttp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"maps"
	"mime/multipart"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type markCase struct {
	Name     string            `json:"name"`
	Path     string            `json:"path"`
	Original string            `json:"original"`
	Files    []string          `json:"files"`
	Request  map[string]string `json:"request"`
	Headers  map[string]string `json:"headers"`
	Status   int               `json:"status"`
	Body     any               `json:"body"`
	Outcome  string            `json:"outcome"`
	Client   string            `json:"client"`
}

type markFixture struct {
	Now       int64                         `json:"now"`
	Originals map[string][3]json.RawMessage `json:"originals"`
	Cases     []markCase                    `json:"cases"`
	Probes    []struct {
		Files  []string `json:"files"`
		Upload bool     `json:"upload"`
	} `json:"probes"`
}

// wire is a body as sorted JSON, for comparing.
func wire(t *testing.T, body any) string {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

// recordedMarks holds Python's own answers (testdata/record_retry_mark.py).
func recordedMarks(t *testing.T) markFixture {
	t.Helper()
	var f markFixture
	raw, err := os.ReadFile("testdata/retry_mark.json")
	if err != nil || json.Unmarshal(raw, &f) != nil || len(f.Cases) < 100 || len(f.Probes) < 5 {
		t.Fatal("missing Python contract cases", err)
	}
	return f
}

func (f markFixture) original(t *testing.T, name string) output {
	t.Helper()
	parts, ok := f.Originals[name]
	o := output{Reason: "sync_response"}
	if !ok || json.Unmarshal(parts[0], &o.Status) != nil || json.Unmarshal(parts[1], &o.Header) != nil || json.Unmarshal(parts[2], &o.Body) != nil {
		t.Fatal("bad original", name)
	}
	return o
}

type markSeen struct{ method, outcome, client, reason string }

type markBench struct {
	seen    []markSeen
	path    string
	handle  func(context.Context, apix.Input) (output, error)
	handler http.Handler
}

func openMarks(t *testing.T, now int64, path string, deps apitest.Deps) *markBench {
	t.Helper()
	b := &markBench{path: path}
	p := Ports{Clock: clock.Fixed{T: time.Unix(now, 0)}, RetryMarked: func(method, outcome, client, reason string) {
		b.seen = append(b.seen, markSeen{method, outcome, client, reason})
	}}
	policy := routePolicy("POST", path)
	policy.StreamUpload = path == local
	u := apix.Unit{Name: "synchttp", Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "POST", Pattern: path, Policy: policy, Refused: p.settle,
		Handle: apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
			func(ctx context.Context, _ apix.Call, in apix.Input) (output, error) { return b.handle(ctx, in) },
			func(o output) output { return o })}}}
	if deps.Gate == nil {
		deps.Gate = apitest.OpenGate{}
	}
	deps.Limiter = apitest.Unlimited{}
	b.handler = apitest.Open(t, u, deps).Handler()
	return b
}

func markRequest(t *testing.T, path string, files []string, headers map[string]string) *http.Request {
	t.Helper()
	var body bytes.Buffer
	w := multipart.NewWriter(&body)
	if err := w.WriteField("note", "x"); err != nil {
		t.Fatal(err)
	}
	for _, name := range files {
		part, err := w.CreateFormFile("files", name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write([]byte("audio")); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, path, &body)
	r.Header.Set("Authorization", apitest.Bearer("mark-owner"))
	r.Header.Set("Content-Type", w.FormDataContentType())
	for k, v := range headers {
		r.Header.Set(k, v)
	}
	return r
}

func (b *markBench) send(r *http.Request) *httptest.ResponseRecorder {
	b.seen = nil
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, r)
	return w
}

func sameAnswer(t *testing.T, w *httptest.ResponseRecorder, want markCase) {
	t.Helper()
	var body any
	if w.Body.Len() > 0 && json.Unmarshal(w.Body.Bytes(), &body) != nil {
		t.Errorf("%s: not JSON: %s", want.Name, w.Body)
	}
	if w.Code != want.Status || wire(t, body) != wire(t, want.Body) {
		t.Errorf("%s: got %d %s, Python %d %v", want.Name, w.Code, w.Body, want.Status, want.Body)
	}
	for _, key := range []string{"Retry-After", "X-Omi-Record-Retry", "X-Omi-Rate-Limit-Reason"} {
		if got := w.Header().Get(key); got != want.Headers[strings.ToLower(key)] {
			t.Errorf("%s: %s %q, Python %q", want.Name, key, got, want.Headers[strings.ToLower(key)])
		}
	}
}

// Every case is answered twice: by a handler that parsed the upload, and by one that
// refused before reading it.
func TestUploadRefusalMatchesPython(t *testing.T) {
	f := recordedMarks(t)
	for _, tc := range f.Cases {
		for _, parsed := range []bool{true, false} {
			b := openMarks(t, f.Now, tc.Path, apitest.Deps{})
			b.handle = func(_ context.Context, in apix.Input) (output, error) {
				if parsed {
					parts(in, false)
				}
				return f.original(t, tc.Original), nil
			}
			sameAnswer(t, b.send(markRequest(t, tc.Path, tc.Files, tc.Request)), tc)
			if tc.Outcome == "" {
				if len(b.seen) != 0 {
					t.Errorf("%s: counted a permanent answer %v", tc.Name, b.seen)
				}
				continue
			}
			if len(b.seen) != 1 || b.seen[0].method != "POST" || b.seen[0].outcome != tc.Outcome || b.seen[0].client != tc.Client {
				t.Errorf("%s: counted %v, Python %s %s", tc.Name, b.seen, tc.Outcome, tc.Client)
			}
		}
	}
}

// The recorded originals are the answers Go builds, so the cases above cannot drift from them.
func TestRecordedOriginalsAreGoAnswers(t *testing.T) {
	f := recordedMarks(t)
	noon := Batch{Lane: "backfill", Received: time.Unix(f.Now, 0)}
	for name, got := range map[string]output{
		"unavailable":     workerError(ErrUnavailable),
		"cutover":         policyResult(Admission{Standby: true}, &noon),
		"backfill_paused": policyResult(Admission{BackfillPaused: true}, &noon),
		"daily_cap":       policyResult(Admission{DailyCap: true}, &noon),
	} {
		want := f.original(t, name)
		if got.Status != want.Status || !maps.Equal(got.Header, want.Header) || wire(t, got.Body) != wire(t, want.Body) {
			t.Errorf("%s: Go builds %d %v %v", name, got.Status, got.Header, got.Body)
		}
	}
}

func TestProbeSendsStoppableFilesToUpload(t *testing.T) {
	f := recordedMarks(t)
	var seen int
	p := Ports{Clock: clock.Fixed{T: time.Unix(f.Now, 0)}, RetryMarked: func(method, outcome, _, _ string) {
		if method == "PUT" && outcome == "probe_to_upload" {
			seen++
		}
	}}
	for _, tc := range f.Probes {
		q := Probe{Conversation: "c", Files: []Claim{}}
		for _, name := range tc.Files {
			q.Files = append(q.Files, Claim{Name: name, SHA256: strings.Repeat("a", 64)})
		}
		body, err := json.Marshal(q)
		if err != nil {
			t.Fatal(err)
		}
		lookup := ""
		in := apix.Input{Body: body, Query: func(string) []string { return nil }, Header: func(name string) string {
			if name == "X-Omi-Wal-Receipt" {
				return lookup
			}
			return ""
		}}
		seen = 0
		if o := p.settleProbe(in, pending(30)); (o.Status == 204) != tc.Upload || (seen == 1) != tc.Upload {
			t.Errorf("%v: %d, counted %d", tc.Files, o.Status, seen)
		}
		if o := p.settleProbe(in, workerError(ErrPrivacyBlocked)); o.Status != 409 {
			t.Errorf("%v: permanent answer became %d", tc.Files, o.Status)
		}
		lookup = "lookup"
		if o := p.settleProbe(in, pending(30)); o.Status != 503 {
			t.Errorf("%v: receipt lookup became %d", tc.Files, o.Status)
		}
	}
}

type outageGate struct{}

func (outageGate) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{}, errors.New("gate down")
}

type outageAuth struct{}

func (outageAuth) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return apix.Principal{}, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Authorization temporarily unavailable"}
}

type scratchFile struct{ *os.File }

type failedHop struct{ consume bool }

func (f failedHop) RoundTrip(r *http.Request) (*http.Response, error) {
	if f.consume {
		if _, err := io.Copy(io.Discard, r.Body); err != nil {
			return nil, err
		}
	}
	return nil, errors.Join(errors.New("no route"), r.Body.Close())
}

func markProxy(t *testing.T, candidate bool, hop http.RoundTripper) *apix.UploadProxy {
	t.Helper()
	target := &url.URL{Scheme: "http", Host: "incumbent.invalid"}
	return &apix.UploadProxy{Candidate: func(*http.Request) bool { return candidate },
		Scratch: func() (apix.UploadScratch, error) {
			file, err := os.CreateTemp(t.TempDir(), "upload")
			return scratchFile{file}, err
		},
		Handler: &httputil.ReverseProxy{Rewrite: func(p *httputil.ProxyRequest) { p.SetURL(target) },
			Transport: hop, ErrorHandler: apix.UploadUnreachable}}
}

type incumbent503 struct{}

func (incumbent503) RoundTrip(r *http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusServiceUnavailable, Request: r, Header: http.Header{"Retry-After": {"7"}},
		Body: io.NopCloser(strings.NewReader(`{"code":"sync_batch_unavailable"}`))}, r.Body.Close()
}

// Refusals the shell and the proxy make, where no handler named the files.
func TestShellUploadRefusals(t *testing.T) {
	f := recordedMarks(t)
	recorded := map[string]markCase{}
	for _, tc := range f.Cases {
		recorded[tc.Name] = tc
	}
	forward := func(parse bool) func(context.Context, apix.Input) (output, error) {
		return func(_ context.Context, in apix.Input) (output, error) {
			if parse {
				parts(in, false)
			}
			return output{ForwardUpload: true}, nil
		}
	}
	down := make(apix.Authenticators)
	down[apix.AuthFirebaseUser], down[apix.AuthAdminKeyUID] = outageAuth{}, outageAuth{}
	for _, tc := range []struct {
		name, original string
		deps           apitest.Deps
		handle         func(context.Context, apix.Input) (output, error)
		reason         string
		// blind marks a body the transport already owns: its names cannot be read, so it counts as old.
		blind bool
	}{
		{"gate", "gate", apitest.Deps{Gate: outageGate{}}, nil, "gate_unavailable", false},
		{"auth", "auth", apitest.Deps{Auth: down}, nil, "auth_unavailable", false},
		{"handler error", "auth", apitest.Deps{}, func(context.Context, apix.Input) (output, error) {
			return output{}, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Authorization temporarily unavailable"}
		}, "auth_unavailable", false},
		{"failed hop after parsing", "empty", apitest.Deps{UploadProxy: markProxy(t, true, failedHop{})}, forward(true), "unknown", false},
		{"failed hop, slot busy", "empty", apitest.Deps{UploadProxy: markProxy(t, true, failedHop{consume: true})}, forward(false), "unknown", false},
		{"failed streamed hop", "empty", apitest.Deps{UploadProxy: markProxy(t, false, failedHop{consume: true})}, nil, "unknown", true},
	} {
		b := openMarks(t, f.Now, local, tc.deps)
		b.handle = tc.handle
		for _, age := range []string{"old", "fresh"} {
			sent := recorded[tc.original+" "+local+" ios "+age]
			want := sent
			if tc.blind {
				want = recorded[tc.original+" "+local+" ios old"]
			}
			t.Run(tc.name+" "+age, func(t *testing.T) {
				sameAnswer(t, b.send(markRequest(t, local, sent.Files, sent.Request)), want)
				if len(b.seen) != 1 || b.seen[0] != (markSeen{"POST", want.Outcome, want.Client, tc.reason}) {
					t.Errorf("counted %v", b.seen)
				}
			})
		}
	}

	// An incumbent's 503 is already in its final form.
	b := openMarks(t, f.Now, local, apitest.Deps{UploadProxy: markProxy(t, false, incumbent503{})})
	old := recorded["unavailable "+local+" ios old"]
	if w := b.send(markRequest(t, local, old.Files, old.Request)); w.Code != 503 || w.Body.String() != `{"code":"sync_batch_unavailable"}` ||
		w.Header().Get("Retry-After") != "7" || w.Header().Get("X-Omi-Record-Retry") != "" || len(b.seen) != 0 {
		t.Errorf("incumbent answer changed: %d %v %s", w.Code, w.Header(), w.Body)
	}
}

// The fourth concurrent upload is refused before admission, and the body of a
// client the rule does not cover stays unread.
func TestBusyUploadRefusal(t *testing.T) {
	f := recordedMarks(t)
	b := openMarks(t, f.Now, local, apitest.Deps{})
	entered, release := make(chan struct{}, 3), make(chan struct{})
	b.handle = func(context.Context, apix.Input) (output, error) {
		entered <- struct{}{}
		<-release
		return output{Status: 202}, nil
	}
	done := make(chan struct{}, 3)
	for range 3 {
		r := markRequest(t, local, []string{"held_1.bin"}, nil)
		go func() {
			b.handler.ServeHTTP(httptest.NewRecorder(), r)
			done <- struct{}{}
		}()
		<-entered
	}
	for _, tc := range f.Cases {
		if tc.Path != local || tc.Original != "empty" {
			continue
		}
		r := markRequest(t, local, tc.Files, tc.Request)
		sameAnswer(t, b.send(r), tc)
		rest, err := io.ReadAll(r.Body)
		if tc.Client == "other" && (err != nil || len(rest) == 0) {
			t.Errorf("%s: read the body of an unaffected client", tc.Name)
		}
	}
	close(release)
	for range 3 {
		<-done
	}
}

// A body that ends early cannot prove that every file is recent.
func TestUnreadableUploadCountsAsOld(t *testing.T) {
	f := recordedMarks(t)
	b := openMarks(t, f.Now, local, apitest.Deps{Gate: outageGate{}})
	for _, tc := range f.Cases {
		if tc.Name != "gate "+local+" ios fresh" {
			continue
		}
		whole := markRequest(t, local, tc.Files, tc.Request)
		raw, err := io.ReadAll(whole.Body)
		if err != nil {
			t.Fatal(err)
		}
		whole.Body = io.NopCloser(bytes.NewReader(raw[:len(raw)-20]))
		if w := b.send(whole); w.Code != 503 || w.Header().Get("X-Omi-Record-Retry") != "missing-jobs-v1" {
			t.Errorf("truncated upload: %d %v %s", w.Code, w.Header(), w.Body)
		}
		return
	}
	t.Fatal("missing case")
}

// stalledWriter maps the shell's read deadline onto the client's end of a pipe.
type stalledWriter struct {
	*httptest.ResponseRecorder
	conn net.Conn
	left time.Duration
}

func (w *stalledWriter) SetReadDeadline(end time.Time) error {
	w.left = time.Until(end)
	return w.conn.SetReadDeadline(time.Now().Add(10 * time.Millisecond))
}

func TestStalledUploadIsStillAnswered(t *testing.T) {
	f := recordedMarks(t)
	b := openMarks(t, f.Now, local, apitest.Deps{Gate: outageGate{}})
	r := markRequest(t, local, nil, map[string]string{"X-App-Platform": "ios", "X-App-Build": "1898"})
	server, client := net.Pipe()
	r.Body, r.ContentLength = server, 1000
	w := &stalledWriter{ResponseRecorder: httptest.NewRecorder(), conn: server}
	b.handler.ServeHTTP(w, r)
	if err := errors.Join(client.Close(), server.Close()); err != nil {
		t.Fatal(err)
	}
	if w.Code != 503 || w.Header().Get("X-Omi-Record-Retry") != "missing-jobs-v1" || w.left <= 0 || w.left > 28*time.Second {
		t.Fatalf("stalled upload: %d %v, %v to read", w.Code, w.Header(), w.left)
	}
}

type partialHop struct{ bytes int64 }

func (h partialHop) RoundTrip(r *http.Request) (*http.Response, error) {
	_, err := io.CopyN(io.Discard, r.Body, h.bytes)
	return nil, errors.Join(errors.New("connection reset"), err)
}

// Once the old file has gone by, the fresh rest must not be taken for the whole upload.
func TestPartlyReadUploadCountsAsOld(t *testing.T) {
	f := recordedMarks(t)
	client := map[string]string{"X-App-Platform": "ios", "X-App-Build": "1898"}
	var files []string
	for _, tc := range f.Cases {
		if tc.Name == "one old file" {
			files = []string{tc.Files[1], tc.Files[0]}
		}
	}
	probe, err := io.ReadAll(markRequest(t, local, files, client).Body)
	if err != nil || len(files) != 2 {
		t.Fatal("missing case", err)
	}
	past := int64(bytes.Index(probe, []byte(files[0])) + len(files[0]))
	read := func(_ context.Context, in apix.Input) (output, error) {
		_, err := io.CopyN(io.Discard, in.Upload, past)
		return workerError(ErrUnavailable), err
	}
	for name, tc := range map[string]struct {
		deps   apitest.Deps
		handle func(context.Context, apix.Input) (output, error)
	}{
		"handler":      {apitest.Deps{}, read},
		"streamed hop": {apitest.Deps{UploadProxy: markProxy(t, false, partialHop{past})}, nil},
	} {
		b := openMarks(t, f.Now, local, tc.deps)
		b.handle = tc.handle
		if w := b.send(markRequest(t, local, files, client)); w.Code != 503 || w.Header().Get("X-Omi-Record-Retry") != "missing-jobs-v1" {
			t.Errorf("%s: %d %v %s", name, w.Code, w.Header(), w.Body)
		}
	}
}
