package speech

import (
	"context"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/http/httptrace"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestReservedSonioxDoesNotResubmitAfterLostPaidReply(t *testing.T) {
	var paid atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method + " " + r.URL.Path {
		case "POST /files":
			w.Header().Set("Content-Type", "application/json")
			if _, err := w.Write([]byte(`{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`)); err != nil {
				t.Error(err)
			}
		case "POST /transcriptions":
			paid.Add(1)
			// The upstream accepted the request but did not return its ID.
			w.Header().Set("Content-Length", "1000")
			w.WriteHeader(http.StatusOK)
			if _, err := w.Write([]byte("{")); err != nil {
				t.Error(err)
			}
		case "DELETE /files/6d644ac2-4406-4c0c-9216-f42c460f3138":
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	staging := &memoryStaging{}
	transport := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}, staging: staging}
	a := queuetest.Admitting(t, "owner")
	if _, err := transport.SendReserved(t.Context(), a, Request{Audio: []byte("fixture")}); err == nil {
		t.Fatal("accepted an incomplete paid response")
	}
	if got := paid.Load(); got != 1 {
		t.Fatalf("paid submissions: %d", got)
	}
	if held := staging.held(); len(held) != 0 {
		t.Fatalf("a confirmed DELETE must forget the file: %v", held)
	}
}

// memoryStaging stands in for the Postgres ledger, which
// TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten covers.
func (m *memoryStaging) CheckSonioxPost(context.Context, queue.Admitting, string) error {
	if m.check != nil {
		return m.check()
	}
	return nil
}

type memoryStaging struct {
	check     func() error
	mu        sync.Mutex
	paths     map[string]bool
	recordErr func(path string) error
	job       string
	savedJob  func()
}

func (m *memoryStaging) RecordVendorJob(_ context.Context, _ queue.Admitting, _, _, job string) error {
	m.job = job
	if m.savedJob != nil {
		m.savedJob()
	}
	return nil
}

func (m *memoryStaging) RecordSonioxStaging(_ context.Context, path string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.recordErr != nil {
		if err := m.recordErr(path); err != nil {
			return err
		}
	}
	if m.paths == nil {
		m.paths = map[string]bool{}
	}
	m.paths[path] = true
	return nil
}

func (m *memoryStaging) ForgetSonioxStaging(_ context.Context, path string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	delete(m.paths, path)
	return nil
}

func (m *memoryStaging) DueSonioxStaging(context.Context, int) ([]string, error) {
	return m.held(), nil
}

func (m *memoryStaging) held() []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	return slices.Sorted(maps.Keys(m.paths))
}

const (
	stagedFile          = "/files/6d644ac2-4406-4c0c-9216-f42c460f3138"
	stagedTranscription = "/transcriptions/0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11"
)

func stagingVendor(t *testing.T, deletes *atomic.Int32, failDeletes *atomic.Bool) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		var body string
		switch r.Method + " " + r.URL.Path {
		case "POST /files":
			body = `{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`
		case "POST /transcriptions":
			body = `{"id":"0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11","status":"completed"}`
		case "GET " + stagedTranscription + "/transcript":
			body = `{"text":"hi","tokens":[{"text":"hi","start_ms":0,"end_ms":500,"speaker":"1","is_final":true}]}`
		case "DELETE " + stagedFile, "DELETE " + stagedTranscription:
			deletes.Add(1)
			if failDeletes != nil && failDeletes.Load() {
				w.WriteHeader(http.StatusServiceUnavailable)
				return
			}
			w.WriteHeader(http.StatusNoContent)
			return
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if _, err := w.Write([]byte(body)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	return server
}

// TestSonioxStagingIsDurableBeforeCleanup refuses to send without a durable
// record of each remote path, and removes whatever it could not record.
func TestSonioxStagingIsDurableBeforeCleanup(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	in := Request{Audio: []byte("fixture")}
	lost := errors.New("database unavailable")
	for name, tc := range map[string]struct {
		fail    string
		paid    bool
		deletes int32
	}{
		"file record lost":          {fail: stagedFile, paid: false, deletes: 1},
		"transcription record lost": {fail: stagedTranscription, paid: true, deletes: 2},
	} {
		t.Run(name, func(t *testing.T) {
			var deletes atomic.Int32
			server := stagingVendor(t, &deletes, nil)
			staging := &memoryStaging{recordErr: func(path string) error {
				if path == tc.fail {
					return lost
				}
				return nil
			}}
			soniox := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}, staging: staging}
			_, err := soniox.SendReserved(t.Context(), a, in)
			if err == nil || ReservedSendMayBePaid(err) != tc.paid {
				t.Fatalf("send = %v, paid %t", err, ReservedSendMayBePaid(err))
			}
			if deletes.Load() != tc.deletes || len(staging.held()) != 0 {
				t.Fatalf("deletes %d, still held %v", deletes.Load(), staging.held())
			}
		})
	}
	if _, err := (&ReservedSoniox{origin: "http://127.0.0.1:1", key: "synthetic", clock: clock.Fixed{}}).SendReserved(t.Context(), a, in); err == nil || ReservedSendMayBePaid(err) {
		t.Fatalf("sent without a staging ledger: %v", err)
	}
}

