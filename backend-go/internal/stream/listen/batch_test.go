package listen

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

type batchProbe struct {
	in                           chan incoming
	frames                       []BatchFrame
	events, sent                 []string
	side                         rules.Side
	checkErr, sealErr, acceptErr error
	watermark                    uint64
	terminal, stale              bool
}

func (p *batchProbe) Receive(Session) (Message, *rules.Peer) { m := <-p.in; return m.Message, m.peer }
func (p *batchProbe) Send(_ Session, m Message) error {
	p.sent = append(p.sent, string(m.Data))
	return nil
}
func (p *batchProbe) End(_ Session, side rules.Side) { p.side = side }
func (p *batchProbe) Abort(Session) {
	p.events = append(p.events, "abort")
	if len(p.events) > 1 && p.events[len(p.events)-2] == "abort" {
		close(p.in)
	}
}
func (*batchProbe) Token(Session) string { return "current" }
func (p *batchProbe) Claim(context.Context, Session) error {
	p.events = append(p.events, "claim")
	return nil
}
func (p *batchProbe) Check(_ context.Context, _ Session, renew bool) error {
	if renew {
		p.events = append(p.events, "renew")
	} else {
		p.events = append(p.events, "check")
	}
	return p.checkErr
}
func (p *batchProbe) Expire(context.Context, Session) error {
	p.events = append(p.events, "expire")
	return nil
}
func (p *batchProbe) Disconnect(_ context.Context, _ Session, _ time.Time, terminal bool) error {
	p.events = append(p.events, "disconnect")
	p.terminal = terminal
	return nil
}
func (p *batchProbe) Accept(_ context.Context, _ Session, f BatchFrame) error {
	p.frames = append(p.frames, f)
	p.events = append(p.events, "accept")
	return p.acceptErr
}
func (p *batchProbe) Control(context.Context, Session, []byte) error {
	p.events = append(p.events, "control")
	return nil
}
func (p *batchProbe) Seal(context.Context, Session) (BatchSeal, error) {
	p.events = append(p.events, "seal")
	token := "current"
	if p.stale {
		token = "previous"
	}
	return BatchSeal{ProducerToken: token, Frames: p.watermark, Samples: 2}, p.sealErr
}
func (*batchProbe) Decode(_, raw []byte) ([]byte, error) {
	if string(raw) == "bad" {
		return nil, errors.New("decode")
	}
	return raw, nil
}
func (*batchProbe) Append(_ []float32, _ []byte) (uint64, []float32, error) {
	return 0, []float32{0.65}, nil
}

func (p *batchProbe) batch() Batch {
	return Batch{Producer: p, Sink: p, Audio: EdgeAudio{Rate: 16000, Decoder: p, VAD: p}, Opening: []byte("binding")}
}

func (p *batchProbe) message(data string, text bool) {
	msg := Message{Text: text, Data: []byte(data)}
	p.in <- incoming{Message: msg}
}
func (p *batchProbe) close() {
	p.in <- incoming{peer: &rules.Peer{Ending: rules.EndedWithCode, Code: 1000}}
}

func TestBatchOriginalsAndControlsPrecedeDisconnect(t *testing.T) {
	p := &batchProbe{in: make(chan incoming, 8), watermark: 3}
	const claim = `{"type":"capture_evidence_frame","source_frame":7}`
	p.message(claim, true)
	p.message("abcd", false)
	p.message("bad", false)
	p.message("x", false)
	p.message(`{"type":"finalization_reason","reason":"user_stop"}`, true)
	p.close()
	p.batch().Run(t.Context(), clock.System{}, p)
	want := []string{"claim", "accept", "accept", "accept", "control", "check", "seal", "disconnect", "abort", "abort"}
	if !slices.Equal(p.events, want) || !p.terminal || p.side.Code != 1000 {
		t.Fatalf("%v %+v", p.events, p.side)
	}
	if !slices.Equal(p.sent, []string{"binding", readyBatch, "ping"}) {
		t.Fatal(p.sent)
	}
	a, b, c := p.frames[0], p.frames[1], p.frames[2]
	if string(a.Claim) != claim || len(a.VAD.Probs) != 1 || string(b.Raw) != "bad" || b.PCM != nil || b.Claim != nil || b.StartSample != 2 ||
		c.Sequence != 2 || string(c.Raw) != "x" || c.StartSample != 2 || c.PCM != nil {
		t.Fatal("original, clock, VAD or claim lost")
	}
}

