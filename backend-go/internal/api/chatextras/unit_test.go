package chatextras

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestRegistration(t *testing.T) {
	u := Unit(Ports{})
	if len(u.Routes) != 11 || u.Name != "chatextras" {
		t.Fatal(u.Name, len(u.Routes))
	}
	seen := map[string]bool{}
	for _, r := range u.Routes {
		if seen[r.Pattern] || r.Policy.Deletion != apix.GateEnforced || len(r.Policy.Auth) < 1 || r.Policy.Auth[0] != apix.AuthFirebaseUser {
			t.Fatal(r.Pattern)
		}
		seen[r.Pattern] = true
	}
}

func TestValidation(t *testing.T) {
	p := Ports{}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner", Class: apix.AuthFirebaseUser}})
	for _, tc := range []struct {
		name    string
		handler apix.HandlerFunc
		body    string
	}{
		{"session", p.session, `{"provider":4}`},
		{"usage bool", p.usage, `{"provider":"openai","input_text_tokens":true}`},
		{"usage null", p.usage, `{"provider":"gemini","turn_id":null}`},
		{"usage float", p.usage, `{"provider":"x","input_audio_tokens":2.0}`},
		{"gate extra", p.gate, `{"ocr_text":"","extra":0}`},
		{"gate tasks", p.gate, `{"ocr_text":"","related_tasks":["a","b","c","d","e"]}`},
		{"gate oversized", p.gate, `{"ocr_text":"` + strings.Repeat("a", 12001) + `"}`},
		{"deferral", p.materialize(0), `{}`},
		{"v1 extra", p.materialize(1), `{"source_surface":"main_chat","control_generation":0,"owner_fence":"owner","extra":1}`},
		{"v2 duplicate", p.materialize(2), `{"source_surface":"main_chat","control_generation":0,"owner_fence":"owner","receipts":[{"intent_id":"i","receipt_id":"r"}],"deferrals":[{"intent_id":"i","code":"streaming_tail"}]}`},
		{"invalid JSON", p.validate, "{"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			o, err := tc.handler(t.Context(), c, apix.Input{Body: []byte(tc.body)})
			if err != nil || o.Status != 422 {
				t.Fatal(o, err)
			}
		})
	}
}

// The cases of the Python test for the same rule (backend/tests/unit/test_desktop_realtime.py).
func TestOlderThanMinimum(t *testing.T) {
	for _, tc := range []struct {
		minimum, platform, version string
		want                       bool
	}{
		{"0.13.0", "macos", "0.12.598", true},
		{"0.13.0", "macOS", "0.12.598+12598", true},
		{"0.13.0", "macos", "0.13.0", false},
		{"0.13.0", "macos", "0.13.0+1", false},
		{"0.9.10", "macos", "0.10.0", false},
		{"0.13.0", "macos", "", false},
		{"0.13.0", "macos", "unknown", false},
		{"0.13.0", "", "0.12.598", false},
		{"0.13.0", "windows", "0.12.598", false},
		{"0.13.0", "ios", "0.12.598", false},
		{"", "macos", "0.12.598", false},
		{"soon", "macos", "0.12.598", false},
	} {
		p := Ports{OpenAIMinVersions: map[string]string{"macos": tc.minimum}}
		if got := p.olderThanMinimum(tc.platform, tc.version); got != tc.want {
			t.Errorf("%+v got %v", tc, got)
		}
	}
	if (Ports{}).olderThanMinimum("macos", "0.1.0") {
		t.Error("refused with no minimum set")
	}
}

