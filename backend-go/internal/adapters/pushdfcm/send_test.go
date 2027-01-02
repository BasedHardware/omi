package pushdfcm

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// memTokens is an in-memory Tokens.
type memTokens struct {
	mu      sync.Mutex
	tokens  []string
	err     error
	removed []string
	rmErr   error
}

func (m *memTokens) Tokens(context.Context, string) ([]string, error) { return m.tokens, m.err }

func (m *memTokens) Remove(_ context.Context, _ string, refused map[string]string, _ time.Time) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.removed = slices.AppendSeq(m.removed, maps.Keys(refused))
	return m.rmErr
}

// record is an Observer and a clock that records every wait instead of sleeping.
type record struct {
	mu       sync.Mutex
	outcomes []Outcome
	codes    map[string]int
	waits    []time.Duration
	now      time.Time
}

func newRecord() *record { return &record{codes: map[string]int{}, now: time.Unix(1_765_000_000, 0)} }

func (r *record) Notification(o Outcome) {
	r.mu.Lock()
	r.outcomes = append(r.outcomes, o)
	r.mu.Unlock()
}
func (r *record) Device(code string) { r.mu.Lock(); r.codes[code]++; r.mu.Unlock() }
func (r *record) Now() time.Time     { return r.now }

func (r *record) After(d time.Duration) <-chan time.Time {
	r.mu.Lock()
	r.waits = append(r.waits, d)
	r.mu.Unlock()
	ch := make(chan time.Time, 1)
	ch <- r.now
	return ch
}

// fcm replays golden scripts by the token's prefix and records every request.
type fcm struct {
	mu        sync.Mutex
	scripts   map[string][]goldenReply
	attempts  map[string]int
	requests  []goldenRequest
	writeErrs atomic.Int32
}

func (f *fcm) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	var env struct {
		Message struct {
			Token string `json:"token"`
		} `json:"message"`
	}
	if err == nil {
		err = json.Unmarshal(body, &env)
	}
	if err != nil {
		http.Error(w, err.Error(), http.StatusTeapot)
		return
	}
	f.mu.Lock()
	n := f.attempts[env.Message.Token]
	f.attempts[env.Message.Token] = n + 1
	f.requests = append(f.requests, goldenRequest{Path: r.URL.Path, Format: r.Header.Get("X-GOOG-API-FORMAT-VERSION"),
		ContentType: r.Header.Get("Content-Type"), Client: r.Header.Get("X-FIREBASE-CLIENT"), Body: body})
	f.mu.Unlock()
	script := f.scripts[strings.SplitN(env.Message.Token, "#", 2)[0]]
	reply := script[min(n, len(script)-1)]
	if reply.Status == 0 {
		panic(http.ErrAbortHandler)
	}
	for k, v := range reply.Headers {
		w.Header().Set(k, v)
	}
	w.WriteHeader(reply.Status)
	if _, err := io.WriteString(w, reply.Body); err != nil {
		f.writeErrs.Add(1)
	}
}

func newSender(t *testing.T, h http.Handler, tokens Tokens, r *record) *Sender {
	t.Helper()
	server := httptest.NewServer(h)
	t.Cleanup(server.Close)
	s, err := New(server.Client(), tokens, r, r, Config{Project: "demo-proj", Endpoint: server.URL})
	if err != nil {
		t.Fatal(err)
	}
	return s
}

// sameJSON compares two JSON documents by their canonical encoding (sorted keys).
func sameJSON(t *testing.T, a, b []byte) bool {
	t.Helper()
	canonical := func(raw []byte) string {
		var v any
		if err := json.Unmarshal(raw, &v); err != nil {
			t.Fatal(err)
		}
		out, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		return string(out)
	}
	return canonical(a) == canonical(b)
}