func TestBatchNeverReleasesAnUncommittedOrFencedTail(t *testing.T) {
	failure := errors.New("storage refused")
	for _, tc := range []struct {
		name                string
		accept, check, seal error
		through             uint64
		code                uint16
		wantSeal            bool
	}{
		{"other_producer", nil, nil, nil, 1, 1013, true}, {"short", nil, nil, nil, 0, 1013, true}, {"ahead", nil, nil, nil, 2, 1013, true}, {"storage", nil, nil, failure, 1, 1013, true},
		{"deleting", nil, ErrOwnerDeleting, nil, 1, 4005, false}, {"stale", nil, ErrBatchFenced, nil, 1, 1008, false},
		{"unavailable", nil, failure, nil, 1, 1013, false}, {"overflow", failure, nil, nil, 1, 1013, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := &batchProbe{in: make(chan incoming, 2), watermark: tc.through, stale: tc.name == "other_producer", acceptErr: tc.accept, checkErr: tc.check, sealErr: tc.seal}
			p.message("abcd", false)
			p.close()
			p.batch().Run(t.Context(), clock.System{}, p)
			if p.side.Code != tc.code || !slices.Contains(p.events, "expire") || slices.Contains(p.events, "disconnect") || slices.Contains(p.events, "seal") != tc.wantSeal {
				t.Fatalf("%v %+v", p.events, p.side)
			}
		})
	}
}

func TestBatchKeepaliveRenewAndRestart(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		p := &batchProbe{in: make(chan incoming, 1), watermark: 1}
		ctx, cancel := context.WithCancel(t.Context())
		done := make(chan struct{})
		go func() { defer close(done); p.batch().Run(ctx, clock.System{}, p) }()
		synctest.Wait()
		time.Sleep(65 * time.Second)
		p.message("abcd", false)
		time.Sleep(60 * time.Second)
		cancel()
		<-done
		if len(p.sent) != 15 || !slices.Contains(p.events, "renew") || !slices.Contains(p.events, "disconnect") ||
			p.side.Code != 1012 || p.terminal {
			t.Fatalf("%v %+v sent %d", p.events, p.side, len(p.sent))
		}
	})
}

func TestBatchLongClaimPairsBeyondBinaryLimit(t *testing.T) {
	p := &batchProbe{in: make(chan incoming, 3), watermark: 1}
	claim := `{"type":"capture_evidence_frame","pad":"` + strings.Repeat("x", rules.MaxFrameBytes) + `"}`
	p.message(claim, true)
	p.message("abcd", false)
	p.close()
	p.batch().Run(t.Context(), clock.System{}, p)
	if p.side.Code != 1000 || len(p.frames) != 1 || string(p.frames[0].Claim) != claim {
		t.Fatalf("lost long text claim: %+v %v", p.side, p.events)
	}
}

func (*batchProbe) Events(Session) [][]byte { return nil }

type retryExpiry struct {
	*batchProbe
	calls         int
	first, second error
}

func (p *retryExpiry) Expire(ctx context.Context, _ Session) error {
	p.calls++
	err := p.first
	if p.calls == 2 {
		err = p.second
	}
	if errors.Is(err, context.DeadlineExceeded) {
		<-ctx.Done()
		return ctx.Err()
	}
	return err
}

func TestBatchUnsealedExpiryRetry(t *testing.T) {
	for _, tc := range []struct {
		name          string
		first, second error
		attempts      int
		elapsed       time.Duration
		code          uint16
	}{
		{"timeout_then_success", context.DeadlineExceeded, nil, 2, 3 * time.Second, 1013},
		{"outage", context.DeadlineExceeded, context.DeadlineExceeded, 2, 9 * time.Second, 1013},
		{"ambiguous_then_fenced", context.DeadlineExceeded, ErrBatchFenced, 2, 3 * time.Second, 1013},
		{"lost_authority", ErrBatchFenced, nil, 1, 0, 1013},
		{"deleting", ErrOwnerDeleting, nil, 1, 0, 4005},
		{"deleting_on_retry", errors.New("unavailable"), ErrOwnerDeleting, 2, 0, 4005},
	} {
		t.Run(tc.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				p := &batchProbe{in: make(chan incoming, 2), acceptErr: context.DeadlineExceeded}
				p.message("abcd", false)
				p.close()
				producer := &retryExpiry{batchProbe: p, first: tc.first, second: tc.second}
				b := p.batch()
				b.Producer = producer
				start := time.Now()
				b.Run(t.Context(), clock.System{}, p)
				if producer.calls != tc.attempts || time.Since(start) != tc.elapsed ||
					p.side.Code != tc.code || slices.Contains(p.events, "disconnect") || slices.Contains(p.events, "seal") {
					t.Fatalf("attempts %d, elapsed %v, close %d, events %v", producer.calls, time.Since(start), p.side.Code, p.events)
				}
			})
		})
	}
}