// TestSonioxSweepRemovesStrandedCopies covers a pass that never released:
// the sweep retries until Soniox confirms each DELETE.
func TestSonioxSweepRemovesStrandedCopies(t *testing.T) {
	var deletes atomic.Int32
	var failDeletes atomic.Bool
	server := stagingVendor(t, &deletes, &failDeletes)
	staging := &memoryStaging{}
	soniox := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}, staging: staging}
	got, err := soniox.SendReserved(t.Context(), queuetest.Admitting(t, "owner"), Request{Audio: []byte("fixture")})
	if err != nil || got.Release == nil {
		t.Fatalf("send: %v", err)
	}
	// The worker dies before Release. Soniox is briefly unavailable.
	failDeletes.Store(true)
	if err := soniox.SweepStaging(t.Context()); err == nil || len(staging.held()) != 2 {
		t.Fatalf("forgot a copy Soniox did not delete: %v %v", err, staging.held())
	}
	failDeletes.Store(false)
	if err := soniox.SweepStaging(t.Context()); err != nil || len(staging.held()) != 0 || deletes.Load() != 4 {
		t.Fatalf("sweep: %v, held %v, deletes %d", err, staging.held(), deletes.Load())
	}
}

type sonioxPollClock struct {
	clock.Fixed
	delays []time.Duration
}

func (c *sonioxPollClock) After(delay time.Duration) <-chan time.Time {
	c.delays = append(c.delays, delay)
	return c.Fixed.After(delay)
}

