package listen

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

var (
	// ErrBatchFenced means the producer or consent no longer authorizes persistence.
	ErrBatchFenced = errors.New("listen: batch producer fenced")
	// ErrOwnerDeleting is the durable account deletion refusal (Python 4005).
	ErrOwnerDeleting = errors.New("listen: owner deleting")
)

// BatchProducer binds one already admitted recording. Disconnect may run
// only after the original-frame barrier has succeeded for this producer.
type BatchProducer interface {
	Token(Session) string
	Claim(context.Context, Session) error
	Check(context.Context, Session, bool) error
	Disconnect(context.Context, Session, time.Time, bool) error
	Expire(context.Context, Session) error
}

// BatchFrame retains raw bytes and the paired evidence separately from
// decoded PCM. StartSample advances on decoded samples, never on arrival.
type BatchFrame struct {
	lep.Frame
	Sequence, StartSample uint64
	Received              time.Time
	VAD                   lep.VAD
}

// BatchSeal binds the durable high-water mark to one producer. Neither a
// previous socket's seal nor a prefix of the current socket can release it.
type BatchSeal struct {
	ProducerToken   string
	Frames, Samples uint64
}

// BatchSink owns the framed archive and the ordered pusher projection.
// Accept retains the original even on decode failure. Seal must verify both
// immutable generations, persist the audio bounds and projection debt, and
// return the exclusive original-frame watermark for this producer. It must
// not treat a successful socket send or a decoded PCM receipt as custody.
// Abort releases resources without publishing receipts or claiming drain.
type BatchSink interface {
	Accept(context.Context, Session, BatchFrame) error
	Control(context.Context, Session, []byte) error
	Seal(context.Context, Session) (BatchSeal, error)
	// Events lists verified receipts for the session's sole client writer, oldest
	// first. A receipt stays listed until Delivered confirms its send. An Accept,
	// Control or Seal error can follow a durable write, so it can leave receipts.
	Events(Session) [][]byte
	// Delivered retires the oldest listed receipt.
	Delivered(Session)
	Abort(Session)
}

// Batch is prepared per socket after verified authentication and policy.
// It owns no upstream listen socket. Opening is a durable lifecycle event.
type Batch struct {
	Producer BatchProducer
	Sink     BatchSink
	Audio    EdgeAudio
	Opening  []byte
}

type batchRun struct {
	Batch
	session               Session
	client                Socket
	wall                  clock.Clock
	claim                 []byte
	frames, samples       uint64
	stop                  chan struct{}
	wg                    sync.WaitGroup
	terminal, claimed     bool
	gone                  bool // The peer closed and can no longer receive.
	lastActivity, renewed time.Time
}

const readyBatch = `{"type":"service_status","status":"ready","mobile_standard_batch":false,"server_batch_only":true}`

// Run owns the client through close. Once Claim starts, even an ambiguous
// error must not fall through to a second (Python) producer.
func (b Batch) Run(ctx context.Context, wall clock.Clock, client Socket) {
	r := batchRun{Batch: b, client: client, wall: wall}
	defer func() {
		if r.stop != nil {
			close(r.stop)
		}
		client.Abort(r.session)
		r.wg.Wait()
	}()
	defer b.Sink.Abort(r.session)
	side := r.run(ctx)
	if r.claimed {
		side = r.expire(context.WithoutCancel(ctx), side)
	}
	client.End(r.session, side)
}

// An unsealed exit is never Disconnect. A timeout may hide a successful
// commit, so every attempt must re-read the token, owner and both leases.
// Stop as soon as the producer is fenced. A sustained outage must still
// leave the crash lease and handset WAL as the recovery authorities.
func (r *batchRun) expire(ctx context.Context, side rules.Side) rules.Side {
	for _, budget := range [...]time.Duration{3 * time.Second, 6 * time.Second} {
		call, cancel := context.WithTimeout(ctx, budget)
		err := r.Producer.Expire(call, r.session)
		cancel()
		switch {
		case err == nil, errors.Is(err, ErrBatchFenced):
			return side
		case errors.Is(err, ErrOwnerDeleting):
			return batchFailure(err)
		}
	}
	if side.Code == 4005 || side.Code == 1008 {
		return side
	}
	return retryBatch()
}

