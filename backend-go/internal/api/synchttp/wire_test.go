package synchttp

import (
	"encoding/json"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestWireRanges(t *testing.T) {
	for _, tc := range []struct {
		header, expected string
		status           int
	}{
		{"", "12345", 200}, {"bytes=0-1", "12", 206}, {"bytes=-2", "45", 206}, {"bytes=3-", "45", 206},
		{"bytes=2-99", "345", 206}, {"bytes=6-", "", 416}, {"bytes=-0", "", 416}, {"bytes=0-1,3-4", "", 416}, {"bytes=2-1", "", 416},
	} {
		o := download(PlaybackRequest{Range: tc.header, Format: "wav"}, Playback{Audio: []byte("12345")})
		if o.Status != tc.status || string(o.Raw) != tc.expected {
			t.Fatalf("%s %d %q", tc.header, o.Status, o.Raw)
		}
	}
	for _, url := range []string{"https://storage.googleapis.com.example/file", "http://storage.googleapis.com/file"} {
		if got := download(PlaybackRequest{}, Playback{Location: url}); got.Status != 502 {
			t.Fatal(got)
		}
	}
}

func TestRetryProof(t *testing.T) {
	p := Ports{Clock: clock.Fixed{T: time.Unix(instant, 0)}, Secret: []byte("example")}
	q := Probe{Conversation: "conv", Device: "ios_01234567", Files: []Claim{{Name: "wal_1800000000.bin", SHA256: digest([]byte("hello"))}}}
	data, err := json.Marshal([]any{"wal-conversation-wait-v1", "owner", q.Device, q.Conversation, q.Files, instant + 60})
	if err != nil {
		t.Fatal(err)
	}
	q.Handle = fmt.Sprint(instant+60) + "." + sign(p.Secret, string(data))
	if !p.validHandle("owner", q) || p.validHandle("other", q) {
		t.Fatal("tenant scope")
	}
	p.Clock = clock.Fixed{T: time.Unix(instant+60, 0)}
	if p.validHandle("owner", q) {
		t.Fatal("expiry")
	}
}

func TestMissingRecordRetryProof(t *testing.T) {
	p := Ports{Clock: clock.Fixed{T: time.Unix(instant, 0)}, Secret: []byte("example")}
	b := Batch{Conversation: "conv", Device: "ios_01234567", Received: p.Clock.Now(), Headers: map[string][]string{"X-Omi-Wal-Retry": {"1"}}}
	file := File{Name: "wal_1800000000.bin", SHA256: digest([]byte("hello")), Timestamp: instant}
	files := []clip{{File: file, original: file.Name}}
	a := RecordAnswer{Wait: "record_jobs_missing", Path: "conversation", Memo: "off"}
	q := Probe{Conversation: b.Conversation, Device: b.Device, Files: []Claim{{Name: file.Name, SHA256: file.SHA256}}}
	q.Handle = p.recordHeaders("owner", b, a, files, true)["X-Omi-Wal-Retry"]
	if !p.validHandle("owner", q) || p.validHandle("other", q) {
		t.Fatal("missing or unbound retry proof")
	}
	if p.recordHeaders("owner", b, a, files, false)["X-Omi-Wal-Retry"] != "" {
		t.Fatal("unverified manifest issued a handle")
	}
	a.Wait = "reservation_pending"
	if p.recordHeaders("owner", b, a, files, true)["X-Omi-Wal-Retry"] != "" {
		t.Fatal("unrelated uncached wait issued a handle")
	}
}

func TestLimitsAndPolicies(t *testing.T) {
	for _, tc := range []struct {
		facts Admission
		lane  string
		code  int
		delay string
	}{
		{Admission{Standby: true}, "fresh", 503, "60"},
		{Admission{BackfillPaused: true}, "backfill", 503, "3600"},
		{Admission{Restricted: true}, "fresh", 429, "3600"},
		{Admission{Restricted: true, RetrySeconds: 42}, "fresh", 429, "42"},
		{Admission{CheckpointOwner: "other"}, "fresh", 409, ""},
	} {
		b := Batch{Lane: tc.lane, Conversation: "one"}
		o := policyResult(tc.facts, &b)
		if o.Status != tc.code || o.Header["Retry-After"] != tc.delay {
			t.Fatal(tc, o)
		}
	}
	for e, status := range map[error]int{ErrPrivacyBlocked: 409, ErrDecodeFailed: 400, ErrUnavailable: 503, ErrWrongOwner: 403, ErrLegacyDeclined: 409} {
		if workerError(e).Status != status {
			t.Fatal(e)
		}
	}
}

func TestValidation(t *testing.T) {
	for _, body := range []string{"", `{`, `{}`, `{"conversation_id":"x","files":[]}`, `{"conversation_id":"x","files":[{"name":"x","sha256":"z"}]}`} {
		if _, o := manifestFields([]byte(body)); o.Status != 422 {
			t.Fatalf("%q %v", body, o)
		}
	}
	if _, _, o := waitFields([]byte(`{"job_ids":["x/y"]}`)); o.Status != 422 {
		t.Fatal(o)
	}
	in := multipartInput(t, []string{"x_1800000000.bin"}, []byte("hello"))
	in.Body = []byte("not multipart")
	if _, o := parts(in, false); o.Status != 400 || !strings.Contains(fmt.Sprint(o.Body), "malformed_multipart") {
		t.Fatal(o)
	}
	in.Query = func(string) []string { return []string{"bad"} }
	if o := offsets(in, &Batch{}); o.Status != 422 {
		t.Fatal(o)
	}
}

func TestContentIdentity(t *testing.T) {
	p := Ports{Secret: []byte("key")}
	a, b := Claim{Name: "wal_1.bin", SHA256: "aa"}, Claim{Name: "wal_2.bin", SHA256: "bb"}
	id := p.identity("owner", []Claim{a, b})
	if id != p.identity("owner", []Claim{b, a}) || id == p.identity("other", []Claim{a, b}) {
		t.Fatal("wrong identity")
	}
	a.Name = "wal_3.bin"
	if id == p.identity("owner", []Claim{a, b}) {
		t.Fatal("timestamp collision")
	}
}

func TestResultDefaults(t *testing.T) {
	b, err := json.Marshal(Result{})
	if err != nil || string(b) != `{"new_memories":[],"updated_memories":[],"failed_segments":0,"total_segments":0,"errors":[]}` {
		t.Fatal(string(b), err)
	}
}
