package main

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestNoWordsLogTracksOnlyCommittedVendorAttempts(t *testing.T) {
	for _, first := range []session.Route{session.Soniox, session.Modulate} {
		t.Run(string(first), func(t *testing.T) {
			f := newHandoverFixture(t)
			var buf bytes.Buffer
			f.gpu.store.ObserveNoWords = noWordsLogger(slog.New(slog.NewJSONHandler(&buf, nil)), []byte("private-secret"))
			second := session.Modulate
			if first == session.Modulate {
				second = session.Soniox
			}
			f.admitVendor(first)
			f.fail(first, &countingVendor{})
			f.fail(second, &countingVendor{})
			f.wantExhausted(second, "no_words")
			f.wantPaidCalls(0)
			lines := strings.Split(strings.TrimSpace(buf.String()), "\n")
			if len(lines) != 2 || strings.Contains(buf.String(), string(handoverKey())) || strings.Contains(buf.String(), "owner") {
				t.Fatalf("unexpected log %q", buf.String())
			}
			var id string
			for i, line := range lines {
				var event map[string]any
				if err := json.Unmarshal([]byte(line), &event); err != nil {
					t.Fatal(err)
				}
				piece, ok := event["piece_id"].(string)
				if !ok || len(piece) != 24 || (i > 0 && id != piece) || event["source_seconds"] != 10.0 || event["heard"] != true || event["speech_seconds"] != 6.0 {
					t.Fatalf("unexpected evidence %s", line)
				}
				id = piece
				if event["outcome"] != []string{"retried", "failed"}[i] || event["vendor_order"] != []string{string(first), string(first) + "," + string(second)}[i] {
					t.Fatalf("unexpected order %s", line)
				}
			}
		})
	}
}

func TestNoWordsLogDoesNotInferSpeechFromFallback(t *testing.T) {
	var buf bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&buf, nil))
	if noWordsLogger(logger, nil) != nil {
		t.Fatal("log without secret")
	}
	observe := noWordsLogger(logger, []byte("private-secret"))
	c := session.Chunk{Key: "private-key", UID: "private-owner", SessionID: "private-session", Route: session.Soniox, CaptureStart: 500, CaptureEnd: 510}
	for meta, order := range map[string]string{
		`{"gpu_handover":[{"start":0,"end":10}],"vendor_job":"private-job"}`: "modulate,soniox",
		`{"vendor_resend":"second_error"}`:                                   "unknown",
		`{"vendor_resend":"recovered"}`:                                      "unknown",
		`{"vendor_spans":[{"start":0,"end":18}]}`:                            "soniox",
		`{"private-data":`:                                                   "unknown",
	} {
		buf.Reset()
		c.Metadata = json.RawMessage(meta)
		observe(c, false)
		line := buf.String()
		if strings.Contains(line, "private") || !strings.Contains(line, `"heard":null`) || !strings.Contains(line, `"speech_seconds":null`) || !strings.Contains(line, `"vendor_order":"`+order+`"`) {
			t.Fatalf("unexpected metadata %s", line)
		}
	}
}
