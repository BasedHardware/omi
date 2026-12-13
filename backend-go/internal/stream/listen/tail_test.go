package listen

import (
	"context"
	"io"
	"slices"
	"testing"
	"testing/synctest"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

type tailSocket struct {
	in      chan incoming
	frames  []string
	sendErr error
	end     rules.Side
	aborted bool
}

func (s *tailSocket) Receive(Session) (Message, *rules.Peer) {
	msg := <-s.in
	return msg.Message, msg.peer
}

func (s *tailSocket) Send(_ Session, msg Message) error {
	if s.aborted || s.end.Act != rules.ActNone {
		return io.ErrClosedPipe
	}
	batch, err := lep.Decode(msg.Data)
	if err != nil {
		return err
	}
	for _, frame := range batch.Frames {
		s.frames = append(s.frames, string(frame.Raw))
	}
	return s.sendErr
}

func (s *tailSocket) End(_ Session, side rules.Side) { s.end = side }

func (s *tailSocket) Abort(Session) {
	s.aborted = true
	close(s.in)
}

type tailDecoder struct{ first func() }

func (d tailDecoder) Decode(dst, raw []byte) ([]byte, error) {
	if string(raw) == "head" {
		d.first()
		// Park both readers at the pump while it still owns the first frame.
		synctest.Wait()
	}
	return append(dst, raw...), nil
}

func TestEdgeTailBeforeAbort(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		// Repeat the tie because select can deliver either ready message first.
		for range 64 {
			for _, tc := range []struct {
				name    string
				sendErr error
				code    uint16
				want    []string
			}{
				{"upstream close", nil, 1000, []string{"head", "tail"}},
				{"upstream write failed", io.ErrClosedPipe, 1000, []string{"head", "tail"}},
				{"drain", nil, rules.CodeServiceRestart, []string{"head"}},
			} {
				ctx, cancel := context.WithCancel(t.Context())
				client := &tailSocket{in: make(chan incoming, 2)}
				client.in <- incoming{Message: Message{Data: []byte("head")}}
				client.in <- incoming{Message: Message{Data: []byte("tail")}}
				upstream := &tailSocket{in: make(chan incoming, 1), sendErr: tc.sendErr}
				audio := &EdgeAudio{Rate: lep.RateWide, Decoder: tailDecoder{func() {
					if tc.code == rules.CodeServiceRestart {
						cancel()
						return
					}
					upstream.in <- incoming{peer: &rules.Peer{Ending: rules.EndedWithCode, Code: tc.code}}
				}}}
				Relay(ctx, clock.System{}, client, upstream, audio, nil)
				cancel()
				if !slices.Equal(upstream.frames, tc.want) || client.end.Code != tc.code || !upstream.aborted || !client.aborted {
					t.Fatalf("%s: frames=%q close=%+v aborted=%v/%v", tc.name, upstream.frames, client.end, client.aborted, upstream.aborted)
				}
			}
		}
	})
}
