package synchttp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const instant = 1800000000

func TestUploadDeclaresDeviceHeaders(t *testing.T) {
	for _, route := range UploadDeclaration(nil).Routes {
		if route.Method != http.MethodPost || route.Pattern != local {
			continue
		}
		for _, key := range []string{"X-App-Platform", "X-Device-Id-Hash"} {
			if !slices.Contains(route.Policy.Headers, key) {
				t.Errorf("upload device lookup requires %s", key)
			}
		}
		return
	}
	t.Fatal("missing sync upload route")
}

func TestBusyOrdinaryUploadForwardsBeforeDeadline(t *testing.T) {
	processing := make(chan struct{}, 1)
	processing <- struct{}{} // Another upload owns the decode slot.
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	body := strings.NewReader("untouched")
	in := apix.Input{Upload: body}
	out, err := (Ports{OrdinaryOnly: true}).processUpload(ctx, c, in, nil, processing)
	if err != nil || !out.ForwardUpload || ctx.Err() != nil || body.Len() != len("untouched") || len(processing) != 1 {
		t.Fatalf("busy upload: forward=%v err=%v context=%v remaining=%d slots=%d", out.ForwardUpload, err, ctx.Err(), body.Len(), len(processing))
	}
}

// Python's upload door decides for an owner who deleted a period or everything, before Go reads or stages.
func TestDeletedTimeForwardsTheUpload(t *testing.T) {
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	for _, ordinary := range []bool{true, false} {
		asked := 0
		p := Ports{OrdinaryOnly: ordinary, DeletedTime: func(context.Context, apix.Call) bool { asked++; return true }}
		out, err := p.processUpload(t.Context(), c, apix.Input{}, nil, make(chan struct{}, 1))
		if err != nil || !out.ForwardUpload || asked != 1 {
			t.Fatalf("ordinary=%v forward=%v asked=%d err=%v", ordinary, out.ForwardUpload, asked, err)
		}
	}
}

func TestFilename(t *testing.T) {
	for _, test := range []struct {
		name  string
		stamp float64
	}{
		{"x_1800000000123.bin", 1800000000.123}, {"a_b_1800000000.75.bin", 1800000000.75}, {"x_1.8e9.bin", instant},
		{"x_10000000000.bin", 1e10}, {"x_10000000001.bin", 10000000.001}, {"x_0.bin", 0}, {"x_+1.bin", 1},
		{"x_NaN.bin", 0}, {"x_Inf.bin", 0}, {"x_1e999.bin", 0}, {"x_-1.bin", 0}, {"x_.bin", 0}, {"x_0x10p1.bin", 0},
	} {
		t.Run(test.name, func(t *testing.T) {
			got, ok := timestamp(test.name)
			if ok != (test.stamp != 0) || ok && got != test.stamp {
				t.Fatalf("%v %v", got, ok)
			}
		})
	}
}

func TestMultipart(t *testing.T) {
	for _, tc := range []struct {
		name   string
		names  []string
		status int
		code   string
	}{
		{"missing", nil, 422, "Field required"},
		{"extension", []string{"x_1800000000.wav"}, 400, "invalid_file"},
		{"traversal", []string{"../x_1800000000.bin"}, 400, "invalid_file"},
		{"backslash", []string{`a\b_1800000000.bin`}, 400, "invalid_file"},
		{"missing timestamp", []string{"x.bin"}, 400, "invalid_file"},
		{"invalid timestamp", []string{"x_broken.bin"}, 400, "invalid_capture_time"},
		{"future", []string{"x_1800000601.bin"}, 400, "invalid_capture_time"},
		{"lookback", []string{"x_1704067200.bin"}, 422, "backfill_lookback_exceeded"},
		{"duplicate", []string{"a_1800000000.bin", "a_1800000000.bin"}, 400, "invalid_file"},
		{"unsupported opus", []string{"a_fs7_1800000000.bin"}, 413, "Historical sync"},
		{"unsupported PCM", []string{"a_pcm8_50000_1800000000.bin"}, 413, "Historical sync"},
		{"count", make([]string, 21), 413, "Historical sync"},
		{"parts", make([]string, 1001), 400, "too_many_parts"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			in := multipartInput(t, tc.names, []byte{1, 0, 0, 0, 8})
			c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
			p := Ports{Clock: clock.Fixed{T: time.Unix(instant, 0)}}
			o := p.upload(t.Context(), c, in, false)
			if o.Status != tc.status || !strings.Contains(fmt.Sprint(o.Body), tc.code) {
				t.Fatal(o)
			}
		})
	}
}

