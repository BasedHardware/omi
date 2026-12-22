package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"os"
	"runtime"
	"runtime/debug"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestUploadAuthBeforeRead(t *testing.T) {
	u := synchttp.UploadDeclaration(userstail.BYOKHeaders())
	for i := range u.Routes {
		u.Routes[i].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil }, echoUpload, func(out apix.Output) apix.Output { return out })
	}
	handler := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity}).Handler()
	body := bytes.NewBufferString("must remain unread")
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", body)
	out := httptest.NewRecorder()
	handler.ServeHTTP(out, req)
	if body.Len() == 0 || out.Code < 400 {
		t.Fatalf("unauthenticated upload: status %d, unread bytes %d", out.Code, body.Len())
	}
}

func echoUpload(_ context.Context, _ apix.Call, _ apix.Input) (apix.Output, error) {
	return apix.Output{}, nil
}

type zeroAudio struct{}

func (zeroAudio) Read(b []byte) (int, error) { clear(b); return len(b), nil }

// Generate the bytes on demand: the client never contributes a payload-sized allocation.
func TestUploadPeakRSS(t *testing.T) {
	old := debug.SetMemoryLimit(640 << 20)
	defer debug.SetMemoryLimit(old)
	f := openUpload(t)
	const prefix = "--wal\r\nContent-Disposition: form-data; name=\"files\"; filename=\"audio_pcm16_16000_1800000000.bin\"\r\n\r\n"
	const suffix = "\r\n--wal--\r\n"
	const size = 200 << 20
	var sent atomic.Int32
	f.wave(t, func(req *http.Request) (*http.Response, error) {
		n, err := io.Copy(io.Discard, req.Body)
		if n != req.ContentLength || err != nil {
			t.Error("truncated forwarding")
		}
		sent.Add(1)
		return incumbentReply(413, "Historical sync"), nil
	})
	start := make(chan struct{})
	var group sync.WaitGroup
	for range 3 {
		group.Go(func() {
			body := io.MultiReader(strings.NewReader(prefix), io.LimitReader(zeroAudio{}, size), strings.NewReader(suffix))
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", body)
			req.ContentLength = int64(len(prefix) + size + len(suffix))
			req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
			req.Header.Set("Content-Type", "multipart/form-data; boundary=wal")
			out := httptest.NewRecorder()
			<-start
			f.handler.ServeHTTP(out, req)
			if out.Code != 413 || !strings.Contains(out.Body.String(), "Historical sync") {
				t.Errorf("large backfill status %d", out.Code)
			}
		})
	}
	close(start)
	group.Wait()
	if sent.Load() != 3 {
		t.Fatal("expected three complete requests to incumbent")
	}
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		t.Fatal(err)
	}
	peak := usage.Maxrss
	if runtime.GOOS == "linux" {
		peak *= 1024
	}
	t.Logf("peak RSS for 3 concurrent 200 MiB uploads: %d MiB", peak>>20)
	if peak >= 1<<30 {
		t.Fatal("upload RSS exceeds pod limit")
	}
}

type uploadTransport func(*http.Request) (*http.Response, error)

func (fn uploadTransport) RoundTrip(r *http.Request) (*http.Response, error) { return fn(r) }

func incumbentReply(code int, body string) *http.Response {
	return &http.Response{StatusCode: code, Body: io.NopCloser(strings.NewReader(body)), Header: http.Header{"X-Omi-Wal-Coverage": {"pass-through"}}}
}

