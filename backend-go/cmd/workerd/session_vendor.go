package main

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"slices"
	"sync"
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

func (s sessionGPU) runVendor(ctx context.Context, route session.Route, vendor sessionVendor, slots chan struct{}) {
	var group sync.WaitGroup
	defer group.Wait()
	for ctx.Err() == nil {
		// A bad receipt still allows one claim before the error backoff.
		replayErr := s.replayVendor(ctx, route)
		claimed, err := s.startVendor(ctx, route, vendor, slots, &group)
		if (replayErr != nil || err != nil) && ctx.Err() == nil {
			s.logger.Warn("session log pass failed", "operation", "vendor")
		}
		if !claimed || replayErr != nil {
			select {
			case <-ctx.Done():
				return
			case <-time.After(time.Second):
			}
		}
	}
}

func (s sessionGPU) replayVendor(ctx context.Context, route session.Route) error {
	replay, cancel := context.WithTimeout(ctx, vendorTimeout)
	defer cancel()
	// Bound recovery work even when receipts arrive faster than we settle them.
	for range 8 {
		if replayed, err := s.store.ReplayVendorReceipt(replay, route); err != nil || !replayed {
			return err
		}
	}
	return nil
}

func (s sessionGPU) claimVendor(ctx context.Context, route session.Route) ([]sessionstore.Lease, error) {
	return s.store.Claim(ctx, route, 1, 7200, vendorLease)
}

func (s sessionGPU) startVendor(ctx context.Context, route session.Route, vendor sessionVendor, slots chan struct{}, group *sync.WaitGroup) (bool, error) {
	select {
	case <-ctx.Done():
		return false, ctx.Err()
	case slots <- struct{}{}:
	}
	var acquired time.Time
	if s.vendorSlots != nil {
		acquired = time.Now()
		s.vendorSlots.WithLabelValues(string(route)).Inc()
	}
	// Start both budgets before claiming. Only a claimed lease transfers
	// ownership of the contexts and slot to an in-flight worker.
	pass, cancel := context.WithTimeout(ctx, vendorLease)
	call, stop := context.WithTimeout(pass, vendorTimeout)
	release := func() {
		stop()
		cancel()
		if s.vendorSlots != nil {
			s.vendorSlots.WithLabelValues(string(route)).Dec()
			s.slotSeconds.WithLabelValues(string(route)).Add(time.Since(acquired).Seconds())
		}
		<-slots
	}
	leases, err := s.claimVendor(call, route)
	if err != nil || len(leases) == 0 {
		release()
		return false, err
	}
	group.Go(func() {
		defer release()
		if err := s.executeVendor(pass, call, leases[0], vendor); err != nil && ctx.Err() == nil {
			s.logger.Warn("session log pass failed", "operation", "vendor")
		}
	})
	return true, nil
}

// Only the store can add recovery evidence. Keep it out of admission metadata.
type vendorMetadata struct {
	session.Metadata
	RecoverySeconds float64 `json:"gpu_recovery_seconds"`
	ModulateEmpty   bool    `json:"modulate_empty"`
}

func (s sessionGPU) observeRecovery(from string, to session.Route, outcome string) {
	if events := s.language.fallbacks; events != nil {
		events.WithLabelValues("stt_selection", from, string(to), "other", outcome).Inc()
	}
}

