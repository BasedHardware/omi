package devwebhook

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"regexp"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func segments(raw ...string) pushd.TranscriptItem {
	item := pushd.TranscriptItem{}
	for _, s := range raw {
		item.Segments = append(item.Segments, json.RawMessage(s))
	}
	return item
}

// Expected bytes were produced by Python: httpx 0.28's json= encoding of the projected payload.
func TestTranscriptBodyMatchesHttpx(t *testing.T) {
	t.Parallel()
	item := segments(
		`{"text": "caf\u00e9 \ud83d\ude00 \u007f", "speaker": "SPEAKER_00", "start": 1.5, "end": 2.0, "audio_source": "mic", "is_user": false, "person_id": null, "speaker_match_scores": {"a": 0.5}, "nested": {"k": [1, {"x": "\u2028"}], "k": "last"}, "text": "dup\n\u0001\"", "provider_speaker": 3}`,
		`{"text": "caf\u00e9 \ud83d\ude00 \u007f \u2028", "n": [1, -0.25, 1e-07, {"x": true}]}`,
	)
	body, err := transcriptBody(item.Segments, "uid-é")
	want := "{\"segments\":[{\"text\":\"dup\\n\\u0001\\\"\",\"speaker\":\"SPEAKER_00\",\"start\":1.5,\"end\":2.0,\"is_user\":false," +
		"\"person_id\":null,\"nested\":{\"k\":\"last\"}},{\"text\":\"café 😀 \x7f  \",\"n\":[1,-0.25,1e-07,{\"x\":true}]}]," +
		"\"session_id\":\"uid-é\"}"
	if err != nil || string(body) != want {
		t.Fatalf("httpx body:\n got %s\nwant %s (%v)", body, want, err)
	}
}

var uuidV4 = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)