func (f *uploads) wave(t *testing.T, send uploadTransport) {
	t.Helper()
	f.b.mode = ModeRoutes
	u, err := f.b.uploadUnit(clock.Fixed{T: time.Unix(1800000100, 0)})
	if err != nil {
		t.Fatal(err)
	}
	proxy := syncProxy(ModeRoutes)
	handler, ok := proxy.Handler.(*httputil.ReverseProxy)
	if !ok {
		t.Fatal("missing upload proxy")
	}
	handler.Transport = send
	f.b.markers, err = deletionmarkercache.New(f.db.Store, nil, "demo-upload", "", time.Second, clock.System{}, prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	f.handler = apitest.Open(t, u, apitest.Deps{Gate: f.b, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity, UploadProxy: proxy}).Handler()
}

func TestUploadWaveRoutesBeforeMutation(t *testing.T) {
	item := recordedUploads(t)[0]
	f := openUpload(t)
	var body bytes.Buffer
	writer := multipart.NewWriter(&body)
	for name, raw := range item.Files {
		file, err := writer.CreateFormFile("files", name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = file.Write(raw); err != nil {
			t.Fatal(err)
		}
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		key, query string
		code       int
		response   string
	}{
		{"X-BYOK-OpenAI", "", 403, "byok"},
		{"X-Omi-Phone-First", "", 202, "kept_on_device"},
		{"X-Omi-Phone-First", "", 429, "cloud_admission_refused"},
		{"X-Omi-Sync-Capture-Manifest", "", 202, "manifest"},
		{"X-Omi-Capture-Evidence", "", 202, "evidence"},
		{"X-Omi-Upload-Journal-Recovery", "", 202, "journal"},
		{"X-Omi-Wal-Coverage-Recovery", "", 202, "recovery"},
		{"", "recording_session_id=abc", 503, "record_capture_pending"},
		{"", "conversation_id=a%2Fb&conversation_id=", 202, "target"},
		{"", "repair_job_id=", 202, "repair"},
		{"", "", 202, "prior"},
	} {
		if tc.response == "prior" {
			f.put(t, "users/"+uploadOwner+"/sync_content_ledger/"+item.Content, map[string]any{"status": "completed"})
		}
		calls := 0
		f.wave(t, func(r *http.Request) (*http.Response, error) {
			calls++
			raw, err := io.ReadAll(r.Body)
			if err != nil || !bytes.Equal(raw, body.Bytes()) || r.URL.RawQuery != tc.query ||
				r.URL.Host != "backend-sync-hhibjajaja-uc.a.run.app" || r.URL.Path != "/v2/sync-local-files" ||
				r.Header.Get("Authorization") != apitest.Bearer(uploadOwner) || tc.key != "" && r.Header.Get(tc.key) != "test" {
				t.Error("incumbent request changed")
			}
			return incumbentReply(tc.code, tc.response), nil
		})
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", bytes.NewReader(body.Bytes()))
		req.URL.RawQuery = tc.query
		req.Header.Set("Content-Type", writer.FormDataContentType())
		req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
		if tc.key != "" {
			req.Header.Set(tc.key, "test")
		}
		out := httptest.NewRecorder()
		f.handler.ServeHTTP(out, req)
		if calls != 1 || out.Code != tc.code || out.Body.String() != tc.response || out.Header().Get("X-Omi-Wal-Coverage") != "pass-through" || f.objects.attempts != 0 {
			t.Errorf("%s: status %d, forwarded %d, staged %d", tc.response, out.Code, calls, f.objects.attempts)
		}
	}
	f.counts(t, 0, 0)
}

func TestUploadWaveClosedOwnerNeverForwards(t *testing.T) {
	item := recordedUploads(t)[0]
	for _, engine := range []string{"go", "to_go", "to_python"} {
		t.Run(engine, func(t *testing.T) {
			f := openUpload(t)
			key := fmt.Sprintf("batch_pipeline_prod_owners/%x", sha256.Sum256([]byte(uploadOwner)))
			f.put(t, key, map[string]any{"batch_engine": engine, "go_batch_external": true, "batch_engine_epoch": 2})
			if engine != "to_python" {
				f.ramp(t, 0)
			}
			f.wave(t, func(_ *http.Request) (*http.Response, error) {
				t.Error("closed owner forwarded to Python")
				return incumbentReply(202, "incumbent"), nil
			})
			out := f.post(t, item, "")
			p := f.owner(t)
			if out.Code != 503 || f.objects.attempts != 0 || p["batch_engine"] != engine || p["batch_engine_epoch"] != int64(2) || p["go_batch_handback_cursor"] != nil || f.db.Exists(t, "users/"+uploadOwner+"/sync_content_ledger/"+item.Content) {
				t.Fatalf("status %d, staged %d, owner %v", out.Code, f.objects.attempts, p)
			}
			f.counts(t, 0, 0)
		})
	}
}

func TestUploadWaveOwnerAndDecode(t *testing.T) {
	item := recordedUploads(t)[0]
	for _, name := range []string{"established", "python", "to_go", "byok", "staging-error", "terminal", "retry"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			input := item
			want, forward := 202, false
			switch name {
			case "python", "to_go":
				f.put(t, fmt.Sprintf("batch_pipeline_prod_owners/%x", sha256.Sum256([]byte(uploadOwner))), map[string]any{"batch_engine": name, "go_batch_external": name != "python", "batch_engine_epoch": 2})
				forward = true
			case "byok":
				f.put(t, "users/"+uploadOwner, map[string]any{"byok": map[string]any{"active": true}})
				forward = true
			case "staging-error":
				f.objects.fail = 1
				want = 503
			case "terminal", "retry":
				input = fixture(t, "torn")
				want = 400
				if name == "retry" {
					t.Setenv("SYNC_DECODE_FAILURE_TERMINAL_REFUSAL", " OFF ")
					want = 503
				}
			}
			n := 0
			f.wave(t, func(_ *http.Request) (*http.Response, error) { n++; return incumbentReply(202, "incumbent"), nil })
			out := f.post(t, input, "")
			if out.Code != want || (n == 1) != forward || n > 1 || forward && f.objects.attempts != 0 ||
				strings.Contains(out.Body.String(), "audio_decode_failed") != (want == 400) {
				t.Fatalf("status %d, forwarded %d, staged %d", out.Code, n, f.objects.attempts)
			}
			if name == "established" {
				f.counts(t, 1, 1)
			} else {
				f.counts(t, 0, 0)
			}
		})
	}
}