func TestReservedSonioxPollBackoff(t *testing.T) {
	var polls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reply := `{"status":"processing"}`
		switch r.URL.Path {
		case "/job":
			if polls.Add(1) >= 4 {
				reply = `{"status":"completed"}`
			}
		case "/job/transcript":
			reply = `{"text":"","tokens":[]}`
		default:
			t.Errorf("unexpected poll: %s", r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if _, err := w.Write([]byte(reply)); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	clk := &sonioxPollClock{}
	client := &ReservedSoniox{origin: server.URL, http: server.Client(), clock: clk}
	if _, err := client.readTranscript(t.Context(), "/job", sonioxState{Status: "queued"}, "en"); err != nil {
		t.Fatal(err)
	}
	want := []time.Duration{500 * time.Millisecond, time.Second, 2 * time.Second, 2 * time.Second}
	if !slices.Equal(clk.delays, want) {
		t.Fatalf("polls after %v, want %v", clk.delays, want)
	}
}

func TestReservedSonioxRetriesRateLimitOnCreateAndPoll(t *testing.T) {
	var creates, polls, reads, limited, uploads atomic.Int32
	writeBody := func(w http.ResponseWriter, body string) {
		if _, err := w.Write([]byte(body)); err != nil {
			t.Error(err)
		}
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method + " " + r.URL.Path {
		case "POST /files":
			writeBody(w, `{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`)
		case "POST /transcriptions":
			if creates.Add(1) == 1 {
				w.WriteHeader(http.StatusTooManyRequests)
				writeBody(w, `{"error":"rate_limited"}`)
				return
			}
			writeBody(w, `{"id":"8b0d327e-6d8d-4189-8077-156789123456","status":"queued"}`)
		case "GET /transcriptions/8b0d327e-6d8d-4189-8077-156789123456":
			if polls.Add(1) == 1 {
				w.WriteHeader(http.StatusTooManyRequests)
				writeBody(w, `{"error":"rate_limited"}`)
				return
			}
			writeBody(w, `{"status":"completed"}`)
		case "GET /transcriptions/8b0d327e-6d8d-4189-8077-156789123456/transcript":
			if reads.Add(1) == 1 {
				w.WriteHeader(http.StatusTooManyRequests)
				writeBody(w, `{"error":"rate_limited"}`)
				return
			}
			writeBody(w, `{"text":"hello","tokens":[{"text":"hello","start_ms":0,"end_ms":500,"speaker":1,"is_final":true}]}`)
		case "DELETE /transcriptions/8b0d327e-6d8d-4189-8077-156789123456", "DELETE /files/6d644ac2-4406-4c0c-9216-f42c460f3138":
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	clk := &sonioxPollClock{}
	transport := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clk, staging: &memoryStaging{}}
	transport.observe429 = func() { limited.Add(1) }
	a := queuetest.Admitting(t, "owner")
	got, err := transport.SendReserved(t.Context(), a, Request{Audio: []byte("fixture"), Language: "en",
		ObserveUpload: func() { uploads.Add(1) }})
	if uploads.Load() != 1 {
		t.Fatalf("audio writes after retries: %d", uploads.Load())
	}
	if limited.Load() != 3 {
		t.Fatalf("HTTP 429 count = %d, want 3", limited.Load())
	}
	if err != nil {
		t.Fatalf("SendReserved after 429s: %v", err)
	}
	if got.Release != nil {
		got.Release()
	}
	if len(got.Utterances) != 1 || got.Utterances[0].Text != "hello" {
		t.Fatalf("utterances: %+v", got.Utterances)
	}
	if creates.Load() != 2 || polls.Load() != 2 || reads.Load() != 2 {
		t.Fatalf("attempts create=%d poll=%d read=%d", creates.Load(), polls.Load(), reads.Load())
	}
}

func TestReservedModulateCountsOnlyHTTP429(t *testing.T) {
	var limited atomic.Int32
	a := queuetest.Admitting(t, "owner")
	for _, status := range []int{http.StatusPaymentRequired, http.StatusTooManyRequests} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			w.WriteHeader(status)
		}))
		m := NewReservedModulate("synthetic", func() { limited.Add(1) })
		m.endpoint, m.http = server.URL, server.Client()
		_, err := m.SendReserved(t.Context(), a, Request{Audio: []byte("fixture")})
		server.Close()
		if err == nil {
			t.Fatal("expected refusal")
		}
	}
	if limited.Load() != 1 {
		t.Fatalf("HTTP 429 count = %d, want 1", limited.Load())
	}
}

// A job already paid for is read again after a 5xx or a dropped connection.
func TestReservedSonioxKeepsPollingAPaidJob(t *testing.T) {
	var polls, reads atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		count, reply := &polls, `{"status":"completed"}`
		if r.URL.Path == "/job/transcript" {
			count, reply = &reads, `{"text":"","tokens":[]}`
		}
		switch count.Add(1) {
		case 1:
			w.WriteHeader(http.StatusBadGateway)
			return
		case 2:
			panic(http.ErrAbortHandler)
		}
		if _, err := w.Write([]byte(reply)); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	client := &ReservedSoniox{origin: server.URL, http: server.Client(), clock: &sonioxPollClock{}}
	if _, err := client.readTranscript(t.Context(), "/job", sonioxState{Status: "queued"}, "en"); err != nil {
		t.Fatal(err)
	}
	if polls.Load() < 3 || reads.Load() < 3 {
		t.Fatalf("polls %d, reads %d", polls.Load(), reads.Load())
	}
}