// Each batch Python sent through firebase_admin is replayed against the same scripted FCM:
// the same requests, the same attempts per token, the same final code per token, the same
// success count and the same removed tokens.
func TestNotifyMatchesPythonSendNotification(t *testing.T) {
	t.Parallel()
	g := loadGolden(t)
	for _, b := range g.Batches {
		t.Run(b.UID, func(t *testing.T) {
			t.Parallel()
			server := &fcm{scripts: g.Scripts, attempts: map[string]int{}}
			r := newRecord()
			fs := seedDevices(t, b, r.now)
			tokens := FirestoreTokens{Docs: fs.Store}
			sender := newSender(t, server, tokens, r)
			var refused atomic.Int32
			if b.FailDials > 0 {
				transport, ok := sender.client.Transport.(*http.Transport)
				if !ok {
					t.Fatalf("transport %T", sender.client.Transport)
				}
				transport.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
					if refused.Load() < b.FailDials {
						refused.Add(1)
						return nil, &net.OpError{Op: "dial", Net: network, Err: errors.New("connection refused")}
					}
					return new(net.Dialer).DialContext(ctx, network, address)
				}
			}
			if err := sender.Notify(t.Context(), b.UID, b.Title, b.Body); err != nil {
				t.Fatal(err)
			}
			if refused.Load() != b.Refused {
				t.Errorf("refused %d dials, Python %d", refused.Load(), b.Refused)
			}
			server.mu.Lock()
			defer server.mu.Unlock()
			if !maps.Equal(server.attempts, b.Attempts) {
				t.Errorf("attempts = %v, Python %v", server.attempts, b.Attempts)
			}
			codes := map[string]int{}
			for _, code := range b.Codes {
				codes[code]++
			}
			if len(b.Codes) == 0 && len(b.Requests) > 0 {
				// Python raised out of send_each and reported no codes; every device was still
				// sent to and is counted, with ABORTED_PARSE for the response that aborted.
				codes = maps.Clone(r.codes)
				if r.codes[codeAbortedParse] == 0 {
					t.Errorf("aborted batch counted no %s device: %v", codeAbortedParse, r.codes)
				}
			}
			if !maps.Equal(r.codes, codes) {
				t.Errorf("device codes = %v, Python %v", r.codes, codes)
			}
			checkDevices(t, fs, b)
			want := Undelivered
			switch {
			case b.Marker == "pending":
				want = Suppressed
			case len(b.Tokens) == 0 && b.Legacy == "":
				want = NoTokens
			case b.Success > 0:
				want = Sent
			case len(b.Codes) == 0:
				want = Aborted
			}
			if len(r.outcomes) != 1 || r.outcomes[0] != want || r.codes[codeOK] != b.Success && want != Aborted {
				t.Errorf("outcome = %v with %d OK, Python success %d", r.outcomes, r.codes[codeOK], b.Success)
			}
			compareRequests(t, server.requests, b.Requests)
		})
	}
}

func compareRequests(t *testing.T, got, want []goldenRequest) {
	t.Helper()
	key := func(r goldenRequest) string { return string(r.Body) }
	slices.SortFunc(got, func(a, b goldenRequest) int { return strings.Compare(key(a), key(b)) })
	if len(got) != len(want) {
		t.Fatalf("%d requests, Python sent %d", len(got), len(want))
	}
	for _, w := range want {
		i := slices.IndexFunc(got, func(g goldenRequest) bool { return sameJSON(t, g.Body, w.Body) })
		if i < 0 {
			t.Fatalf("no request matches Python's %s", w.Body)
		}
		g := got[i]
		if g.Client != w.Client {
			t.Errorf("client %q, Python %q", g.Client, w.Client)
		}
		if g.Path != w.Path || g.Format != w.Format || g.ContentType != w.ContentType {
			t.Errorf("request %s %s %s, Python %s %s %s", g.Path, g.Format, g.ContentType, w.Path, w.Format, w.ContentType)
		}
		got = slices.Delete(got, i, i+1)
	}
}

func TestNotifySuppressesADeletingOwnerAndReportsOnlyTokenReadFailures(t *testing.T) {
	t.Parallel()
	var called atomic.Bool
	h := http.HandlerFunc(func(http.ResponseWriter, *http.Request) { called.Store(true) })
	for _, c := range []struct {
		tokens  *memTokens
		outcome Outcome
		fails   bool
	}{
		{&memTokens{err: docstore.ErrOwnerDeleting}, Suppressed, false},
		{&memTokens{err: errors.New("firestore down")}, TokenReadError, true},
		{&memTokens{}, NoTokens, false},
		{&memTokens{tokens: make([]string, maxTokens+1)}, Aborted, false},
	} {
		r := newRecord()
		err := newSender(t, h, c.tokens, r).Notify(t.Context(), "u", "t", "b")
		if (err != nil) != c.fails || len(r.outcomes) != 1 || r.outcomes[0] != c.outcome {
			t.Errorf("outcome %v, err %v; want %v", r.outcomes, err, c.outcome)
		}
	}
	if called.Load() {
		t.Fatal("FCM was called without a sendable token list")
	}
}