func TestUploadWaveColdGateBudget(t *testing.T) {
	var bill firestoreBill
	f := openUploadOn(t, docstoretest.OpenAccounted(t, bill.accounting()))
	f.b.redis = redistest.Open(t, os.Getenv)
	t.Setenv("FAIR_USE_ENABLED", "true")
	t.Setenv("UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED", "true")
	t.Setenv("SYNC_LEDGER_FENCE_MODE", "legacy")
	f.wave(t, func(_ *http.Request) (*http.Response, error) {
		t.Error("ordinary upload forwarded")
		return incumbentReply(500, ""), nil
	})
	item := recordedUploads(t)[0]
	for _, want := range []int{12, 7} {
		var code int
		reads, _, writes := bill.measure(func() { code = f.post(t, item, "").Code })
		t.Logf("cold gate HTTP %d: %d reads, %d writes", code, reads, writes)
		if code != 202 || reads != want || writes != 0 {
			t.Fatalf("wanted 202, %d reads, no writes", want)
		}
	}
}

func TestUploadWaveRampPerRequest(t *testing.T) {
	f := openUpload(t)
	f.wave(t, func(_ *http.Request) (*http.Response, error) { return incumbentReply(202, "incumbent"), nil })
	item := recordedUploads(t)[0]
	// Closing the ramp refuses the next request without forwarding the same bytes.
	f.objects.afterOriginal = func() { f.ramp(t, 0) }
	if out := f.post(t, item, ""); out.Code != 202 || out.Body.String() == "incumbent" {
		t.Fatalf("in flight: %d %s", out.Code, out.Body)
	}
	if out := f.post(t, item, ""); out.Code != 503 || !strings.Contains(out.Body.String(), "sync_batch_unavailable") {
		t.Fatalf("after rollback: %d %s", out.Code, out.Body)
	}
	f.counts(t, 1, 1)
}

