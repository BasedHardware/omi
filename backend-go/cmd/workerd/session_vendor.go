package main

import (
	"cmp"
	"context"
	"crypto/rand"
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
	// Independent of the admission minimum. Only two clean empty replies qualify.
	emptyReplyLimitSeconds = 2

	vendorTimeout = 6 * time.Minute
	vendorLease   = vendorTimeout + 30*time.Second
	// serve waits at least 25 s for vendor calls after shutdown starts. A call still
	// running after this long is cut off, which leaves time to record it.
	defaultShutdownCall = 20 * time.Second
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
			if !claimed && s.onVendorIdle != nil {
				s.onVendorIdle()
			}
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
	// A slot can free up at the moment shutdown starts. Claim nothing then.
	if ctx.Err() != nil {
		<-slots
		return false, ctx.Err()
	}
	var acquired time.Time
	if s.vendorSlots != nil {
		acquired = time.Now()
		s.vendorSlots.WithLabelValues(string(route)).Inc()
	}
	// Start both budgets before claiming. Only a claimed lease transfers
	// ownership of the contexts and slot to an in-flight worker.
	// Shutdown stops claims at once. A call that has started may already be billed,
	// so it gets shutdownCall to finish, and its result is always recorded.
	pass, cancel := context.WithTimeout(context.WithoutCancel(ctx), vendorLease)
	call, stop := context.WithTimeout(pass, vendorTimeout)
	budget := s.shutdownCall
	if budget == 0 {
		budget = defaultShutdownCall
	}
	unbind := context.AfterFunc(ctx, func() { time.AfterFunc(budget, stop) })
	release := func() {
		unbind()
		stop()
		cancel()
		if s.vendorSlots != nil {
			s.vendorSlots.WithLabelValues(string(route)).Dec()
			s.slotSeconds.WithLabelValues(string(route)).Add(time.Since(acquired).Seconds())
		}
		<-slots
	}
	claim, endClaim := context.WithTimeout(ctx, vendorTimeout)
	leases, err := s.claimVendor(claim, route)
	endClaim()
	if err != nil || len(leases) == 0 {
		release()
		return false, err
	}
	group.Go(func() {
		defer release()
		if err := s.executeVendor(ctx, pass, call, leases[0], vendor); err != nil {
			s.logger.Warn("session log pass failed", "operation", "vendor")
		}
	})
	return true, nil
}

// executeVendor sends one claimed chunk. Nothing is sent once serving ends. ctx
// records the outcome and call bounds the send.
func (s sessionGPU) executeVendor(serving, ctx, call context.Context, held sessionstore.Lease, vendor sessionVendor) error {
	c, token := held.Chunk, held.Reservation()
	return s.queue.Tenant(ctx, c.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		var m session.Metadata
		if err := json.Unmarshal(c.Metadata, &m); err != nil {
			return err
		}
		spans, speechSeconds, err := vendorSpeech(m, c.CaptureEnd-c.CaptureStart)
		if err != nil {
			return err
		}
		if m.JournalGeneration != nil {
			return session.ErrInvalid
		}
		audio, err := s.objects.Open(call, a, c.Key, c.Object)
		if errors.Is(err, session.ErrCopyGone) {
			_, closeErr := s.store.CloseCopyGone(ctx, a, held)
			return errors.Join(err, closeErr)
		}
		if err != nil {
			return err
		}
		// Read before the grant, so a slow preference read never sits between grant and
		// send, and a deleting owner leaves the lease unbilled and unsent.
		hint, err := s.language.hint(call, a, c.Route, m.Language)
		if err != nil {
			return err
		}
		granted, err := s.authorizeVendor(serving, ctx, call, a, held)
		if !granted || err != nil {
			return err
		}
		transcript, err := vendor.SendReserved(call, a, speech.Request{Audio: audio, Language: m.Language, LanguageHint: hint,
			FinalTry: m.VendorResend == session.ResendFinal, Job: m.VendorJob, ChunkKey: string(c.Key), Reservation: token})
		if err != nil {
			return s.failSend(ctx, a, held, err)
		}
		if proceed, replyErr := s.checkVendorReply(ctx, a, held, m, transcript, speechSeconds); !proceed {
			return replyErr
		}
		s.language.reply(c.Route, m.Language, transcript.Utterances)
		return s.finishVendor(ctx, a, held, transcript, speechSeconds, spans)
	})
}

