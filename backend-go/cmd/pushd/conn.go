package main

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"time"

	"github.com/coder/websocket"
	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// connection is one admitted socket: a receive loop on the handler goroutine and three
// consumers that drain its bounded queues.
type connection struct {
	srv        *server
	ws         *websocket.Conn
	params     pushd.Params
	timelineV2 bool
	session    *pushd.Session

	mu        sync.Mutex
	closeCode int
	reason    string
	closing   bool
}

// closeFor records the first terminal cause and closes the socket with its code. It is
// safe from any goroutine; the receive loop then ends with the socket.
func (c *connection) closeFor(code int, reason string) {
	c.mu.Lock()
	if c.closing {
		c.mu.Unlock()
		return
	}
	c.closing, c.closeCode, c.reason = true, code, reason
	c.mu.Unlock()
	go c.srv.closeSocket(c.ws, code, "")
}

func (c *connection) isClosing() bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.closing
}

func (c *connection) terminal() (int, string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.closeCode, c.reason
}

// run serves an admitted socket until it ends and its queues drain. ctx is the process
// lifetime: consumers and port calls must not die with the HTTP request.
func (c *connection) run(ctx context.Context) {
	s := c.srv
	settings, err := c.loadSettings(ctx)
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		// The account is being deleted: nothing of this socket may be stored or delivered.
		// Python's settings reads do not check the marker; pushd refuses with a policy close
		// so listen does not count it as a pusher failure.
		s.m.sessions.WithLabelValues(pushd.SessionOutcome(pushd.ClosePolicy, false), reasonOwnerDeleting).Inc()
		s.closeSocket(c.ws, pushd.ClosePolicy, "Account deletion in progress")
		return
	}
	if err != nil {
		// Python lets the settings read raise after accept, so Starlette closes 1011.
		s.log.Error("pushd settings read failed", "error_type", errorType(err))
		s.m.sessions.WithLabelValues(pushd.SessionOutcome(pushd.CloseInternal, true), reasonApplication).Inc()
		s.closeSocket(c.ws, pushd.CloseInternal, "")
		return
	}
	if settings.PrivateCloudSync {
		s.m.unported.WithLabelValues("private_cloud_custody").Inc()
	}
	c.session = pushd.NewSession(c.params, uuid.NewString(), c.timelineV2, settings, s.m)
	defer c.session.Close()

	stop := make(chan struct{})
	work, cancelWork := context.WithCancel(ctx)
	defer cancelWork()
	var workers sync.WaitGroup
	for _, consume := range []func(context.Context, <-chan struct{}){c.transcripts, c.audio, c.speakers} {
		workers.Go(func() { consume(work, stop) })
	}

	c.receive(ctx)
	close(stop)
	code, reason := c.terminal()
	c.drain(&workers, cancelWork)
	failed := reason == reasonApplication || reason == reasonReceiveTimeout
	s.m.sessions.WithLabelValues(pushd.SessionOutcome(code, failed), reason).Inc()
}

func (c *connection) loadSettings(ctx context.Context) (pushd.Settings, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	return c.srv.sinks.settings.Settings(ctx, c.params.UID)
}

// receive reads frames until the peer leaves, a frame is invalid, or no frame arrives for
// receiveTimeout (a half-open upstream). Each frame is handled before the next is read, so
// a socket holds at most one unparsed frame plus its bounded queues.
func (c *connection) receive(ctx context.Context) {
	s := c.srv
	idle := time.AfterFunc(s.cfg.receiveTimeout, func() { c.closeFor(pushd.CloseInternal, reasonReceiveTimeout) })
	defer idle.Stop()
	for {
		kind, data, err := c.ws.Read(ctx)
		if err != nil {
			c.peerClosed(err)
			return
		}
		idle.Reset(s.cfg.receiveTimeout)
		if c.isClosing() {
			// Keep reading only to finish the close handshake; nothing after a terminal
			// cause is handled.
			continue
		}
		if kind != websocket.MessageBinary {
			s.m.frame(0, false)
			c.closeFor(pushd.CloseUnsupported, reasonProtocol)
			continue
		}
		f, err := pushd.ParseFrame(data)
		if err != nil {
			s.m.frame(0, false)
			s.log.Warn("pushd invalid frame", "error_type", errorType(err))
			c.closeFor(pushd.CloseUnsupported, reasonProtocol)
			continue
		}
		s.m.frame(f.Op, true)
		c.act(ctx, c.session.Handle(f, time.Now()))
	}
}

// peerClosed records the peer's close code, or 1006 when the transport just ended.
func (c *connection) peerClosed(err error) {
	code, reason := pushd.CloseAbnormal, reasonPeer
	switch status := websocket.CloseStatus(err); {
	case errors.Is(err, websocket.ErrMessageTooBig):
		// The library has already sent 1009 to the peer.
		code, reason = int(websocket.StatusMessageTooBig), reasonFrameTooLarge
	case status != -1:
		code = int(status)
	}
	c.mu.Lock()
	if !c.closing {
		c.closing, c.closeCode, c.reason = true, code, reason
	}
	c.mu.Unlock()
}

func (c *connection) act(ctx context.Context, a pushd.Action) {
	s := c.srv
	switch a.Kind {
	case pushd.ActNone, pushd.ActCustody:
	case pushd.ActReply:
		if !s.send(ctx, c.ws, a.Reply) {
			c.closeFor(pushd.CloseInternal, reasonApplication)
		}
	case pushd.ActFinalize:
		ws := c.ws
		reply := func(result []byte) {
			// The durable transition is authoritative; a reply after the socket closed is
			// dropped, never a finalization failure.
			if !s.send(ctx, ws, pushd.FinalizationResultFrame(result)) {
				s.log.Info("pushd finalization result undeliverable after source close")
			}
		}
		s.startFinalization(ctx, c.params.UID, c.params.ClientKind, a.Finalize, reply)
	}
}

// drain gives the consumers drainTimeout to empty their queues, then cancels in-flight
// calls and waits a last five seconds, as BG_DRAIN_TIMEOUT and drain_tasks do.
func (c *connection) drain(workers *sync.WaitGroup, cancel context.CancelFunc) {
	done := make(chan struct{})
	go func() { workers.Wait(); close(done) }()
	select {
	case <-done:
		return
	case <-time.After(c.srv.cfg.drainTimeout):
	}
	cancel()
	select {
	case <-done:
	case <-time.After(5 * time.Second):
		c.srv.log.Error("pushd consumers outlived the drain deadline")
	}
}

// errorType names an error's type for logs; error text can carry remote content.
func errorType(err error) string {
	return fmt.Sprintf("%T", err)
}