func TestNotifySwallowsAFailedCleanup(t *testing.T) {
	t.Parallel()
	h := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusNotFound) })
	tokens := &memTokens{tokens: []string{"gone"}, rmErr: errors.New("write failed")}
	r := newRecord()
	if err := newSender(t, h, tokens, r).Notify(t.Context(), "u", "t", "b"); err != nil ||
		r.outcomes[0] != CleanupError || !slices.Equal(tokens.removed, []string{"gone"}) {
		t.Fatalf("err %v, outcome %v, removed %v", err, r.outcomes, tokens.removed)
	}
}

// urllib3 waits 0, 1, 2 then 4 s between five attempts, or Retry-After when it is positive.
func TestRetriesFollowFirebaseAdminsUrllib3Policy(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		header string
		waits  []time.Duration
	}{
		"backoff":         {"", []time.Duration{time.Second, 2 * time.Second, 4 * time.Second}},
		"zero falls back": {"0", []time.Duration{time.Second, 2 * time.Second, 4 * time.Second}},
		"seconds":         {"7", []time.Duration{7 * time.Second, 7 * time.Second, 7 * time.Second, 7 * time.Second}},
		"http date": {time.Unix(1_765_000_003, 0).UTC().Format(http.TimeFormat),
			[]time.Duration{3 * time.Second, 3 * time.Second, 3 * time.Second, 3 * time.Second}},
	} {
		var attempts atomic.Int32
		h := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			attempts.Add(1)
			if c.header != "" {
				w.Header().Set("Retry-After", c.header)
			}
			w.WriteHeader(http.StatusServiceUnavailable)
		})
		r := newRecord()
		if err := newSender(t, h, &memTokens{tokens: []string{"a"}}, r).Notify(t.Context(), "u", "t", "b"); err != nil {
			t.Fatal(err)
		}
		if attempts.Load() != 5 || !slices.Equal(r.waits, c.waits) || r.codes["UNAVAILABLE"] != 1 {
			t.Errorf("%s: %d attempts, waits %v, codes %v", name, attempts.Load(), r.waits, r.codes)
		}
	}
}

func TestATransportFailureIsRetriedOnceAndClassified(t *testing.T) {
	t.Parallel()
	var attempts atomic.Int32
	h := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		attempts.Add(1)
		conn, _, err := http.NewResponseController(w).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		if err := conn.Close(); err != nil {
			t.Error(err)
		}
	})
	r := newRecord()
	if err := newSender(t, h, &memTokens{tokens: []string{"a"}}, r).Notify(t.Context(), "u", "t", "b"); err != nil {
		t.Fatal(err)
	}
	if attempts.Load() != 2 || r.codes["UNAVAILABLE"] != 1 || r.outcomes[0] != Undelivered {
		t.Fatalf("%d attempts, codes %v, outcome %v", attempts.Load(), r.codes, r.outcomes)
	}
}

