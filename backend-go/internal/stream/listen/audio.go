package listen

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

type edgeAudio struct {
	EdgeAudio
	policy         rules.Coalescer
	batch          lep.Batch
	claim          []byte
	detectorOutput []float32
	wire           []byte
	sendVAD        bool
	vadFrom        uint64
}

func (a *edgeAudio) control(session Session, upstream Socket, control lep.Control, at time.Time) error {
	nextVAD := a.VAD != nil && control.VAD
	if nextVAD != a.sendVAD || control.VADFrom != a.vadFrom {
		if err := a.flush(session, upstream, a.policy.Barrier(at)); err != nil {
			return err
		}
		a.sendVAD, a.vadFrom = nextVAD, control.VADFrom
	}
	return a.flush(session, upstream, a.policy.SetCoalesce(control.Coalesce))
}

func (a *edgeAudio) receive(session Session, upstream Socket, msg incoming) error {
	if msg.Text {
		if rules.ClassifyClientText(msg.Data) == rules.ClientClaim {
			a.claim = msg.Data
			return nil
		}
		if err := a.flush(session, upstream, a.policy.Barrier(msg.at)); err != nil {
			return err
		}
		// Python accepts non-finite JSON numbers. When only Python can
		// decide whether text replaces a claim, give it both in order.
		if a.claim != nil && !json.Valid(msg.Data) {
			if err := upstream.Send(session, Message{Text: true, Data: a.claim}); err != nil {
				return err
			}
			a.claim = nil
		} else if rules.IsCaptureClaim(msg.Data) {
			a.claim = nil
		}
		return upstream.Send(session, msg.Message)
	}
	return a.binary(session, upstream, msg)
}

func (a *edgeAudio) binary(session Session, upstream Socket, msg incoming) error {
	frame := lep.Frame{RecvUnixNano: msg.at.UnixNano(), Raw: msg.Data, Claim: a.claim}
	a.claim = nil
	var decodeErr error
	if len(frame.Raw) > rules.MaxTinyBytes {
		frame.PCM, decodeErr = a.Decoder.Decode(nil, frame.Raw)
	}
	kind := rules.KindOf(len(frame.Raw), decodeErr != nil)
	step := a.policy.Add(kind, rules.Frame{
		At: msg.at, RawLen: len(frame.Raw), PCMLen: len(frame.PCM), ClaimLen: len(frame.Claim),
	})
	if err := a.flush(session, upstream, step.Before); err != nil {
		return err
	}
	switch kind {
	case rules.FrameAudio:
		a.batch.Kind = lep.KindAudio
	case rules.FrameTiny:
		a.batch.Kind = lep.KindTiny
	case rules.FrameDecodeFailed:
		a.batch.Kind = lep.KindDecodeFailed
	}
	a.batch.Frames = append(a.batch.Frames, frame)
	if a.VAD != nil && len(frame.PCM) > 0 {
		if err := a.score(frame.PCM); err != nil {
			return err
		}
	}
	return a.flush(session, upstream, step.After)
}

func (a *edgeAudio) score(pcm []byte) error {
	first, probabilities, err := a.VAD.Append(a.detectorOutput[:0], pcm)
	if err != nil {
		return err
	}
	a.detectorOutput = probabilities
	if !a.sendVAD {
		return nil
	}
	for i, probability := range probabilities {
		at := first + uint64(i)*lep.VADWindow
		if at < a.vadFrom {
			continue
		}
		if len(a.batch.VAD.Probs) == 0 {
			a.batch.VAD.FirstWindowSample = at
		}
		a.batch.VAD.Probs = append(a.batch.VAD.Probs, probability)
	}
	return nil
}

func (a *edgeAudio) flush(session Session, upstream Socket, why rules.Flush) error {
	if why == rules.FlushNone {
		return nil
	}
	a.batch.Gap = why == rules.FlushGap
	wire, err := lep.AppendBatch(a.wire[:0], &a.batch)
	if err != nil {
		return err
	}
	if err := upstream.Send(session, Message{Data: wire}); err != nil {
		return err
	}
	a.wire = wire
	a.batch.Seq++
	clear(a.batch.Frames)
	a.batch.Frames = a.batch.Frames[:0]
	a.batch.VAD.Probs = a.batch.VAD.Probs[:0]
	return nil
}
