package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (s *sessionRuntime) recordingDue(ctx context.Context) error {
	rows, err := s.store.ClaimRecordings(ctx)
	if err != nil {
		return err
	}
	var proof pushdrecord.PodProof
	var failure error
	for _, r := range rows {
		chase := r.State == "words_saved"
		// Saved words can hide reopened audio, whose seal needs the proof. A chase does not.
		if !proof.Fresh(time.Now()) {
			proof, err = producerPods(ctx)
			if err != nil {
				failure = errors.Join(failure, err)
				if !chase {
					continue
				}
			}
		}
		err = s.processDue(ctx, r, proof, chase)
		failure = errors.Join(failure, err)
	}
	return failure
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
		if e != nil || refused {
			return e
		}
		outcome, e := s.sealer.RecoverDue(call, r.UID, r.CID, r.Bytes, proof, chase)
		if e != nil {
			return e
		}
		s.steps.WithLabelValues("recording_due", outcome).Inc()
		switch outcome {
		case "chase":
			return s.outbox.ChaseCard(call, a, r.CID, r.Deadline)
		case "sealed", "words_saved", "no_audio", "erased", "visible":
			return s.store.FinishRecording(call, a, r, outcome)
		}
		return nil
	})
}