func multipartInput(t *testing.T, names []string, data []byte) apix.Input {
	t.Helper()
	var b bytes.Buffer
	w := multipart.NewWriter(&b)
	for _, name := range names {
		f, err := w.CreateFormFile("files", name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = f.Write(data); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	h := http.Header{}
	h.Set("Content-Type", w.FormDataContentType())
	return apix.Input{Body: b.Bytes(), Header: h.Get, HeaderValues: h.Values, Query: func(string) []string { return nil }}
}

func TestBoundsAndOffsets(t *testing.T) {
	data := []byte{1, 0, 0, 0, 8}
	f := func(s string) clip { return clip{Name: s, original: s, data: data} }
	files := canonical([]clip{f("phone_clkeabc_1800000123_u2.bin"), f("phone_1800000000.bin")})
	if files[0].Name != "phone_u2_clkeabc_1800000123.bin" {
		t.Fatal(files)
	}
	start, end := 1800000010.0, 1800001000.0
	b := Batch{Start: &start, End: &end}
	if o := validate(files, &b, instant, false); o.Status != 0 || start != 1799999887 || end != 1800000060 {
		t.Fatal(o, b)
	}
	if o := validate([]clip{f("a_42.bin")}, &b, instant, true); o.Status != 0 || b.Start != nil || b.End != nil || b.Lane != "backfill" {
		t.Fatal(o, b)
	}
	if withinBounds([]clip{{data: make([]byte, 64<<20+1)}}) {
		t.Fatal("encoded bound")
	}
	if withinBounds([]clip{{data: bytes.Repeat(data, 360001)}}) {
		t.Fatal("frame bound")
	}
	if withinBounds([]clip{{Name: "a_fs1920_1.bin", data: bytes.Repeat(data, 31000)}}) {
		t.Fatal("expansion bound")
	}
	if !withinBounds([]clip{{data: []byte{0xff, 0xff, 0xff, 0xff, 1}}}) {
		t.Fatal("torn tail")
	}
}

func TestEmpty(t *testing.T) {
	for n := 0; n <= 4; n++ {
		in := multipartInput(t, []string{"malformed"}, make([]byte, n))
		p := Ports{Clock: clock.Fixed{T: time.Unix(instant, 0)}}
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "user"}})
		o := p.upload(t.Context(), c, in, false)
		data, err := json.Marshal(o.Body)
		if err != nil || o.Status != 200 || string(data) != `{"new_memories":[],"updated_memories":[]}` {
			t.Fatal(o)
		}
		in.Query = func(key string) []string {
			if key == "repair_job_id" {
				return []string{"j"}
			}
			return nil
		}
		if got := p.upload(t.Context(), c, in, false); got.Status != 409 {
			t.Fatal(got)
		}
	}
}

type unused struct {
	Metadata
	Cache
	BlobStager
	SyncProcessor
	ReceiptWaiter
	Auxiliary
}

func TestRouteAuth(t *testing.T) {
	u, err := Unit(Ports{Clock: clock.System{}, Store: unused{}, Cache: unused{}, Blobs: unused{}, Processor: unused{}, Receipts: unused{}, Aux: unused{}, Secret: []byte("test")})
	if err != nil || len(u.Routes) != 16 {
		t.Fatal(err, len(u.Routes))
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, r := range u.Routes {
		path := strings.NewReplacer("{job_id}", "job", "{conversation_id}", "conv", "{audio_file_id}", "file").Replace(r.Pattern)
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), r.Method, path, nil))
		if w.Code != 401 && w.Code != 403 {
			t.Errorf("%s %d", path, w.Code)
		}
	}
	for _, tc := range []struct {
		path, body, expected string
		status               int
	}{
		{"/v1/sync-local-files", "", "sync_v1_retired", 410}, {jobs, "{}", "legacy_retired", 200},
		{jobs, `{"kind":"batch_final_pass"}`, "invalid_speaker_task", 400}, {merge, "{}", "invalid_payload", 200},
		{wait, `{"job_ids":["j"]}`, "Not Found", 404},
	} {
		w := httptest.NewRecorder()
		req := httptest.NewRequestWithContext(t.Context(), "POST", tc.path, strings.NewReader(tc.body))
		req.Header.Set("Authorization", apitest.Bearer("owner"))
		if tc.path == jobs || tc.path == merge {
			req.Header.Set("Authorization", "Bearer "+apitest.TestOIDCIdentity)
		}
		kit.Handler().ServeHTTP(w, req)
		if w.Code != tc.status || !strings.Contains(w.Body.String(), tc.expected) {
			t.Error(tc.path, w.Code, w.Body.String())
		}
	}
}

func TestLivePollAndFence(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	uid := redistest.Unique(t, "sync")
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	cache := RedisCache{Eval: func(ctx context.Context, c apix.Call, script, key string, args ...string) (int64, error) {
		if err := c.Err(); err != nil {
			return 0, err
		}
		v, err := redis.Do(ctx, append([]string{"EVAL", script, "1", key}, args...)...)
		return v.Int, err
	}}
	for i := range 41 {
		ok, err := cache.Poll(t.Context(), c)
		if err != nil || ok != (i < 40) {
			t.Fatal(i, ok, err)
		}
	}
	for _, hash := range []string{"a", "a", "b"} {
		ok, err := cache.Manifest(t.Context(), c, "conversation", hash)
		if err != nil || ok != (hash == "a") {
			t.Fatal(ok, err)
		}
	}
	if err := bench.Store.FencedRead(t.Context(), c, uid, nilCallback(bench.Store.FencedRead)); err != nil {
		t.Fatal(err)
	}
	bench.Mark(t, uid, fields{"wipe_status": "pending"})
	if err := bench.Store.Fenced(t.Context(), c, uid, nilCallback(bench.Store.Fenced)); err == nil {
		t.Fatal("deletion fence")
	}
}

