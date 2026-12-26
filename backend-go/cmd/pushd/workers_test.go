package main

import (
	"context"
	"encoding/json"
	"os"
	"slices"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type slowTranscript struct {
	start time.Time
	calls []int64
}

func (s *slowTranscript) Transcript(context.Context, string, string, pushd.TranscriptItem) error {
	s.calls = append(s.calls, time.Since(s.start).Milliseconds())
	if len(s.calls) == 1 {
		time.Sleep(1250 * time.Millisecond)
	}
	return nil
}

func TestPythonTranscriptCadence(t *testing.T) {
	data, err := os.ReadFile("testdata/cadence.json")
	if err != nil {
		t.Fatal(err)
	}
	var expected []int64
	if err = json.Unmarshal(data, &expected); err != nil {
		t.Fatal(err)
	}
	synctest.Test(t, func(t *testing.T) {
		m := newMetrics()
		sink := &slowTranscript{start: time.Now()}
		ports := sinks{transcripts: map[string]transcriptSink{sinkIntegrations: sink}}
		c := connection{
			srv:     &server{m: m, sinks: ports},
			session: pushd.NewSession(pushd.Params{}, "s", false, pushd.Settings{}, m),
		}
		stop := make(chan struct{})
		c.session.Transcripts.Push(pushd.TranscriptItem{})
		go c.transcripts(t.Context(), stop)
		time.Sleep(1500 * time.Millisecond)
		c.session.Transcripts.Push(pushd.TranscriptItem{})
		time.Sleep(2 * time.Second)
		synctest.Wait()
		close(stop)
		synctest.Wait()
		if !slices.Equal(sink.calls, expected) {
			t.Fatalf("dispatch at %v ms, Python %v", sink.calls, expected)
		}
	})
}
