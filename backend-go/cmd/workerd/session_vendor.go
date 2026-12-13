package main

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	vendorTimeout = 6 * time.Minute
	vendorLease   = vendorTimeout + 30*time.Second
)

type sessionVendor interface {
	SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error)
}

// The database lease covers the entire pass, including settlement. Start
// the provider budget before claiming so staging cannot consume the margin.
func (s sessionGPU) claimVendor(ctx context.Context, route session.Route) ([]sessionstore.Lease, error) {
	return s.store.Claim(ctx, route, 1, 7200, vendorLease)
}

func (s sessionGPU) vendorPass(ctx context.Context, route session.Route, vendor sessionVendor) error {
	ctx, cancel := context.WithTimeout(ctx, vendorLease)
	defer cancel()
	call, stop := context.WithTimeout(ctx, vendorTimeout)
	defer stop()
	if replayed, err := s.store.ReplayVendorReceipt(call, route); err != nil || replayed {
		return err
	}
	leases, err := s.claimVendor(call, route)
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
		duration := c.CaptureEnd - c.CaptureStart
		speechSeconds, err := session.SpeechLength(m.VendorSpans, duration)
		if err != nil || speechSeconds <= 0 || m.VendorSkip {
			return session.ErrInvalid
		}
		audio, err := s.objects.Open(call, a, c.Key, c.Object)
		if err != nil {
			return err
		}
		granted, err := s.store.Authorize(call, a, c.Key, token)
		if !granted || err != nil {
			return err
		}
		transcript, err := vendor.SendReserved(call, a, speech.Request{Audio: audio, Language: m.Language})
		if err != nil {
			// A lost vendor response offers no evidence that another call is
			// safe. Record the attempt and never send this chunk again.
			_, settleErr := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: speech.ReservedSendMayBePaid(err), Failed: true})
			return errors.Join(err, settleErr)
		}
		return s.finishVendor(ctx, a, held, transcript, speechSeconds, m.VendorSpans)
	})
}

func (s sessionGPU) finishVendor(ctx context.Context, a queue.Admitting, held sessionstore.Lease, transcript speech.Transcript, speechSeconds float64, spans []session.SpeechSpan) error {
	c, token := held.Chunk, held.Reservation()
	result, err := vendorResult(transcript, c.CaptureEnd-c.CaptureStart, speechSeconds, spans, string(c.Route))
	if err != nil {
		_, settleErr := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: true, Failed: true})
		if transcript.Release != nil {
			transcript.Release()
		}
		return errors.Join(err, settleErr)
	}
	// A shutdown after the paid reply must still leave a replayable receipt.
	write, cancel := pg.Cleanup(ctx, 5*time.Second)
	defer cancel()
	receiptErr := s.store.RecordVendorReceipt(write, a, c.Key, token, result)
	if receiptErr != nil && !errors.Is(receiptErr, session.ErrLease) {
		// Resolve an ambiguous write with the same token and result.
		// Settlement also commits the full receipt.
		retry, stop := pg.Cleanup(ctx, 5*time.Second)
		defer stop()
		if _, settleErr := s.store.Settle(retry, a, c.Key, token, result); settleErr != nil {
			return errors.Join(receiptErr, settleErr)
		}
	}
	// A privacy refusal retires the grant with a terminal paid mark.
	// Discard the vendor copy even though the transcript was refused.
	if transcript.Release != nil {
		transcript.Release()
	}
	if errors.Is(receiptErr, session.ErrLease) {
		return receiptErr
	}
	if receiptErr == nil {
		if _, err := s.store.Settle(ctx, a, c.Key, token, result); err != nil {
			return err
		}
	}
	return s.objects.Delete(ctx, a, c.Key, c.Object)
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

func vendorResult(transcript speech.Transcript, duration, speechSeconds float64, spans []session.SpeechSpan, provider string) (session.Result, error) {
	words := make([]vendorWord, 0, len(transcript.Utterances))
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

	}
	out := session.Result{SpeechSeconds: speechSeconds, Paid: true}
	if len(words) == 0 {
		return session.Result{}, session.ErrInvalid
	}
	if slices.ContainsFunc(lines, func(line speech.Utterance) bool { return line.SpeakerFallback }) {
		turns = nil
	}
	raw, err := json.Marshal(map[string]any{
		"audio_seconds": duration, "speech_seconds": speechSeconds, "words_provider": provider, "recovery_version": 1,
		"language": transcript.Language, "words": words, "speech_spans": spans,
		"diarization": map[string]any{"turns": turns},
	})
	out.Payload = raw
	return out, err
}