// uploadDeadlineWriter maps the real handler's deadlines onto a pipe so
// a stalled read exercises the socket timeout without waiting 28 seconds.
type uploadDeadlineWriter struct {
	*httptest.ResponseRecorder
	conn net.Conn
	read time.Time
}

func (w *uploadDeadlineWriter) SetReadDeadline(end time.Time) error {
	w.read = end
	if w.conn == nil || time.Until(end) > 28*time.Second {
		return nil
	}
	return w.conn.SetReadDeadline(time.Now().Add(10 * time.Millisecond))
}

func TestUploadStalledReadReleasesSlot(t *testing.T) {
	u := synchttp.UploadDeclaration(userstail.BYOKHeaders())
	var timedOut int
	for i := range u.Routes {
		u.Routes[i].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
			func(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
				_, err := io.Copy(io.Discard, in.Upload)
				if errors.Is(err, os.ErrDeadlineExceeded) {
					timedOut++
				}
				return apix.Output{Status: 202}, err
			}, func(out apix.Output) apix.Output { return out })
	}
	handler := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
		ActivityHook: apitest.IgnoreActivity, UploadProxy: syncProxy(ModeRoutes)}).Handler()
	// Three leaked slots would reject the next complete upload.
	for i := range 4 {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", strings.NewReader("body"))
		req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
		req.Header.Set("Content-Type", "multipart/form-data; boundary=wal")
		out := &uploadDeadlineWriter{ResponseRecorder: httptest.NewRecorder()}
		if i < 3 {
			reader, writer := net.Pipe()
			// Bound a regression where only the hour-long parent deadline is armed.
			stop := time.AfterFunc(2*time.Second, func() {
				if err := writer.Close(); err != nil {
					t.Error(err)
				}
			})
			req.Body, out.conn = reader, reader
			handler.ServeHTTP(out, req)
			stop.Stop()
			if err := errors.Join(reader.Close(), writer.Close()); err != nil {
				t.Fatal(err)
			}
			if timedOut != i+1 || out.Code < 400 {
				t.Fatalf("stalled read %d: %d timeouts, HTTP %d", i, timedOut, out.Code)
			}
		} else {
			handler.ServeHTTP(out, req)
			if out.Code != 202 {
				t.Fatalf("slot unavailable: HTTP %d", out.Code)
			}
		}
	}
}

func TestUploadTransferAndAdmissionDeadlines(t *testing.T) {
	for _, parent := range []time.Duration{time.Minute, 15 * time.Second} {
		ctx, cancel := context.WithTimeout(t.Context(), parent)
		end, _ := ctx.Deadline()
		u := synchttp.UploadDeclaration(userstail.BYOKHeaders())
		var admission, transfer time.Time
		for i := range u.Routes {
			u.Routes[i].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
				func(local context.Context, _ apix.Call, _ apix.Input) (apix.Output, error) {
					admission, _ = local.Deadline()
					return apix.Output{ForwardUpload: true}, nil
				}, func(out apix.Output) apix.Output { return out })
		}
		proxy := syncProxy(ModeRoutes)
		proxy.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			transfer, _ = r.Context().Deadline()
			w.WriteHeader(http.StatusAccepted)
		})
		handler := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
			ActivityHook: apitest.IgnoreActivity, UploadProxy: proxy}).Handler()
		req := httptest.NewRequestWithContext(ctx, http.MethodPost, "/v2/sync-local-files", strings.NewReader("body"))
		req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
		req.Header.Set("Content-Type", "multipart/form-data; boundary=wal")
		out := &uploadDeadlineWriter{ResponseRecorder: httptest.NewRecorder()}
		handler.ServeHTTP(out, req)
		cancel()
		if !out.read.Equal(end) {
			t.Fatalf("transfer socket deadline = %v, want %v", out.read, end)
		}
		if out.Code != 202 || !transfer.Equal(end) || admission.IsZero() || admission.After(end) || time.Until(admission) > 28*time.Second {
			t.Fatalf("parent %v: status %d, transfer lost %v, admission has %v left", parent, out.Code, end.Sub(transfer), time.Until(admission))
		}
	}
}