// checkVendorReply counts clean empty replies before the deletion check. Only
// replies that still need ordinary transcript processing return true.
func (s sessionGPU) checkVendorReply(ctx context.Context, a queue.Admitting, held sessionstore.Lease, m session.Metadata, transcript speech.Transcript, speechSeconds float64) (bool, error) {
	c := held.Chunk
	empty := len(transcript.Utterances) == 0
	if empty && s.observeEmpty != nil {
		s.observeEmpty(c.Route, transcript.AudioDurationMS, transcript.CoversAudio(c.CaptureEnd-c.CaptureStart))
	}
	if ok, err := s.replyAllowed(ctx, a, held, transcript); !ok {
		return false, err
	}
	quiet := empty && c.Kind == session.ExternalUpload && m.GPUHandover == nil &&
		speechSeconds < emptyReplyLimitSeconds && transcript.CoversAudio(c.CaptureEnd-c.CaptureStart)
	if !quiet {
		return true, nil
	}
	switch m.VendorResend {
	case "":
		_, err := s.store.FailVendor(ctx, a, held, sessionstore.VendorEmpty, false)
		// Either failed write can leave a saved Soniox job for lease recovery.
		if err == nil && transcript.Release != nil {
			transcript.Release()
		}
		return false, errors.Join(session.ErrInvalid, err)
	case string(sessionstore.VendorEmpty):
		changed, err := s.store.Settle(ctx, a, c.Key, held.Reservation(), session.Result{Paid: true})
		if err != nil {
			return false, err
		}
		if transcript.Release != nil {
			defer transcript.Release()
		}
		if changed && s.observeQuiet != nil {
			s.observeQuiet(c.Route)
		}
		return false, s.releaseStaged(ctx, a, c)
	}
	return true, nil
}

func (s sessionGPU) replyAllowed(ctx context.Context, a queue.Admitting, held sessionstore.Lease, transcript speech.Transcript) (bool, error) {
	ok, err := s.vendorAllowed(ctx, ctx, a, held, sessionstore.AfterReply)
	// Without the refusal on record the row still names this job. Leave the
	// remote copy to its next pass or the staging sweep.
	if !ok && err == nil && transcript.Release != nil {
		transcript.Release()
	}
	return ok, err
}

func (s sessionGPU) authorizeVendor(serving, ctx, call context.Context, a queue.Admitting, held sessionstore.Lease) (bool, error) {
	if ok, err := s.vendorAllowed(ctx, call, a, held, sessionstore.BeforeGrant); !ok {
		return false, err
	}
	if serving.Err() != nil {
		_, err := s.store.Release(ctx, a, held.Chunk.Key, held.Reservation(), 0)
		return false, errors.Join(serving.Err(), err)
	}
	return s.store.Authorize(call, a, held.Chunk.Key, held.Reservation())
}

// Retry a failed post-send read with the reply in memory, never by issuing
// another paid call. A cut made during the call frees the slot at once. A pre-send failure gives the slot and attempt back.
func (s sessionGPU) vendorAllowed(ctx, check context.Context, a queue.Admitting, held sessionstore.Lease, stage sessionstore.VendorStage) (bool, error) {
	if stage == sessionstore.AfterReply {
		// Leave time to refund the grant before the lease expiry sweep.
		if !held.Until.IsZero() {
			bounded, cancel := context.WithDeadline(check, held.Until.Add(-5*time.Second))
			defer cancel()
			check = bounded
		}
	}
	delay := 2 * time.Second
	for {
		err := s.store.CheckVendorSend(check, a, held.Chunk.Key, stage)
		deleted := errors.Is(err, session.ErrDeleted)
		if err == nil {
			return true, nil
		}
		if stage == sessionstore.AfterReply && !deleted && !sessionstore.UnsettledDeletion(err) && check.Err() == nil {
			var jitter [1]byte
			rand.Read(jitter[:])
			select {
			case <-time.After(delay + delay*time.Duration(jitter[0])/512):
				delay = min(2*delay, 30*time.Second)
				continue
			case <-check.Done():
			}
		}
		write, cancel := pg.Cleanup(ctx, 5*time.Second)
		defer cancel()
		return false, s.store.RefuseVendor(write, a, held, err, stage)
	}
}