func (s sessionGPU) executeVendor(ctx, call context.Context, held sessionstore.Lease, vendor sessionVendor) error {
	c, token := held.Chunk, held.Reservation()
	return s.queue.Tenant(ctx, c.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		var m vendorMetadata
		if err := json.Unmarshal(c.Metadata, &m); err != nil {
			return err
		}
		duration := c.CaptureEnd - c.CaptureStart
		// GPU failure receipts measure speech but contain no interval positions.
		// Never substitute audio duration or invent spans for those chunks.
		speechSeconds := m.RecoverySeconds
		var err error
		if speechSeconds == 0 {
			speechSeconds, err = session.SpeechLength(m.VendorSpans, duration)
		} else if speechSeconds > duration {
			return session.ErrInvalid
		}
		if err != nil || speechSeconds <= 0 || m.VendorSkip {
			return session.ErrInvalid
		}
		if err = s.store.JournalOpen(call, a, m.JournalGeneration); err != nil {
			return err
		}
		audio, err := s.objects.Open(call, a, c.Key, c.Object)
		if err != nil {
			return err
		}
		// Read before the grant, so a slow preference read never sits between grant and
		// send, and a deleting owner leaves the lease unbilled and unsent.
		hint, err := s.language.hint(call, a, c.Route, m.Language)
		if err != nil {
			return err
		}
		granted, err := s.store.Authorize(call, a, c.Key, token)
		if !granted || err != nil {
			return err
		}
		transcript, err := vendor.SendReserved(call, a, speech.Request{Audio: audio, Language: m.Language, LanguageHint: hint})
		return s.vendorReply(ctx, a, held, m, speechSeconds, transcript, err)
	})
}

func (s sessionGPU) vendorReply(ctx context.Context, a queue.Admitting, held sessionstore.Lease, m vendorMetadata, speechSeconds float64, transcript speech.Transcript, err error) error {
	c, token := held.Chunk, held.Reservation()
	empty := err == nil && len(transcript.Utterances) == 0
	unbilled := err != nil && !speech.ReservedSendMayBePaid(err)
	if m.RecoverySeconds > 0 && c.Route == session.Modulate && (empty || unbilled) {
		if transcript.Release != nil {
			defer transcript.Release()
		}
		if moveErr := s.store.RecoverModulate(ctx, a, c.Key, token, empty); moveErr != nil {
			return moveErr
		}
		s.observeRecovery("modulate", session.Soniox, "degraded")
		return nil
	}
	if err != nil {
		// A lost vendor response offers no evidence that another call is
		// safe. Record the attempt and never send this chunk again.
		_, settleErr := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: !unbilled, Failed: true})
		return errors.Join(err, settleErr)
	}
	if m.ModulateEmpty && c.Route == session.Soniox && empty {
		if transcript.Release != nil {
			defer transcript.Release()
		}
		// Both recognizers confirmed no words. Match GPU no_recoverable_speech.
		changed, settleErr := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: true, SpeechDetectedNoText: speechSeconds >= 2})
		if changed {
			s.observeRecovery("batch", "none", "exhausted")
			s.reportCleanup(s.objects.Delete(ctx, a, c.Key, c.Object))
		}
		return settleErr
	}
	return s.finishVendor(ctx, a, held, transcript, speechSeconds, m.VendorSpans)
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
	err = s.store.RecordVendorReceipt(write, a, c.Key, token, result)
	cancel()
	// Retry only the fenced SQL write, within the original pass budget.
	// A lost acknowledgement cannot overwrite a receipt or resend audio.
	for err != nil && !errors.Is(err, session.ErrLease) {
		select {
		case <-ctx.Done():
			return errors.Join(err, ctx.Err())
		case <-time.After(time.Second):
			err = s.store.RecordVendorReceipt(ctx, a, c.Key, token, result)
		}
	}
	// A privacy refusal retires the grant with a terminal paid mark.
	// Discard the vendor copy even though the transcript was refused.
	if transcript.Release != nil {
		transcript.Release()
	}
	if err != nil {
		return err
	}
	if spans == nil {
		s.observeRecovery("batch", c.Route, "recovered")
	}
	if _, err := s.store.Settle(ctx, a, c.Key, token, result); err != nil {
		return err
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
	payload := map[string]any{
		"audio_seconds": duration, "speech_seconds": speechSeconds, "words_provider": provider, "recovery_version": 1,
		"language": transcript.Language, "words": words,
		"diarization": map[string]any{"turns": turns},
	}
	if spans != nil {
		payload["speech_spans"] = spans
	}
	raw, err := json.Marshal(payload)
	out.Payload = raw
	return out, err
}