func nilCallback[L, T any](_ func(context.Context, L, string, func(T) error) error) func(T) error {
	return func(T) error { return nil }
}

type waitStub struct {
	unused
	ready []string
	err   error
}

func (w waitStub) Wait(context.Context, apix.Call, []string) ([]string, error) { return w.ready, w.err }
func (waitStub) Check(context.Context, apix.Call) error                        { return nil }
func (waitStub) Lookup(_ context.Context, _ apix.Call, id string, _ bool) (Status, bool, error) {
	return Status{JobID: id, State: "completed"}, true, nil
}

func TestReceiptWaitOutcomes(t *testing.T) {
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	ids := []string{"bp_a", "bp_b"}
	for _, tc := range []struct {
		name   string
		waiter waitStub
		all    bool
		status int
		body   string
	}{
		{"ready", waitStub{ready: []string{"bp_b"}}, false, 200, `{"fallback":[],"receipts":[{"job_id":"bp_b"`},
		{"old phone gets every unresolved job", waitStub{ready: []string{"bp_b"}}, true, 200, `{"fallback":["bp_a"]`},
		{"nothing finished", waitStub{ready: []string{}}, false, 200, `{"fallback":[],"receipts":[]}`},
		{"transport down", waitStub{err: ErrTransportDown}, false, 200, `{"fallback":["bp_a","bp_b"],"receipts":[]}`},
		{"waiter unavailable", waitStub{err: errors.New("x")}, false, 503, "Receipt waiter unavailable"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := Ports{Store: tc.waiter, Processor: tc.waiter, Receipts: tc.waiter}
			o := p.collect(t.Context(), c, ids, tc.all)
			b, err := json.Marshal(o.Body)
			if err != nil || o.Status != tc.status || !strings.Contains(string(b), tc.body) {
				t.Fatal(o.Status, string(b), err)
			}
		})
	}
	if _, err := Unit(Ports{Clock: clock.System{}, Store: unused{}, Cache: unused{}, Blobs: unused{}, Processor: unused{}, Aux: unused{}, Secret: []byte("t"), ReceiptWait: true}); err == nil {
		t.Fatal("receipt wait on without a waiter")
	}
}

type parkedProcessor struct {
	unused
	state string
}

func (p parkedProcessor) Lookup(_ context.Context, _ apix.Call, id string, _ bool) (Status, bool, error) {
	s := Status{JobID: id, State: p.state, Reason: "allowance_held", Retry: new(86400), Poll: new(3000)}
	if p.state == "completed" {
		s.Result = &Result{Total: 1}
	}
	return s, true, nil
}

func TestAllowancePoll(t *testing.T) {
	c := apitest.CallForTest(t, "owner")
	for _, state := range []string{"queued", "processing"} {
		p := Ports{Processor: parkedProcessor{state: state}}
		s, found, err := p.current(t.Context(), c, "bp_a", false)
		if err != nil || !found || s.Poll == nil || *s.Poll != 300000 || s.Reason != "allowance_held" || s.Retry != nil || s.Result != nil {
			t.Errorf("%s: got %+v, %v", state, s, err)
		}
		for _, lookup := range []bool{false, true} {
			raw, err := json.Marshal(start(s, lookup).Body)
			if err != nil || !bytes.Contains(raw, []byte(`"reason_code":"allowance_held"`)) {
				t.Errorf("start (lookup=%v): %s, %v", lookup, raw, err)
			}
		}
	}
	waiter := waitStub{ready: []string{"bp_a"}}
	p := Ports{Processor: parkedProcessor{state: "completed"}, Store: waiter, Receipts: waiter}
	s, found, err := p.current(t.Context(), c, "bp_a", false)
	if err != nil || !found {
		t.Fatal("missing held receipt", err)
	}
	raw, err := json.Marshal(s)
	if err != nil || !bytes.Contains(raw, []byte(`"held_audio":true`)) {
		t.Errorf("held result: %s, %v", raw, err)
	}
	raw, err = json.Marshal(p.collect(t.Context(), c, waiter.ready, true).Body)
	if err != nil || !bytes.Contains(raw, []byte(`"fallback":["bp_a"]`)) {
		t.Errorf("parked receipt treated as terminal: %s, %v", raw, err)
	}
}

func TestLifecycleSpeechRetentionWire(t *testing.T) {
	var s Status
	if err := json.Unmarshal([]byte(`{"status":"completed","result":{"speech_detected_no_text":true}}`), &s); err != nil {
		t.Fatal(err)
	}
	wire, err := json.Marshal(s)
	if err != nil || !bytes.Contains(wire, []byte(`"speech_detected_no_text":true`)) {
		t.Fatalf("retention signal lost: %s %v", wire, err)
	}
}
