package main

import (
	"context"
	"errors"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type countingAppSink struct {
	transcripts, audio int
	err                error
}

func (c *countingAppSink) Transcript(context.Context, string, string, pushd.TranscriptItem) error {
	c.transcripts++
	return c.err
}

func (c *countingAppSink) Audio(context.Context, string, pushd.AudioItem) error {
	c.audio++
	return c.err
}

// PUSHD_APP_INTEGRATIONS=live binds backend-sync to both the realtime integrations transcript
// port and the audio_app port, measured under their own names; the audio webhook port is
// left to the developer webhooks.
func TestAppIntegrationsBindTheTranscriptAndAudioAppPorts(t *testing.T) {
	t.Parallel()
	s := shadowSinks(pushd.Settings{})
	webhook := s.audio[pushd.AudioWebhook]
	transcripts, audio := &countingAppSink{}, &countingAppSink{err: errors.New("refused")}
	m := newMetrics()
	bindAppIntegrations(&s, transcripts, audio, m)
	if err := s.transcripts[sinkIntegrations].Transcript(t.Context(), "uid-1", "ios", pushd.TranscriptItem{}); err != nil {
		t.Fatal(err)
	}
	if err := s.audio[pushd.AudioApp].Audio(t.Context(), "uid-1", pushd.AudioItem{Kind: pushd.AudioApp}); err == nil {
		t.Fatal("audio_app error was swallowed")
	}
	if transcripts.transcripts != 1 || audio.audio != 1 || transcripts.audio != 0 || audio.transcripts != 0 {
		t.Fatalf("transcripts=%+v audio=%+v", transcripts, audio)
	}
	if s.audio[pushd.AudioWebhook] != webhook {
		t.Fatal("app integrations must not replace the audio webhook port")
	}
	if histogramCount(m, sinkIntegrations, "ok") != 1 || histogramCount(m, sinkAudioApp, "error") != 1 {
		t.Fatal("app integration ports were not measured under their own names")
	}
}

func histogramCount(m *metrics, port, result string) uint64 {
	var out dto.Metric
	observer, err := m.portSeconds.GetMetricWithLabelValues(port, result)
	if err != nil {
		return 0
	}
	metric, ok := observer.(prometheus.Metric)
	if !ok {
		return 0
	}
	if err := metric.Write(&out); err != nil {
		return 0
	}
	return out.GetHistogram().GetSampleCount()
}
