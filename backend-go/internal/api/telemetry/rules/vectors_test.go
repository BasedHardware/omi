package rules

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"testing"
	"time"
)

// sha256Hex is the Digest the family supplies in production.
func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func loadVectors(t *testing.T, name string, dst any) {
	t.Helper()
	raw, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := decoder.Decode(dst); err != nil {
		t.Fatalf("decode vectors: %v", err)
	}
}

func mustTime(t *testing.T, text string) time.Time {
	t.Helper()
	at, aware, ok := ParseISO(text)
	if !ok || !aware {
		t.Fatalf("bad vector time %q", text)
	}
	return at
}

type vectorError struct {
	Status     int    `json:"status"`
	Code       string `json:"code"`
	Message    string `json:"message"`
	RetryAfter *int   `json:"retry_after"`
}

// pythonObservation renders a normalized observation in the shape validate_batch returns.
func pythonObservation(o Observation, owner string) map[string]any {
	attributes := map[string]any{}
	for key, value := range o.Attributes {
		attributes[key] = value
	}
	if o.ScreenCounters != nil {
		attributes["_counters"] = o.ScreenCounters
	}
	var voice any
	if o.Voice != nil {
		voice = map[string]any{
			"health_event": o.Voice.HealthEvent, "outcome": o.Voice.Outcome, "reason": o.Voice.Reason,
			"route": o.Voice.Route, "intent": o.Voice.Intent, "population": o.Voice.Population,
			"duration_ms": o.Voice.DurationMs, "latency_present": o.Voice.LatencyPresent,
		}
	}
	return map[string]any{
		"event_id": o.EventID, "occurred_at": o.OccurredAt, "day": o.Day, "platform": o.Platform,
		"channel": o.Channel, "family": o.Family, "attributes": attributes, "dimensions": o.Dimensions,
		"durations": o.Durations, "voice": voice, "content_hash": o.ContentHash, "series_key": o.SeriesKey,
		"shard_id": ObservationShardID(owner, o, sha256Hex),
	}
}

// TestValidateBatchMatchesThePythonContract replays every case of testdata/batch_validation.json,
// which gen/gen_vectors.py produced by calling validate_batch itself: each accepted batch must
// normalize to the same observations, hashes, series keys and shard ids, and each refused batch
// must fail with the same status, code and message.
func TestValidateBatchMatchesThePythonContract(t *testing.T) {
	t.Parallel()
	var vectors struct {
		Now   string `json:"now"`
		Owner string `json:"owner"`
		Cases []struct {
			Name    string `json:"name"`
			Payload any    `json:"payload"`
			Expect  struct {
				Error        *vectorError `json:"error"`
				BatchID      string       `json:"batch_id"`
				Observations []any        `json:"observations"`
			} `json:"expect"`
		} `json:"cases"`
	}
	loadVectors(t, "batch_validation.json", &vectors)
	now := mustTime(t, vectors.Now)
	if len(vectors.Cases) < 70 {
		t.Fatalf("only %d vector cases: the corpus was truncated", len(vectors.Cases))
	}
	for _, tc := range vectors.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			batch, fail := ValidateBatch(tc.Payload, now, sha256Hex)
			if tc.Expect.Error != nil {
				if fail == nil {
					t.Fatalf("accepted; Python refuses with %q", tc.Expect.Error.Message)
				}
				if fail.Status != tc.Expect.Error.Status || fail.Code != tc.Expect.Error.Code || fail.Message != tc.Expect.Error.Message {
					t.Fatalf("got %d %s %q, Python gives %d %s %q", fail.Status, fail.Code, fail.Message,
						tc.Expect.Error.Status, tc.Expect.Error.Code, tc.Expect.Error.Message)
				}
				return
			}
			if fail != nil {
				t.Fatalf("refused with %q; Python accepts", fail.Message)
			}
			if batch.ID != tc.Expect.BatchID {
				t.Fatalf("batch id %q, want %q", batch.ID, tc.Expect.BatchID)
			}
			if len(batch.Observations) != len(tc.Expect.Observations) {
				t.Fatalf("%d observations, want %d", len(batch.Observations), len(tc.Expect.Observations))
			}
			for index, observation := range batch.Observations {
				got := CanonicalJSON(pythonObservation(observation, vectors.Owner))
				want := CanonicalJSON(tc.Expect.Observations[index])
				if got != want {
					t.Fatalf("observation %d differs\n got %s\nwant %s", index, got, want)
				}
			}
		})
	}
}