func TestJournalSchemas(t *testing.T) {
	for _, raw := range []string{
		`{"type":"questionCard","question_id":"q","text":"?","subject":{"kind":"goal","id":"g"},"options":[{"label":"yes","option_id":"a","prepared_answer":"yes"}]}`,
		`{"type":"goalLink","goal_id":"a","summary":"ok"}`,
		`{"type":"taskCard","task_id":"a"}`,
		`{"type":"memoryLink","memory_id":"a","summary":"ok"}`,
		`{"type":"captureLink","conversation_id":"a","summary":"ok","moment_timestamp_ms":0}`,
		`{"type":"conversationLink","conversation_id":"a","summary":"ok"}`,
		`{"type":"memoryReviewCard","items":[{"memory_id":"a","content":""}]}`,
	} {
		if _, ok := parseBlock(json.RawMessage(raw)); !ok {
			t.Error(raw)
		}
	}
	for _, raw := range []string{
		`{"type":"taskCard","task_id":"a/b"}`,
		`{"type":"taskCard","task_id":"a","summary":"extra"}`,
		`{"type":"memoryReviewCard","items":[{"memory_id":"a"}]}`,
		`{"type":"captureLink","conversation_id":"a","summary":"x","moment_timestamp_ms":-1}`,
		`{"type":"questionCard","question_id":"q","text":"?","subject":{"kind":"goal","id":"g"},"options":[{"label":"yes","option_id":"a","prepared_answer":"yes"},{"label":"no","option_id":"a","prepared_answer":"no"}]}`,
	} {
		if _, ok := parseBlock(json.RawMessage(raw)); ok {
			t.Error(raw)
		}
	}
}

func TestBuildIdentification(t *testing.T) {
	for _, tc := range []struct {
		agent, platform, version, build string
		want                            int
	}{
		{"Omi/12434 CFNetwork/1 Darwin/2", "", "", "", 12434},
		{"", "macOS", "0.12.435", "12435", 12435},
		{"", "ios", "0.12.434", "12434", 0},
		{"Omi/12433 CFNetwork/1 Darwin/2", "macos", "0.12.434", "12434", 0},
		{"Omi/broken", "macos", "0.12.434", "12434", 0},
	} {
		m := map[string]string{"User-Agent": tc.agent, "X-App-Platform": tc.platform, "X-App-Version": tc.version, "X-App-Build": tc.build}
		if got := identified(apix.Input{Header: func(k string) string { return m[k] }}); got != tc.want {
			t.Error(tc, got)
		}
	}
}

func TestPrice(t *testing.T) {
	provider := "openai"
	r := report{Provider: &provider, Text: 2, Audio: 1, Cached: 2, OutText: -1, OutAudio: 1, Model: "untrusted"}
	if got := r.normalize(); got.Cost != 0.000097 || got.Output != 1 {
		t.Fatal(got)
	}
	provider = "unknown"
	if got := r.normalize(); got.Cost != 0.000017 {
		t.Fatal(got)
	}
}

func TestFrameBoundaries(t *testing.T) {
	for _, tc := range []struct {
		raw                 string
		count, size, status int
	}{
		{"[36000]", 1, 512 << 10, 0}, {"[true]", 1, 2, 400}, {"[36001]", 1, 2, 400}, {"[-1]", 1, 2, 400}, {"[]", 1, 2, 400}, {"[0]", 1, (512 << 10) + 1, 400}, {"bad", 1, 2, 400}, {"[" + strings.Repeat("0,", 48) + "0]", 49, 2, 400},
	} {
		f := form{frames: Frames{Images: make([][]byte, tc.count)}}
		f.frames.Images[0] = make([]byte, tc.size)
		if o := f.times(tc.raw); o.Status != tc.status {
			t.Error(tc, o)
		}
	}
}

func TestCoercions(t *testing.T) {
	_, _, ok := parsePrompt([]byte(`{"source_surface":"main_chat","control_generation":"3","owner_fence":"owner","window_foreground":"true"}`), 2)
	if !ok {
		t.Fatal("prompt coercion")
	}
	for _, raw := range []string{`{"provider":"openai","input_text_tokens":"3"}`, `{"provider":"gemini","input_audio_tokens":false}`} {
		o := realtimeInvalid([]byte(raw))
		b, err := json.Marshal(o.Body)
		if err != nil || !strings.Contains(string(b), "int_type") {
			t.Fatal(o, err)
		}
	}
}

func TestVideoHeaderChecks(t *testing.T) {
	if (Frames{Images: [][]byte{[]byte("bogus")}, Times: []float64{0}}).readable() {
		t.Fatal("non-image accepted")
	}
}
