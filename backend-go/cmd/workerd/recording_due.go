package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	recordingDueInterval = 5 * time.Second
	// One pass takes at most 8 claims of 16, so a backlog cannot hold the loop.
	maxRecordingDueBatches = 8
)

func (s *sessionRuntime) recordingDue(ctx context.Context) error {
	var proof pushdrecord.PodProof
	var failure error
	for range maxRecordingDueBatches {
		rows, err := s.store.ClaimRecordings(ctx)
		if err != nil {
			return errors.Join(failure, err)
		}
		proved, err := s.dueBatch(ctx, rows, &proof)
		failure = errors.Join(failure, err)
		// Without a proof, another claim would only park more rows.
		if !proved || len(rows) < sessionstore.RecordingClaimLimit || ctx.Err() != nil {
			break
		}
	}
	return failure
}

// dueBatch reports whether every pod proof it needed was available.
func (s *sessionRuntime) dueBatch(ctx context.Context, rows []sessionstore.DueRecording, proof *pushdrecord.PodProof) (bool, error) {
	proved := true
	var failure error
	for _, r := range rows {
		if ctx.Err() != nil {
			return proved, errors.Join(failure, ctx.Err())
		}
		chase := r.State == "words_saved"
		// Saved words can hide reopened audio, whose seal needs the proof. A chase does not.
		if !proof.Fresh(time.Now()) {
			var err error
			if *proof, err = s.pods(ctx); err != nil {
				proved = false
				failure = errors.Join(failure, err)
				if !chase {
					continue
				}
			}
		}
		failure = errors.Join(failure, s.processDue(ctx, r, *proof, chase))
	}
	return proved, failure
}

func (s *sessionRuntime) processDue(ctx context.Context, r sessionstore.DueRecording, proof pushdrecord.PodProof, chase bool) error {
	call, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	return s.gpu.queue.Tenant(call, r.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		if e := sc.TrySubject(call, "recording.due", r.Span); e != nil {
			return e
		}
		refused, e := s.privacy.PublicationRefused(call, r.UID, r.Session)
		if e != nil {
			return e
		}
		var due pushdrecord.DueOutcome
		if refused {
			due, e = s.sealer.RecoverRefused(call, r.UID, r.CID)
		} else {
			due, e = s.sealer.RecoverDueDetail(call, r.UID, r.CID, r.Bytes, proof, chase)
		}
		if e != nil {
			return e
		}
		s.steps.WithLabelValues("recording_due", due.Outcome).Inc()
		switch due.Outcome {
		case "sealed", "words_saved", "no_audio", "erased", "visible":
			return s.store.FinishRecording(call, a, r, due.Outcome)
		case "chase":
			if e = s.outbox.ChaseCard(call, a, r.CID, r.Deadline); e != nil {
				return e
			}
		}
		delay, reason := dueBackoff(due, r.Reason)
		if reason == "" && r.Reason == "" {
			return nil // The claim already set the ordinary deadline.
		}
		return s.store.DeferRecording(call, a, r, delay, reason)
	})
}

// dueBackoff schedules the next look at a row this pass could not finish. The stored
// reason is both the step reached so far and the mark of a row that yields to active ones.
func dueBackoff(due pushdrecord.DueOutcome, reason string) (time.Duration, string) {
	if due.NotGoOwner {
		return 24 * time.Hour, "not_go_owner"
	}
	switch due.Outcome {
	case "held", "missing":
		switch reason {
		case due.Outcome + "_15m":
			return time.Hour, due.Outcome + "_1h"
		case due.Outcome + "_1h", due.Outcome + "_6h":
			return 6 * time.Hour, due.Outcome + "_6h"
		}
		return 15 * time.Minute, due.Outcome + "_15m"
	case "partial":
		return 6 * time.Hour, "partial"
	}
	return 5 * time.Minute, ""
}