func TestTranscriptPostsTheClientProjectionWithUIDAndNotifiesALongMessage(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, `{"message": "hello there"}`, http.StatusOK)
	b := open(t, e.server.Client().Transport, Config{})
	b.configure(t, RealtimeTranscript, "true", e.server.URL+"/hook?x=a%20b&uid=old#frag")
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{"text": "hi", "audio_source": "mic"}`)); err != nil {
		t.Fatal(err)
	}
	got := e.requests()
	if len(got) != 1 || got[0].path != "/hook" || got[0].query != "x=a+b&uid="+b.uid ||
		got[0].contentType != "application/json" || !uuidV4.MatchString(got[0].key) ||
		string(got[0].body) != `{"segments":[{"text":"hi"}],"session_id":"`+b.uid+`"}` {
		t.Fatalf("request: %+v", got)
	}
	notes, outcomes, _ := b.rec.snapshot()
	if !slices.Equal(notes, []note{{b.uid, "Webhook says", "hello there"}}) || !slices.Equal(outcomes, []Outcome{Delivered}) {
		t.Fatalf("notes %v outcomes %v", notes, outcomes)
	}
	h := b.health(t)
	if h["failure_count"] != "0" || h["last_status"] != "200" || h["disabled"] != "0" || h["last_success_at"] != "1796810400" {
		t.Fatalf("health: %v", h)
	}
}

func TestTranscriptCountsEverySegmentOnceAfterRetry(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusServiceUnavailable, http.StatusOK)
	b := open(t, e.server.Client().Transport, Config{})
	b.configure(t, RealtimeTranscript, "true", e.server.URL+"/hook")
	item := segments(`{"start":3,"end":4}`, `{"start":4,"end":5}`, `{"start":5,"end":6}`)
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", item); err != nil {
		t.Fatal(err)
	}
	_, outcomes, _ := b.rec.snapshot()
	if n := len(e.requests()); n != 2 || !slices.Equal(outcomes, []Outcome{Delivered}) || b.rec.fragments != 3 {
		t.Fatalf("attempts %d, outcomes %v, fragments %d", n, outcomes, b.rec.fragments)
	}
}

func TestNothingIsSentUnlessTheWebhookIsToggledOnWithAURL(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusOK)
	for _, tc := range []struct{ status, setting string }{
		{"", e.server.URL}, {"false", e.server.URL}, {"True", e.server.URL}, {"true", ""},
	} {
		b := open(t, e.server.Client().Transport, Config{})
		b.configure(t, RealtimeTranscript, tc.status, tc.setting)
		b.configure(t, AudioBytes, tc.status, tc.setting)
		if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
			t.Fatal(err)
		}
		if err := b.hooks.Audio(t.Context(), b.uid, pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: make([]byte, 10)}); err != nil {
			t.Fatal(err)
		}
		if _, outcomes, _ := b.rec.snapshot(); !slices.Equal(outcomes, []Outcome{NotConfigured, NotConfigured}) {
			t.Errorf("%+v: outcomes %v", tc, outcomes)
		}
	}
	if n := len(e.requests()); n != 0 {
		t.Fatalf("%d requests sent", n)
	}
}

// 5xx, 408, 429 and 3xx retry after 1, 5 and 30 s with one Idempotency-Key; the final
// failure is dead-lettered and counted in health. A deterministic 4xx is final at once.
func TestRetriesFollowPythonsScheduleAndADeterministic4xxIsFinal(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusInternalServerError, http.StatusTooManyRequests, http.StatusTemporaryRedirect, http.StatusBadGateway)
	b := open(t, e.server.Client().Transport, Config{})
	b.configure(t, RealtimeTranscript, "true", e.server.URL+"/hook")
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{"text": "caf\u00e9"}`)); err != nil {
		t.Fatal(err)
	}
	got := e.requests()
	if b.rec.fragments != 1 {
		t.Fatalf("expected one terminal fragment after retries, got %d", b.rec.fragments)
	}
	if len(got) != 4 || got[0].key != got[3].key ||
		!slices.Equal(b.clock.asked(), []time.Duration{time.Second, 5 * time.Second, 30 * time.Second}) {
		t.Fatalf("attempts %d, waits %v", len(got), b.clock.asked())
	}
	letters := b.deadLetters(t)
	wantPrefix := `{"webhook_name":"realtime_transcript_webhook","webhook_url":"` + e.server.URL + `/hook?uid=` + b.uid +
		`","status_code":502,"error":"HTTP 502","idempotency_key":"` + got[0].key +
		`","source_id":null,"failed_at":"2026-12-09T10:00:00.123456+00:00"}`
	if len(letters) != 1 || letters[0]["raw"] != wantPrefix {
		t.Fatalf("dead letter:\n got %v\nwant %s", letters, wantPrefix)
	}
	if h := b.health(t); h["failure_count"] != "1" || h["last_error"] != "HTTP 502" || h["last_status"] != "502" {
		t.Fatalf("health: %v", h)
	}

	rejecting := newEndpoint(t, "", http.StatusUnauthorized)
	b2 := open(t, rejecting.server.Client().Transport, Config{})
	b2.configure(t, RealtimeTranscript, "true", rejecting.server.URL)
	if err := b2.hooks.Transcript(t.Context(), b2.uid, "ios", segments(`{}`)); err != nil {
		t.Fatal(err)
	}
	if n := len(rejecting.requests()); n != 1 || len(b2.clock.asked()) != 0 || len(b2.deadLetters(t)) != 1 {
		t.Fatalf("deterministic 401: %d attempts, waits %v", n, b2.clock.asked())
	}
}

func TestAudioPostsOneSecondChunksWithSampleRateAndStopsAtTheFirstFailure(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusOK)
	b := open(t, e.server.Client().Transport, Config{})
	b.configure(t, AudioBytes, "true", " "+e.server.URL+"/audio?sample_rate=1 ,3")
	if err := b.hooks.Audio(t.Context(), b.uid, pushd.AudioItem{ConversationID: "card", SampleRate: 16000, Data: make([]byte, 80000)}); err != nil {
		t.Fatal(err)
	}
	got := e.requests()
	if len(got) != 3 || len(got[0].body) != 32000 || len(got[2].body) != 16000 || got[0].key == got[1].key ||
		got[0].query != "sample_rate=16000&uid="+b.uid || got[0].contentType != "application/octet-stream" {
		t.Fatalf("chunks: %d %+v", len(got), got[0].query)
	}
	failing := newEndpoint(t, "", http.StatusOK, http.StatusNotFound)
	b2 := open(t, failing.server.Client().Transport, Config{})
	b2.configure(t, AudioBytes, "true", failing.server.URL+",5")
	if err := b2.hooks.Audio(t.Context(), b2.uid, pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: make([]byte, 48000)}); err != nil {
		t.Fatal(err)
	}
	letters := b2.deadLetters(t)
	if n := len(failing.requests()); n != 2 || len(letters) != 1 || letters[0]["source_id"] != nil ||
		letters[0]["webhook_name"] != "send_audio_bytes_developer_webhook" {
		t.Fatalf("stop at first failure: %d requests, letters %v", n, letters)
	}
}