// vendorSpeech is the speech a vendor chunk may be sent for.
func vendorSpeech(m session.Metadata, duration float64) ([]session.SpeechSpan, float64, error) {
	spans := m.VendorSpans
	if m.GPUHandover != nil {
		spans = m.GPUHandover
	}
	seconds, err := session.SpeechLength(spans, duration)
	if err != nil || seconds <= 0 || (m.VendorSkip && m.VendorResend != session.ResendFinal) {
		return nil, 0, session.ErrInvalid
	}
	return spans, seconds, nil
}

func (s sessionGPU) failSend(ctx context.Context, a queue.Admitting, held sessionstore.Lease, sendErr error) error {
	if errors.Is(sendErr, session.ErrPrivacyPending) || errors.Is(sendErr, session.ErrDeleted) {
		write, cancel := pg.Cleanup(ctx, 5*time.Second)
		defer cancel()
		return s.store.RefuseVendor(write, a, held, sendErr, sessionstore.BeforeSonioxPost)
	}
	cause := sessionstore.VendorRefused
	switch {
	case errors.Is(sendErr, speech.ErrJobPending):
		cause = sessionstore.VendorJobPending
	case speech.ReservedSendMayBePaid(sendErr):
		cause = sessionstore.VendorUnresolved
	}
	// The send may have used up the call's own deadline, not the pass's.
	_, err := s.store.FailVendor(ctx, a, held, cause, speech.ReservedSendError(sendErr))
	return errors.Join(sendErr, err)
}

func (s sessionGPU) finishVendor(ctx context.Context, a queue.Admitting, held sessionstore.Lease, transcript speech.Transcript, speechSeconds float64, spans []session.SpeechSpan) error {
	c, token := held.Chunk, held.Reservation()
	result, err := vendorResult(transcript, c.CaptureEnd-c.CaptureStart, speechSeconds, spans, string(c.Route))
	if err == nil {
		err = publishable(c, result)
	}
	if err != nil && len(transcript.Utterances) == 0 {
		var m session.Metadata
		if json.Unmarshal(c.Metadata, &m) == nil && m.GPUHandover != nil && m.VendorResend != session.ResendFinal {
			return s.emptyHandover(ctx, a, held, transcript, speechSeconds)
		}
	}
	if err != nil {
		_, settleErr := s.store.FailVendor(ctx, a, held, sessionstore.VendorNoWords, false)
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
	if changed, err := s.store.Settle(ctx, a, c.Key, token, result); err != nil || !changed {
		return err
	}
	return s.releaseStaged(ctx, a, c)
}

// emptyHandover settles an empty reply for audio the GPU failed as Python
// does: Modulate's gets one Soniox try, and Soniox's closes the chunk complete
// with no words.
func (s sessionGPU) emptyHandover(ctx context.Context, a queue.Admitting, held sessionstore.Lease, transcript speech.Transcript, speechSeconds float64) error {
	c, token := held.Chunk, held.Reservation()
	if transcript.Release != nil {
		defer transcript.Release()
	}
	if c.Route == session.Modulate {
		moved, err := s.store.HandoverSoniox(ctx, a, c.Key, token)
		if err == nil && !moved {
			err = session.ErrLease
		}
		return err
	}
	// Match the phone retention threshold in batch_pipeline_projection.
	if changed, err := s.store.Settle(ctx, a, c.Key, token, session.Result{Paid: true, SpeechDetectedNoText: speechSeconds >= 2}); err != nil || !changed {
		return err
	}
	return s.releaseStaged(ctx, a, c)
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
		// A point word carries text but contributes no voice time.
		start, end := line.Start, min(line.End, duration)
		if !(start >= 0 && end >= start) {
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
	// The measured speech may pass the audio's end by a sample of rounding.
	speechSeconds = min(speechSeconds, duration)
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