func (r *batchRun) run(ctx context.Context) rules.Side {
	if r.Audio.Decoder == nil || r.Audio.Rate != lep.RateWide || len(r.Opening) == 0 {
		return retryBatch()
	}
	claim, cancel := context.WithTimeout(ctx, 5*time.Second)
	err := r.Producer.Claim(claim, r.session)
	cancel()
	if err != nil {
		return batchFailure(err)
	}
	r.claimed = true
	r.lastActivity = r.wall.Now()
	r.renewed = r.lastActivity
	for _, data := range [][]byte{r.Opening, []byte(readyBatch), []byte("ping")} {
		if err := r.client.Send(r.session, Message{Text: true, Data: data}); err != nil {
			return r.finish(ctx, retryBatch())
		}
	}
	input := make(chan incoming)
	stop := make(chan struct{})
	r.stop = stop
	r.wg.Go(func() { read(r.session, r.wall, r.client, input, stop) })
	return r.pump(ctx, input)
}

func (r *batchRun) pump(ctx context.Context, input <-chan incoming) rules.Side {
	tick := r.wall.After(10 * time.Second)
	checked := r.renewed
	recheck := r.wall.After(20 * time.Second)
	for ctx.Err() == nil {
		now := r.wall.Now()
		if now.Sub(checked) >= 20*time.Second {
			if err := r.fence(context.WithoutCancel(ctx), now); err != nil {
				return batchFailure(err)
			}
			checked = now
			recheck = r.wall.After(20 * time.Second)
		}
		select {
		case <-ctx.Done():
		case <-recheck:
			continue
		case <-tick:
			if r.wall.Now().Sub(r.lastActivity) > 90*time.Second {
				return r.finish(ctx, rules.Side{Act: rules.ActClose, Code: 1001})
			}
			if err := r.client.Send(r.session, Message{Text: true, Data: []byte("ping")}); err != nil {
				return r.finish(ctx, retryBatch())
			}
			tick = r.wall.After(10 * time.Second)
		case msg := <-input:
			if side, done := r.receive(ctx, msg); done {
				return side
			}
		}
	}
	return r.finish(ctx, rules.Side{Act: rules.ActClose, Code: 1012, Reason: "server restart"})
}

func (r *batchRun) receive(ctx context.Context, msg incoming) (rules.Side, bool) {
	if msg.peer != nil {
		r.gone = true
		side := rules.PlanClose(rules.Event{Cause: rules.CauseClientClosed, Peer: *msg.peer}).Client
		return r.finish(ctx, side), true
	}
	if !msg.Text && len(msg.Data) > lep.MaxFrameBytes {
		return r.finish(ctx, rules.Side{Act: rules.ActClose, Code: 1009, Reason: "frame too large"}), true
	}
	if err := r.accept(ctx, msg); err != nil {
		return r.fail(context.WithoutCancel(ctx), err), true
	}
	if err := r.publish(context.WithoutCancel(ctx)); err != nil {
		if errors.Is(err, ErrOwnerDeleting) {
			return batchFailure(err), true
		}
		return r.finish(ctx, retryBatch()), true
	}
	return rules.Side{}, false
}

func (r *batchRun) fence(ctx context.Context, now time.Time) error {
	call, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	renew := now.Sub(r.renewed) >= 120*time.Second
	if err := r.Producer.Check(call, r.session, renew); err != nil {
		return err
	}
	if renew {
		r.renewed = now
	}
	return nil
}