func TestAudioRefusesWhatPythonsFieldAndURLChecksRefuse(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusOK)
	for _, tc := range []struct {
		name, setting string
		rate          int
		uid           string
	}{
		{"uid with a dot", e.server.URL, 8000, "a.b"},
		{"rate below 1000", e.server.URL, 999, ""},
		{"rate above 192000", e.server.URL, 192001, ""},
		{"ftp url", "ftp://example.com/x", 8000, ""},
		{"space in host", "http://exa mple.com", 8000, ""},
		{"bare word", "nothing", 8000, ""},
	} {
		b := open(t, e.server.Client().Transport, Config{})
		uid := b.uid
		if tc.uid != "" {
			uid = tc.uid
		}
		b.uid = uid
		b.configure(t, AudioBytes, "true", tc.setting)
		if err := b.hooks.Audio(t.Context(), uid, pushd.AudioItem{ConversationID: "card", SampleRate: tc.rate, Data: make([]byte, 4)}); err != nil {
			t.Fatal(err)
		}
		if _, outcomes, _ := b.rec.snapshot(); !slices.Equal(outcomes, []Outcome{InvalidInput}) {
			t.Errorf("%s: %v", tc.name, outcomes)
		}
	}
	if n := len(e.requests()); n != 0 {
		t.Fatalf("%d requests sent", n)
	}
}

func TestTheHundredthFailureDisablesTheWebhookAndNotifiesOnce(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusBadRequest)
	b := open(t, e.server.Client().Transport, Config{})
	b.configure(t, RealtimeTranscript, "true", e.server.URL)
	if _, err := b.redis.Do(t.Context(), "HSET", healthKey(b.uid, RealtimeTranscript), "failure_count", "98"); err != nil {
		t.Fatal(err)
	}
	for range 3 {
		if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
			t.Fatal(err)
		}
	}
	notes, outcomes, _ := b.rec.snapshot()
	if len(notes) != 1 || notes[0].title != "Developer Webhook Auto-Disabled" ||
		!strings.HasPrefix(notes[0].body, "Your realtime_transcript webhook has been auto-disabled after 100 consecutive failures.") {
		t.Fatalf("notes: %v", notes)
	}
	if b.status(t, RealtimeTranscript) != "false" || !slices.Equal(outcomes, []Outcome{Rejected, Rejected, NotConfigured}) ||
		len(e.requests()) != 2 || b.health(t)["disabled"] != "1" {
		t.Fatalf("outcomes %v, %d requests", outcomes, len(e.requests()))
	}
}

func TestFiveFailedDeliveriesOpenTheTargetsBreaker(t *testing.T) {
	t.Parallel()
	e := newEndpoint(t, "", http.StatusServiceUnavailable)
	b := open(t, e.server.Client().Transport, Config{RetryDelays: []time.Duration{}})
	b.configure(t, RealtimeTranscript, "true", e.server.URL+"/x")
	for range 6 {
		if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
			t.Fatal(err)
		}
	}
	if _, outcomes, _ := b.rec.snapshot(); len(e.requests()) != 5 || outcomes[5] != BreakerOpen {
		t.Fatalf("%d requests, outcomes %v", len(e.requests()), outcomes)
	}
}

