package speech

import (
	"io"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestSonioxResumedWordTokens(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy())
	for _, tc := range []struct {
		name, fields string
		fallback     bool
	}{
		{"labelled", `,"text":"lo","speaker":1`, false},
		{"missing speaker", `,"text":"lo"`, true},
		{"zero speaker", `,"text":"lo","speaker":0`, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var body string
				switch r.Method + " " + r.URL.Path {
				case "GET " + stagedTranscription:
					body = `{"status":"completed"}`
				case "GET " + stagedTranscription + "/transcript":
					body = `{"text":"hello","tokens":[
						{"text":"hel","start_ms":0,"end_ms":200,"speaker":1},
						{"start_ms":200,"end_ms":500` + tc.fields + `}]}`
				case "DELETE " + stagedTranscription:
					w.WriteHeader(http.StatusNoContent)
					return
				default:
					t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
					w.WriteHeader(http.StatusBadRequest)
					return
				}
				if _, err := io.WriteString(w, body); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			client := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: &sonioxPollClock{}, staging: &memoryStaging{}}
			err := h.Store.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				out, err := client.SendReserved(t.Context(), sc.Admitting(), Request{Audio: []byte("fixture"), Job: stagedTranscription})
				if err != nil {
					return err
				}
				out.Release()
				if len(out.Utterances) != 1 || out.Utterances[0].Text != "hello" || out.Utterances[0].SpeakerFallback != tc.fallback {
					t.Errorf("joined word: %+v", out.Utterances)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}