func (r *batchRun) accept(ctx context.Context, msg incoming) error {
	r.lastActivity = msg.at
	// Drain cancellation must not discard a frame already read.
	call, cancel := context.WithTimeout(context.WithoutCancel(ctx), 20*time.Second)
	defer cancel()
	if msg.Text {
		if rules.IsCaptureClaim(msg.Data) {
			r.claim = msg.Data
			return nil
		}
		var control struct {
			Type   string `json:"type"`
			Reason string `json:"reason"`
		}
		if json.Unmarshal(msg.Data, &control) == nil && control.Type == "finalization_reason" {
			switch control.Reason {
			case "user_stop", "finish_and_continue", "meeting_started", "meeting_ended", "max_duration_rotation":
				r.terminal = true
			}
		}
		return r.Sink.Control(call, r.session, msg.Data)
	}
	original := lep.Frame{RecvUnixNano: msg.at.UnixNano(), Raw: msg.Data, Claim: r.claim}
	frame := BatchFrame{Sequence: r.frames, StartSample: r.samples, Frame: original, Received: msg.at}
	r.claim = nil
	if len(frame.Raw) > lep.MaxTinyBytes {
		pcm, err := r.Audio.Decoder.Decode(nil, frame.Raw)
		if err == nil {
			frame.PCM = pcm
		}
	}
	if r.Audio.VAD != nil && len(frame.PCM) > 0 {
		first, probs, err := r.Audio.VAD.Append(nil, frame.PCM)
		if err != nil {
			r.Audio.VAD = nil
		} else {
			frame.VAD = lep.VAD{FirstWindowSample: first, Probs: probs}
		}
	}
	if err := r.Sink.Accept(call, r.session, frame); err != nil {
		return err
	}
	r.frames++
	r.samples += uint64(len(frame.PCM) / 2)
	return nil
}

// A receipt lets the phone release its copy, and account deletion can start
// after the sink queued it. Check the owner again before every send. Any check
// failure leaves the receipt unsent, because deletion cannot be ruled out.
func (r *batchRun) publish(ctx context.Context) error {
	for _, event := range r.Sink.Events(r.session) {
		check, cancel := context.WithTimeout(ctx, 4*time.Second)
		err := r.Producer.Check(check, r.session, false)
		cancel()
		if err != nil {
			return err
		}
		if err := r.client.Send(r.session, Message{Text: true, Data: event}); err != nil {
			return err
		}
		r.Sink.Delivered(r.session)
	}
	return nil
}

// Audio stored before the failure still gets its receipt while the peer is
// connected and the owner check passes.
func (r *batchRun) fail(ctx context.Context, err error) rules.Side {
	if !r.gone && !errors.Is(err, ErrOwnerDeleting) {
		if held := r.publish(ctx); errors.Is(held, ErrOwnerDeleting) {
			err = held
		}
	}
	return batchFailure(err)
}

func (r *batchRun) finish(ctx context.Context, side rules.Side) rules.Side {
	dropped := r.wall.Now()
	tail, cancel := context.WithTimeout(context.WithoutCancel(ctx), 24*time.Second)
	defer cancel()
	if err := r.fence(tail, dropped); err != nil {
		return batchFailure(err)
	}
	through, err := r.Sink.Seal(tail, r.session)
	if err != nil {
		return r.fail(tail, err)
	}
	if through.ProducerToken == "" || through.ProducerToken != r.Producer.Token(r.session) || through.Frames != r.frames || through.Samples != r.samples {
		return retryBatch()
	}
	// A peer that already closed cannot receive a final event. Its WAL remains
	// recoverable. Any close this server starts can still send a verified tail.
	if !r.gone {
		if err := r.publish(tail); errors.Is(err, ErrOwnerDeleting) {
			return batchFailure(err)
		}
	}
	if err := r.Producer.Disconnect(tail, r.session, dropped, r.terminal); err != nil {
		return batchFailure(err)
	}
	r.claimed = false
	return side
}

func retryBatch() rules.Side {
	return rules.Side{Act: rules.ActClose, Code: 1013, Reason: "retry later"}
}
func batchFailure(err error) rules.Side {
	if errors.Is(err, ErrOwnerDeleting) {
		return rules.Side{Act: rules.ActClose, Code: 4005, Reason: "Account deletion in progress"}
	}
	if errors.Is(err, ErrBatchFenced) {
		return rules.Side{Act: rules.ActClose, Code: 1008, Reason: "Recording unavailable"}
	}
	return retryBatch()
}