// The production dialer refuses a loopback target before any request: Python's synthetic
// 400, no retry, and a dead letter.
func TestALoopbackTargetIsRejectedWithoutARequest(t *testing.T) {
	t.Parallel()
	var hit atomic.Bool
	server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { hit.Store(true) }))
	defer server.Close()
	b := open(t, nil, Config{})
	b.configure(t, RealtimeTranscript, "true", server.URL)
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
		t.Fatal(err)
	}
	letters := b.deadLetters(t)
	_, outcomes, attempts := b.rec.snapshot()
	if hit.Load() || len(letters) != 1 || letters[0]["status_code"] != float64(400) ||
		!slices.Equal(attempts, []string{"unsafe"}) || !slices.Equal(outcomes, []Outcome{Rejected}) {
		t.Fatalf("hit %v letters %v attempts %v outcomes %v", hit.Load(), letters, attempts, outcomes)
	}
}

func TestAudioDeliveriesForOneUserAreSerialized(t *testing.T) {
	t.Parallel()
	var inFlight, peak atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		raise(&peak, inFlight.Add(1))
		time.Sleep(20 * time.Millisecond)
		inFlight.Add(-1)
	}))
	defer server.Close()
	b := open(t, server.Client().Transport, Config{})
	b.configure(t, AudioBytes, "true", server.URL)
	var group sync.WaitGroup
	for range 4 {
		group.Go(func() {
			if err := b.hooks.Audio(t.Context(), b.uid, pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: make([]byte, 16000)}); err != nil {
				t.Error(err)
			}
		})
	}
	group.Wait()
	if peak.Load() != 1 || len(b.hooks.locks.held) != 0 {
		t.Fatalf("peak concurrency %d, leftover locks %d", peak.Load(), len(b.hooks.locks.held))
	}
}

// raise stores n in peak if it is larger.
func raise(peak *atomic.Int32, n int32) {
	for p := peak.Load(); n > p; p = peak.Load() {
		if peak.CompareAndSwap(p, n) {
			return
		}
	}
}

func TestACancelledDeliveryRecordsNoHealthOrDeadLetter(t *testing.T) {
	t.Parallel()
	release := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	}))
	defer server.Close()
	defer close(release)
	b := open(t, server.Client().Transport, Config{})
	b.configure(t, RealtimeTranscript, "true", server.URL)
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	err := b.hooks.Transcript(ctx, b.uid, "ios", segments(`{}`))
	if !errors.Is(err, context.DeadlineExceeded) || len(b.deadLetters(t)) != 0 || len(b.health(t)) != 0 {
		t.Fatalf("cancelled: %v", err)
	}
	if _, outcomes, _ := b.rec.snapshot(); !slices.Equal(outcomes, []Outcome{Cancelled}) {
		t.Fatalf("outcomes %v", outcomes)
	}
}

// A cancelled half-open probe gives its slot back: otherwise the breaker stays half open with
// the probe spent and refuses the target until the process restarts.
func TestACancelledProbeLeavesTheNextDeliveryFreeToProbe(t *testing.T) {
	t.Parallel()
	var mu sync.Mutex
	calls := 0
	release := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		calls++
		n := calls
		mu.Unlock()
		switch {
		case n <= 5:
			w.WriteHeader(http.StatusServiceUnavailable)
		case n == 6:
			select {
			case <-release:
			case <-r.Context().Done():
			}
		default:
			w.WriteHeader(http.StatusOK)
		}
	}))
	defer server.Close()
	defer close(release)
	b := open(t, server.Client().Transport, Config{RetryDelays: []time.Duration{}})
	b.configure(t, RealtimeTranscript, "true", server.URL)
	for range 5 {
		if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
			t.Fatal(err)
		}
	}
	b.clock.mu.Lock()
	b.clock.now = b.clock.now.Add(30 * time.Second)
	b.clock.mu.Unlock()
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	if err := b.hooks.Transcript(ctx, b.uid, "ios", segments(`{}`)); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("probe: %v", err)
	}
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
		t.Fatal(err)
	}
	if _, outcomes, _ := b.rec.snapshot(); len(outcomes) != 7 || outcomes[5] != Cancelled || outcomes[6] != Delivered {
		t.Fatalf("outcomes %v", outcomes)
	}
}

