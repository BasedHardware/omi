package listen

import (
	"context"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

// Session scopes ports to the lifetime of one pair of sockets.
type Session struct{}

// Message is one data message from a WebSocket.
type Message struct {
	Text bool
	Data []byte
}

// Socket is one half of the relay. Abort unblocks a pending Receive.
type Socket interface {
	Receive(Session) (Message, *rules.Peer)
	Send(Session, Message) error
	End(Session, rules.Side)
	Abort(Session)
}

// Decoder owns the decoding state for one client.
type Decoder interface {
	Decode(dst, raw []byte) ([]byte, error)
}

// Detector scores decoded PCM on the session's window grid.
type Detector interface {
	Append(dst []float32, pcm []byte) (uint64, []float32, error)
}

// EdgeAudio supplies the audio adapters for edge mode.
type EdgeAudio struct {
	Rate    int
	Decoder Decoder
	VAD     Detector
}

type incoming struct {
	Message
	peer *rules.Peer
	at   time.Time
}

// Relay copies messages or encodes LEP1 until either peer closes or drain is cancelled.
func Relay(drain context.Context, wall clock.Clock, client, upstream Socket, audio *EdgeAudio, refuseControl func()) {
	session := Session{}
	stop := make(chan struct{})
	var readers sync.WaitGroup
	fromClient, fromUpstream := make(chan incoming), make(chan incoming)
	readers.Go(func() { read(session, wall, client, fromClient, stop) })
	readers.Go(func() { read(session, wall, upstream, fromUpstream, stop) })
	defer func() {
		close(stop)
		client.Abort(session)
		upstream.Abort(session)
		readers.Wait()
	}()

	p := pump{session: session, client: client, upstream: upstream, refuseControl: refuseControl}
	if audio != nil {
		rate := uint32(lep.RateWide)
		if audio.Rate == lep.RateNarrow {
			rate = lep.RateNarrow
		}
		p.audio = &edgeAudio{
			EdgeAudio: *audio,
			policy:    rules.NewCoalescer(audio.Rate),
			batch:     lep.Batch{Rate: rate},
		}
	}
	event := p.run(drain, wall, fromClient, fromUpstream)
	plan := rules.PlanClose(event)
	if plan.FlushFirst && p.audio != nil {
		upstreamClosed := event.Cause == rules.CauseUpstreamClosed
		if upstreamClosed && drain.Err() == nil {
			// Take only the reader's ready handoff. Never wait for another frame.
			select {
			case msg := <-fromClient:
				p.fromClient(msg)
			default:
			}
		}
		err := p.audio.flush(p.session, p.upstream, p.audio.policy.Close(wall.Now()))
		// A failed tail write must not replace Python's close with an edge fault.
		if err != nil && !upstreamClosed {
			plan = rules.PlanClose(rules.Event{Cause: rules.CauseEdgeFault})
		}
	}
	client.End(session, plan.Client)
	upstream.End(session, plan.Upstream)
	// Python's echo is independent of the client RTT. Let the existing reader
	// receive the client's echo before Abort tears down the TCP connection.
	if event.Cause == rules.CauseUpstreamClosed && plan.Client.Code == rules.CodeServiceRestart {
		waitRestartAck(drain, wall, fromClient)
	}
}

func waitRestartAck(drain context.Context, wall clock.Clock, fromClient <-chan incoming) {
	timeout := wall.After(2 * time.Second)
	for {
		select {
		case <-drain.Done():
			return
		case <-timeout:
			return
		case msg := <-fromClient:
			// An in-flight data frame can precede the echo. Python has already
			// closed, so don't write to it again or restart the timeout.
			if msg.peer != nil {
				return
			}
		}
	}
}

func read(session Session, wall clock.Clock, src Socket, out chan<- incoming, stop <-chan struct{}) {
	for {
		msg, peer := src.Receive(session)
		select {
		case out <- incoming{Message: msg, peer: peer, at: wall.Now()}:
		case <-stop:
			return
		}
		if peer != nil {
			return
		}
	}
}

type pump struct {
	session          Session
	client, upstream Socket
	audio            *edgeAudio
	refuseControl    func()
}

func (p *pump) run(drain context.Context, wall clock.Clock, fromClient, fromUpstream <-chan incoming) rules.Event {
	var deadline time.Time
	var timer <-chan time.Time
	// A write can outlast drain cancellation. Check before selecting
	// again so another ready reader cannot delay the final flush.
	for drain.Err() == nil {
		if p.audio != nil {
			next, pending := p.audio.policy.Deadline()
			switch {
			case !pending:
				deadline, timer = time.Time{}, nil
			case next != deadline:
				deadline, timer = next, wall.After(max(0, next.Sub(wall.Now())))
			}
		}
		select {
		case <-drain.Done():
			continue
		case tick := <-timer:
			deadline = time.Time{}
			if p.audio.flush(p.session, p.upstream, p.audio.policy.Tick(tick)) != nil {
				return rules.Event{Cause: rules.CauseEdgeFault}
			}
		case msg := <-fromClient:
			if event := p.fromClient(msg); event != nil {
				return *event
			}
		case msg := <-fromUpstream:
			if msg.peer != nil {
				return rules.Event{Cause: rules.CauseUpstreamClosed, Peer: *msg.peer}
			}
			if p.fromUpstream(msg) != nil {
				return rules.Event{Cause: rules.CauseEdgeFault}
			}
		}
	}
	return rules.Event{Cause: rules.CauseDrain}
}

func (p *pump) fromClient(msg incoming) *rules.Event {
	if msg.peer != nil {
		return &rules.Event{Cause: rules.CauseClientClosed, Peer: *msg.peer}
	}
	if p.audio != nil && !msg.Text && len(msg.Data) > rules.MaxFrameBytes {
		return &rules.Event{Cause: rules.CauseFrameTooLarge}
	}
	var err error
	if p.audio != nil {
		err = p.audio.receive(p.session, p.upstream, msg)
	} else {
		err = p.upstream.Send(p.session, msg.Message)
	}
	if err != nil {
		return &rules.Event{Cause: rules.CauseEdgeFault}
	}
	return nil
}

func (p *pump) fromUpstream(msg incoming) error {
	if msg.Text {
		kind, control, err := lep.ParseUpstream(msg.Data)
		if kind == lep.UpstreamControl {
			if err != nil {
				p.refuseControl()
			} else if p.audio != nil {
				return p.audio.control(p.session, p.upstream, control, msg.at)
			}
			return nil
		}
	}
	return p.client.Send(p.session, msg.Message)
}
