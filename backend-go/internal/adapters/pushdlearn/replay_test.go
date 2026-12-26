package pushdlearn

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestPythonLearningTasks(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../cmd/pushd/testdata/learning.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Task    payload `json:"task"`
		Outcome string  `json:"outcome"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatal(err)
	}
	for _, tc := range cases {
		p := tc.Task
		t.Run(p.Kind+"/"+tc.Outcome, func(t *testing.T) {
			t.Parallel()
			sender, received := probe(t, clock.Fixed{T: time.Unix(10, 0)}, 0)
			var sendErr error
			if p.Kind == "learn" {
				sendErr = sender.Learn(t.Context(), p.UID, p.SampleRate, pushd.SpeakerItem{PersonID: p.Person, ConversationID: p.Conversation, SegmentIDs: p.Segments})
			} else {
				sendErr = sender.ProjectionApplied(t.Context(), p.UID, p.Conversation)
			}
			calls := received()
			if tc.Outcome == "invalid_payload" {
				if len(calls) != 0 || !errors.Is(sendErr, errPayload) {
					t.Fatal("enqueued a payload Python discards")
				}
				return
			}
			if sendErr != nil || len(calls) != 1 {
				t.Fatalf("calls=%d error=%v", len(calls), sendErr)
			}
			body, decodeErr := base64.StdEncoding.DecodeString(calls[0].HttpRequest.Body)
			want, encodeErr := json.Marshal(p)
			if decodeErr != nil || encodeErr != nil || !bytes.Equal(body, want) {
				t.Fatalf("sent %s, Python received %s", body, want)
			}
		})
	}
}
