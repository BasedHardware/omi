package main

import (
	"context"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Consumer cadences from backend/routers/pusher.py.
const (
	transcriptFlushInterval = time.Second
	audioWakeInterval       = time.Second
	speakerProcessInterval  = 15 * time.Second
)

// transcripts flushes queued transcript items every second, in order. Each item goes to
// every transcript sink concurrently; one sink's failure never blocks the others. After the
// socket closes it keeps going until the queue is empty.
func (c *connection) transcripts(ctx context.Context, stop <-chan struct{}) {
	tick := time.NewTicker(transcriptFlushInterval)
	defer tick.Stop()
	for {
		stopped := wait(ctx, stop, tick.C, nil)
		for _, item := range c.session.Transcripts.Drain() {
			c.dispatchTranscript(ctx, item)
		}
		if stopped || ctx.Err() != nil {
			return
		}
	}
}

func (c *connection) dispatchTranscript(ctx context.Context, item pushd.TranscriptItem) {
	s := c.srv
	var group sync.WaitGroup
	for name, sink := range s.sinks.transcripts {
		group.Go(func() {
			err := sink.Transcript(ctx, c.params.UID, c.params.ClientKind, item)
			s.m.dispatched(name, err)
			if err != nil {
				s.log.Error("pushd transcript dispatch failed", "sink", name, "error_type", errorType(err))
			}
		})
	}
	group.Wait()
}

// audio wakes as soon as an optional audio batch is queued and dispatches each in order,
// releasing its bytes from the connection budget whatever the outcome.
func (c *connection) audio(ctx context.Context, stop <-chan struct{}) {
	tick := time.NewTicker(audioWakeInterval)
	defer tick.Stop()
	s := c.srv
	for {
		stopped := wait(ctx, stop, tick.C, c.session.Audio.Ready())
		for _, item := range c.session.Audio.Take() {
			name := audioSinkName(item.Kind)
			if sink, ok := s.sinks.audio[item.Kind]; ok {
				err := sink.Audio(ctx, c.params.UID, item)
				s.m.dispatched(name, err)
				if err != nil {
					s.log.Error("pushd audio dispatch failed", "sink", name, "error_type", errorType(err))
				}
			}
			c.session.Audio.Release(len(item.Data))
		}
		if stopped || ctx.Err() != nil {
			return
		}
	}
}

// speakers runs aged speaker-sample requests every 15 s, and every request on shutdown.
func (c *connection) speakers(ctx context.Context, stop <-chan struct{}) {
	tick := time.NewTicker(speakerProcessInterval)
	defer tick.Stop()
	s := c.srv
	for {
		stopped := wait(ctx, stop, tick.C, nil)
		for _, item := range pushd.TakeReadySpeakers(c.session.Speakers, time.Now(), stopped) {
			err := s.sinks.speaker.Learn(ctx, c.params.UID, c.params.SampleRate, item)
			s.m.dispatched(sinkSpeakerLearning, err)
			if err != nil {
				s.log.Error("pushd speaker learning failed", "error_type", errorType(err))
			}
		}
		if stopped || ctx.Err() != nil {
			return
		}
	}
}

// wait blocks until a tick, a wake, the socket's stop or cancellation, and reports whether
// the socket has stopped.
func wait(ctx context.Context, stop <-chan struct{}, tick <-chan time.Time, wake <-chan struct{}) bool {
	select {
	case <-stop:
		return true
	case <-ctx.Done():
		return true
	case <-tick:
	case <-wake:
	}
	select {
	case <-stop:
		return true
	default:
		return false
	}
}