// A call cut off after its job was saved leaves the job at Soniox. The next call
// reads it without creating another.
func TestReservedSonioxResumesASavedJob(t *testing.T) {
	const id = "6d644ac2-4406-4c0c-9216-f42c460f3138"
	var paid, removed atomic.Int32
	call, cut := context.WithCancel(t.Context())
	defer cut()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reply := `{"id":"` + id + `","status":"processing"}`
		switch {
		case r.Method == http.MethodDelete:
			removed.Add(1)
			w.WriteHeader(http.StatusNoContent)
			return
		case r.Method == http.MethodPost && r.URL.Path == "/transcriptions":
			paid.Add(1)
		case r.URL.Path == "/transcriptions/"+id && call.Err() != nil:
			reply = `{"status":"completed"}`
		case r.URL.Path == "/transcriptions/"+id+"/transcript":
			reply = `{"text":"","tokens":[]}`
		}
		if _, err := w.Write([]byte(reply)); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	staging := &memoryStaging{}
	client := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: &sonioxPollClock{}, staging: staging}
	a := queuetest.Admitting(t, "owner")
	staging.savedJob = cut
	_, err := client.SendReserved(call, a, Request{Audio: []byte("fixture"), ChunkKey: "chunk", Reservation: "1"})
	job := staging.job
	if !errors.Is(err, ErrJobPending) || job != "/transcriptions/"+id || removed.Load() != 0 {
		t.Fatalf("job %q, %d removed, %v", job, removed.Load(), err)
	}
	out, err := client.SendReserved(t.Context(), a, Request{Audio: []byte("fixture"), Job: job,
		ObserveUpload: func() { t.Error("resume counted as upload") }})
	if err != nil || paid.Load() != 1 {
		t.Fatalf("%d paid jobs, %v", paid.Load(), err)
	}
	out.Release()
	if removed.Load() != 1 {
		t.Fatalf("%d removed", removed.Load())
	}
}

func TestSonioxChecksEveryPostAndStillDeletes(t *testing.T) {
	for stop := 1; stop <= 3; stop++ {
		var files, creates, deletes, uploads atomic.Int32
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			switch r.Method + " " + r.URL.Path {
			case "POST /files":
				files.Add(1)
				if _, err := w.Write([]byte(`{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`)); err != nil {
					t.Error(err)
				}
			case "POST /transcriptions":
				creates.Add(1)
				w.WriteHeader(http.StatusTooManyRequests)
				if _, err := w.Write([]byte(`{"error":"rate_limited"}`)); err != nil {
					t.Error(err)
				}
			case "DELETE /files/6d644ac2-4406-4c0c-9216-f42c460f3138":
				deletes.Add(1)
				w.WriteHeader(http.StatusNoContent)
			default:
				t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
			}
		}))
		transport := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: &sonioxPollClock{}, staging: &memoryStaging{}}
		checks := 0
		blocked := errors.New("blocked")
		transport.staging = &memoryStaging{check: func() error {
			checks++
			if checks >= stop {
				return blocked
			}
			return nil
		}}
		_, err := transport.SendReserved(t.Context(), queuetest.Admitting(t, "owner"), Request{Audio: []byte("fixture"),
			ObserveUpload: func() { uploads.Add(1) }})
		server.Close()
		if uploads.Load() != files.Load() {
			t.Fatalf("writes=%d files=%d", uploads.Load(), files.Load())
		}
		if !errors.Is(err, blocked) || ReservedSendMayBePaid(err) || checks != stop || int(files.Load()) != min(stop-1, 1) || int(creates.Load()) != max(stop-2, 0) || deletes.Load() != files.Load() {
			t.Fatalf("stop=%d checks=%d files=%d creates=%d deletes=%d err=%v", stop, checks, files.Load(), creates.Load(), deletes.Load(), err)
		}
	}
}

func TestUploadTraceCountsOnlyTheFirstCompletedWrite(t *testing.T) {
	writes := 0
	in := Request{ObserveUpload: func() { writes++ }}
	trace := httptrace.ContextClientTrace(in.traceUpload(t.Context()))
	trace.WroteRequest(httptrace.WroteRequestInfo{Err: context.Canceled})
	if writes != 0 {
		t.Fatal("counted an interrupted upload")
	}
	trace.WroteRequest(httptrace.WroteRequestInfo{})
	trace.WroteRequest(httptrace.WroteRequestInfo{})
	if writes != 1 {
		t.Fatalf("completed writes counted %d times", writes)
	}
}
