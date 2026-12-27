package devwebhook

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type deliveryCase struct {
	Name     string         `json:"name"`
	Kind     Webhook        `json:"kind"`
	Message  string         `json:"message"`
	Setting  string         `json:"setting"`
	Statuses []int          `json:"statuses"`
	Then     map[string]any `json:"then"`
}

func TestPythonDeliveries(t *testing.T) {
	t.Parallel()
	var trace struct {
		Segments []json.RawMessage `json:"segments"`
		Cases    []deliveryCase    `json:"cases"`
	}
	data, err := os.ReadFile("../../../cmd/pushd/testdata/developer.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &trace); err != nil || len(trace.Cases) == 0 {
		t.Fatal(err)
	}
	for _, tc := range trace.Cases {
		t.Run(string(tc.Kind)+"/"+tc.Name, func(t *testing.T) {
			t.Parallel()
			replay(t, trace.Segments, tc)
		})
	}
}

func replay(t *testing.T, input []json.RawMessage, tc deliveryCase) {
	t.Helper()
	const origin = "https://delivery.invalid"
	e := newEndpoint(t, fmt.Sprintf(`{"message":%q}`, tc.Message), tc.Statuses...)
	b := open(t, e.server.Client().Transport, Config{RetryDelays: []time.Duration{0, 0}})
	b.configure(t, tc.Kind, fmt.Sprint(tc.Name != "off"), strings.Replace(tc.Setting, origin, e.server.URL, 1))
	if tc.Name == "disable" {
		if _, err := b.redis.Do(t.Context(), "HSET", healthKey(b.uid, tc.Kind), "failure_count", "99"); err != nil {
			t.Fatal(err)
		}
	}
	var err error
	switch tc.Kind {
	case AudioBytes:
		err = b.hooks.Audio(t.Context(), b.uid, pushd.AudioItem{SampleRate: 8000, Data: bytes.Repeat([]byte("xy"), 17000)})
	case RealtimeTranscript:
		err = b.hooks.Transcript(t.Context(), b.uid, "unknown", pushd.TranscriptItem{Segments: input})
	}
	if err != nil {
		t.Fatal(err)
	}
	got := deliveryTrace(t, b, tc.Kind, e.requests())
	raw, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	normalized := strings.NewReplacer(b.uid, "pushd-wire", e.server.URL, origin).Replace(string(raw))
	var actual map[string]any
	if err = json.Unmarshal([]byte(normalized), &actual); err != nil {
		t.Fatal(err)
	}
	a, err := json.Marshal(actual)
	if err != nil {
		t.Fatal(err)
	}
	bJSON, err := json.Marshal(tc.Then)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(a, bJSON) {
		t.Errorf("Go %s, Python %v", normalized, tc.Then)
	}
}

func deliveryTrace(t *testing.T, b bench, kind Webhook, requests []request) map[string]any {
	t.Helper()
	calls := [][]any{}
	keys := map[string]int{}
	for _, r := range requests {
		if !uuidV4.MatchString(r.key) {
			t.Fatal("missing idempotency key")
		}
		if _, ok := keys[r.key]; !ok {
			keys[r.key] = len(keys)
		}
		var body any = json.RawMessage(r.body)
		if kind == AudioBytes {
			body = fmt.Sprintf("%x", sha256.Sum256(r.body))
		}
		calls = append(calls, []any{r.path + "?" + r.query, r.contentType, keys[r.key], body})
	}
	notes, _, _ := b.rec.snapshot()
	notifications := [][]string{}
	for _, n := range notes {
		notifications = append(notifications, []string{n.uid, n.title, n.body})
	}
	letters := append([]map[string]any{}, b.deadLetters(t)...)
	for _, l := range letters {
		key, ok := keys[fmt.Sprint(l["idempotency_key"])]
		if !ok || l["failed_at"] == nil {
			t.Fatal("dead letter without corresponding attempt or timestamp")
		}
		l["idempotency_key"] = key
		delete(l, "raw")
		delete(l, "failed_at")
	}
	health := b.hookHealth(t, kind)
	for _, key := range []string{"last_failure_at", "last_success_at"} {
		if health[key] != "" {
			health[key] = "now"
		}
	}
	return map[string]any{"calls": calls, "notifications": notifications, "health": health, "enabled": b.status(t, kind) == "true", "letters": letters}
}