func TestASlowFCMIsADeadlineAndACancelledCallerStops(t *testing.T) {
	t.Parallel()
	release := make(chan struct{})
	h := http.HandlerFunc(func(http.ResponseWriter, *http.Request) { <-release })
	server := httptest.NewServer(h)
	t.Cleanup(server.Close)
	// Cleanups run last-in first-out: release the handler before the server waits for it.
	t.Cleanup(func() { close(release) })
	r := newRecord()
	s, err := New(server.Client(), &memTokens{tokens: []string{"a"}}, r, r,
		Config{Project: "p", Endpoint: server.URL, RequestTimeout: 20 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	if err := s.Notify(t.Context(), "u", "t", "b"); err != nil || r.codes["DEADLINE_EXCEEDED"] != 1 {
		t.Fatalf("err %v, codes %v", err, r.codes)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if err := s.Notify(ctx, "u", "t", "b"); !errors.Is(err, context.Canceled) || r.outcomes[1] != Cancelled {
		t.Fatalf("cancelled notify: %v %v", err, r.outcomes)
	}
}

// Shapes firebase_admin's error parser raises on abort the whole send_each; Python then
// counts no success and removes nothing.
func TestClassifyMirrorsFirebaseAdminsErrorParser(t *testing.T) {
	t.Parallel()
	for body, want := range map[string]result{
		`{"error": {"status": "NOT_FOUND"}}`: {code: "NOT_FOUND"},
		`{"error": {"status": ""}}`:          {code: "INVALID_ARGUMENT"},
		`{"error": {"status": 5}}`:           {code: "UNKNOWN"},
		`{"error": {"status": []}}`:          {code: "INVALID_ARGUMENT"},
		`{"error": {"status": ["x"]}}`:       {code: codeAbortedParse, abort: true},
		`{"error": "boom"}`:                  {code: codeAbortedParse, abort: true},
		`{"error": {}}`:                      {code: "INVALID_ARGUMENT"},
		`[1]`:                                {code: "INVALID_ARGUMENT"},
		`{"error": {"details": "x"}}`:        {code: codeAbortedParse, abort: true},
		`{"error": {"details": ""}}`:         {code: "INVALID_ARGUMENT"},
		`{"error": {"details": null}}`:       {code: codeAbortedParse, abort: true},
		`{"error": {"details": [1]}}`:        {code: codeAbortedParse, abort: true},
		`{"error": {"details": [{"@type": "` + fcmErrorType + `", "errorCode": ["x"]}]}}`:             {code: codeAbortedParse, abort: true},
		`{"error": {"details": [{"@type": "` + fcmErrorType + `", "errorCode": "APNS_AUTH_ERROR"}]}}`: {code: "UNAUTHENTICATED"},
		"\xff": {code: codeAbortedParse, abort: true},
	} {
		if got := classify(http.StatusBadRequest, []byte(body)); got != want {
			t.Errorf("classify(400, %s) = %+v, want %+v", body, got, want)
		}
	}
	if got := classify(http.StatusOK, nil); got.code != "UNKNOWN" {
		t.Errorf("an empty 200 = %+v", got)
	}
}

func seedDevices(t *testing.T, b goldenBatch, now time.Time) docstoretest.Bench {
	t.Helper()
	fs := docstoretest.Open(t)
	parent := fs.Raw.Doc("users/" + b.UID)
	if b.Marker != "" {
		fs.Mark(t, b.UID, map[string]any{"wipe_status": b.Marker})
	}
	if b.Legacy != "" {
		if _, err := parent.Set(t.Context(), map[string]any{"fcm_token": b.Legacy}); err != nil {
			t.Fatal(err)
		}
	}
	devices := parent.Collection("fcm_tokens")
	for i, token := range b.Tokens {
		fields := map[string]any{"token": token}
		switch {
		case strings.HasSuffix(token, "#new"):
			fields["created_at"] = now.Add(-599 * time.Second)
		case strings.HasSuffix(token, "#boundary"):
			fields["created_at"] = now.Add(-600 * time.Second)
		}
		if _, err := devices.Doc(fmt.Sprintf("%03d", i)).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	return fs
}

func checkDevices(t *testing.T, fs docstoretest.Bench, b goldenBatch) {
	t.Helper()
	parent := fs.Raw.Doc("users/" + b.UID)
	docs, err := parent.Collection("fcm_tokens").Documents(t.Context()).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	var retained []string
	for _, doc := range docs {
		token, ok := doc.Data()["token"].(string)
		if !ok {
			t.Fatal("missing token field")
		}
		retained = append(retained, token)
	}
	want := slices.DeleteFunc(slices.Clone(b.Tokens), func(token string) bool { return slices.Contains(b.Removed, token) })
	if !slices.Equal(retained, want) {
		t.Errorf("stored devices %v, Python %v", retained, want)
	}
	if b.Legacy != "" {
		profile, getErr := parent.Get(t.Context())
		if getErr != nil {
			t.Fatal(getErr)
		}
		legacy, present := profile.Data()["fcm_token"]
		if present == slices.Contains(b.Removed, b.Legacy) || (present && legacy != b.Legacy) {
			t.Errorf("legacy token = %v, Python removed %v", legacy, b.Removed)
		}
	}
}

func TestReminderHasNoVisibleNotification(t *testing.T) {
	t.Parallel()
	raw, err := json.Marshal(reminderMessage("device", "key", map[string]string{"type": "update"}))
	if err != nil {
		t.Fatal(err)
	}
	var payload struct {
		Message struct {
			Webpush struct {
				Headers webpushHeaders `json:"headers"`
			} `json:"webpush"`
		} `json:"message"`
	}
	if err := json.Unmarshal(raw, &payload); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), `"notification":`) || payload.Message.Webpush.Headers != (webpushHeaders{Topic: "key", Urgency: "high"}) {
		t.Errorf("unexpected reminder: %s", raw)
	}
}
