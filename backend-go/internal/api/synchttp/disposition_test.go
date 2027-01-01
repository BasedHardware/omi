package synchttp

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestDispositionWire(t *testing.T) {
	for _, proof := range []string{"silence_proved", "unproved", "stored", "covered", ""} {
		b, err := json.Marshal(Status{State: "completed", AudioDisposition: proof, Result: &Result{AudioDisposition: proof}})
		want := 2
		if proof == "" {
			want = 0
		}
		if err != nil || strings.Count(string(b), `"audio_disposition":"`+proof+`"`) != want {
			t.Fatalf("%s %v", b, err)
		}
	}
}
