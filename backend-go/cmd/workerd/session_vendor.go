package main

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type sessionVendor interface {
	SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error)
}

func (s sessionGPU) vendorPass(ctx context.Context, route session.Route, vendor sessionVendor) error {
	leases, err := s.store.Claim(ctx, route, 1, 7200, s.lease)
	if err != nil || len(leases) == 0 {
		return err
	}
	held := leases[0]
	c, token := held.Chunk, held.Reservation()
	return s.queue.Tenant(ctx, c.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		var m session.Metadata
		if err := json.Unmarshal(c.Metadata, &m); err != nil {
			return err
		}
		audio, err := s.objects.Open(ctx, a, c.Key, c.Object)
		if err != nil {
			return err
		}
		granted, err := s.store.Authorize(ctx, a, c.Key, token)
		if !granted || err != nil {
			return err
		}
		transcript, err := vendor.SendReserved(ctx, a, speech.Request{Audio: audio, Language: m.Language})
		if err != nil {
			// A lost vendor response offers no evidence that another call is
			// safe. Record the attempt and never send this chunk again.
			_, settleErr := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: true, Failed: true})
			return errors.Join(err, settleErr)
		}
		result, err := vendorResult(transcript, c.CaptureEnd-c.CaptureStart, string(route))
		if err != nil {
			_, settleErr := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: true, Failed: true})
			return errors.Join(err, settleErr)
		}
		if _, err := s.store.Settle(ctx, a, c.Key, token, result); err != nil {
			return err
		}
		return s.objects.Delete(ctx, a, c.Key, c.Object)
	})
}

type vendorWord struct {
	Text      string     `json:"word"`
	Speaker   string     `json:"speaker"`
	Timestamp [2]float64 `json:"timestamp"`
}

type vendorSpan struct {
	Start   float64 `json:"start"`
	End     float64 `json:"end"`
	Speaker string  `json:"speaker"`
}

func vendorResult(transcript speech.Transcript, duration float64, provider string) (session.Result, error) {
	words := make([]vendorWord, 0, len(transcript.Utterances))
	spans := make([]vendorSpan, 0, len(transcript.Utterances))
	var speechSeconds float64
	turns := make([]vendorSpan, 0, len(transcript.Utterances))
	lines := slices.Clone(transcript.Utterances)
	slices.SortStableFunc(lines, func(a, b speech.Utterance) int { return cmp.Compare(a.Start, b.Start) })
	for _, line := range lines {
		start, end := min(line.Start, duration), min(line.End, duration)
		if !(start >= 0 && end > start) {
			continue
		}
		words = append(words, vendorWord{line.Text, line.Speaker, [2]float64{start, end}})
		turnStart := start
		if len(turns) > 0 {
			turnStart = max(turnStart, turns[len(turns)-1].End)
		}
		if end > turnStart && !line.SpeakerFallback {
			turns = append(turns, vendorSpan{turnStart, end, line.Speaker})
		}
		if len(spans) > 0 && start <= spans[len(spans)-1].End {
			last := &spans[len(spans)-1]
			speechSeconds += max(0, end-last.End)
			last.End = max(last.End, end)
		} else {
			spans = append(spans, vendorSpan{start, end, line.Speaker})
			speechSeconds += end - start
		}
	}
	out := session.Result{SpeechSeconds: speechSeconds, Paid: true}
	if len(words) == 0 {
		return out, nil
	}
	raw, err := json.Marshal(map[string]any{
		"audio_seconds": duration, "speech_seconds": speechSeconds, "words_provider": provider + "_batch",
		"language": transcript.Language, "words": words, "speech_spans": spans,
		"diarization": map[string]any{"turns": turns},
	})
	out.Payload = raw
	return out, err
}