// A 200 whose body is cut off is a transport failure, as when httpx's read raises: it is
// retried, and the last failure is recorded instead of a delivery.
func TestATruncatedResponseBodyIsRetriedAsAFailure(t *testing.T) {
	t.Parallel()
	var mu sync.Mutex
	calls := 0
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		mu.Lock()
		calls++
		mu.Unlock()
		w.Header().Set("Content-Length", "100")
		w.WriteHeader(http.StatusOK)
		if _, err := w.Write([]byte(`{"message":`)); err != nil {
			t.Error(err)
			return
		}
		conn, _, err := http.NewResponseController(w).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		if err := conn.Close(); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	b := open(t, server.Client().Transport, Config{})
	b.configure(t, RealtimeTranscript, "true", server.URL)
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	n := calls
	mu.Unlock()
	if _, outcomes, _ := b.rec.snapshot(); n != 4 || !slices.Equal(outcomes, []Outcome{Failed}) || len(b.deadLetters(t)) != 1 {
		t.Fatalf("%d calls, outcomes %v", n, outcomes)
	}
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

// A host that does not resolve is Python's UnsafeWebhookURLError (socket.gaierror): a
// synthetic 400 with no retry, not a transport failure that waits out the retry schedule.
func TestAnUnresolvableHostIsASynthetic400WithoutRetry(t *testing.T) {
	t.Parallel()
	var calls atomic.Int32
	rt := roundTripFunc(func(*http.Request) (*http.Response, error) {
		calls.Add(1)
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: &net.DNSError{Err: "no such host", Name: "nx.invalid", IsNotFound: true}}
	})
	b := open(t, rt, Config{})
	b.configure(t, RealtimeTranscript, "true", "https://nx.invalid/hook")
	if err := b.hooks.Transcript(t.Context(), b.uid, "ios", segments(`{}`)); err != nil {
		t.Fatal(err)
	}
	letters := b.deadLetters(t)
	_, outcomes, attempts := b.rec.snapshot()
	if calls.Load() != 1 || len(b.clock.asked()) != 0 || len(letters) != 1 || letters[0]["status_code"] != float64(400) ||
		!slices.Equal(attempts, []string{"unsafe"}) || !slices.Equal(outcomes, []Outcome{Rejected}) {
		t.Fatalf("calls %d waits %v letters %v attempts %v outcomes %v", calls.Load(), b.clock.asked(), letters, attempts, outcomes)
	}
}

func TestSourceChangesDuringWebhook(t *testing.T) {
	for _, status := range []int{0, 200, 403, 503} {
		t.Run(http.StatusText(status), func(t *testing.T) {
			current := true
			posts := 0
			check := func(_ context.Context, uid string, hook Webhook, id string) bool {
				if uid == "" || hook != RealtimeTranscript || id != "card" {
					t.Fatal("missing delivery identity")
				}
				return current
			}
			e := newEndpoint(t, `{"message":"synthetic reply"}`, status)
			b := open(t, roundTripFunc(func(req *http.Request) (*http.Response, error) {
				posts++
				current = false
				if status == 0 {
					return nil, errors.New("interrupted")
				}
				return e.server.Client().Transport.RoundTrip(req)
			}), Config{Source: check})
			b.configure(t, RealtimeTranscript, "true", e.server.URL)
			item := segments(`{"text":"test"}`)
			item.MemoryID = "card"
			for range 2 {
				if err := b.hooks.Transcript(t.Context(), b.uid, "ios", item); err != nil {
					t.Fatal(err)
				}
			}
			notes, _, _ := b.rec.snapshot()
			if posts != 1 || len(notes) != 0 || len(b.health(t)) != 0 || len(b.deadLetters(t)) != 0 || len(b.clock.asked()) != 0 {
				t.Fatalf("unexpected settlement or repeat, posts=%d notes=%d", posts, len(notes))
			}
		})
	}
}

func TestAudioRechecksBeforeEachChunk(t *testing.T) {
	e := newEndpoint(t, "", 200)
	checks := 0
	b := open(t, e.server.Client().Transport, Config{Source: func(_ context.Context, _ string, hook Webhook, id string) bool {
		checks++
		return hook == AudioBytes && id == "card" && checks <= 2
	}})
	b.configure(t, AudioBytes, "true", e.server.URL+"/audio,2")
	if err := b.hooks.Audio(t.Context(), b.uid, pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: make([]byte, 32000)}); err != nil {
		t.Fatal(err)
	}
	if got := len(e.requests()); got != 1 || len(b.deadLetters(t)) > 0 {
		t.Fatalf("posts=%d", got)
	}
}
