package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"math"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"
	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// connection is one admitted socket: a receive loop on the handler goroutine and three
// consumers that drain its bounded queues.
type connection struct {
	started    time.Time
	seen       string
	srv        *server
	ws         *websocket.Conn
	params     pushd.Params
	timelineV2 bool
	protocol   *pushd.CloseState
	session    *pushd.Session
	// custody is the socket's producer-token custody, nil unless the owner has private cloud
	// sync and every custody port is present.
	custody   *custodySession
	custodyMu sync.Mutex
	closeScan *time.Timer
	scanDone  chan struct{}
	mirror    *custodyMirror

	mu             sync.Mutex
	closeCode      int
	reason         string
	closing        bool
	restart, ended atomic.Bool
}

// closeFor records the first terminal cause and closes the socket with its code. It is
// safe from any goroutine; the receive loop then ends with the socket.
func (c *connection) closeFor(code int, reason string) {
	if c.recordClose(code, reason) {
		go c.srv.closeSocket(c.ws, code, "")
	}
}

func (c *connection) recordClose(code int, reason string) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.closing {
		return false
	}
	c.closing, c.closeCode, c.reason = true, code, reason
	return true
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
		c.finishSession(pushd.SessionOutcome(pushd.ClosePolicy, false), reasonOwnerDeleting)
		s.closeSocket(c.ws, pushd.ClosePolicy, "Account deletion in progress")
		return
	}
	if err != nil {
		// Python lets the settings read raise after accept, so Starlette closes 1011.
		s.log.Error("pushd settings read failed", "error_type", errorType(err))
		c.finishSession(pushd.SessionOutcome(pushd.CloseInternal, true), reasonApplication)
		s.closeSocket(c.ws, pushd.CloseInternal, "")
		return
	}
	if c.mirror != nil {
		if !settings.PrivateCloudSync {
			s.closeSocket(c.ws, pushd.ClosePolicy, "")
			return
		}
		// No sink workers, producer tokens, replies or storage adapters on this route.
		c.session = pushd.NewSession(c.params, "", c.timelineV2, pushd.Settings{PrivateCloudSync: true}, s.m)
		defer c.session.Close()
		c.receive(ctx)
		code, reason := c.terminal()
		if reason == reasonPeer && code == int(websocket.StatusNormalClosure) && c.mirror.cut() == nil {
			m := c.mirror
			s.log.Info("custody mirror", "event", "custody_mirror", "mirror_id", m.id,
				"windows", m.windows, "samples", m.samples, "digest", m.digest())
		} else {
			s.log.Warn("custody mirror incomplete", "event", "custody_mirror_drop", "mirror_id", c.mirror.id)
		}
		return
	}
	if settings.PrivateCloudSync {
		c.custody = c.openCustody(settings)
	}
	c.session = pushd.NewSession(c.params, uuid.NewString(), c.timelineV2, settings, s.m)
	defer c.session.Close()

	s.m.pythonActive.Inc()
	defer s.m.pythonActive.Dec()
	stop := make(chan struct{})
	work, cancelWork := context.WithCancel(ctx)
	defer cancelWork()
	var workers sync.WaitGroup
	for _, consume := range []func(context.Context, <-chan struct{}){c.transcripts, c.audio, c.speakers} {
		workers.Go(func() { consume(work, stop) })
	}

	c.receive(ctx)
	c.session.FlushAudio()
	close(stop)
	pending := c.finishCustody(ctx)
	code, reason := c.terminal()
	done := s.m.observeWork("drain")
	c.drain(&workers, cancelWork)
	done()
	if pending == reasonProtocol {
		s.closeSocket(c.ws, code, "")
	}
	failed := reason == reasonApplication || reason == reasonReceiveTimeout
	c.finishSession(pushd.SessionOutcome(code, failed), reason)
}

func (c *connection) finishCustody(ctx context.Context) string {
	_, pending := c.terminal()

	if c.custody != nil {
		c.custodyMu.Lock()
		defer c.custodyMu.Unlock()
		if c.closeScan != nil {
			c.closeScan.Stop()
		}
		if done := c.scanDone; done != nil {
			c.custodyMu.Unlock()
			<-done
			c.custodyMu.Lock()
		}
		c.custody.tail(ctx)
		if pending == reasonProtocol && c.custody.unresolved {
			// Only the pending protocol close is still unsent when the tail fails.
			c.mu.Lock()
			c.reason, c.closeCode = reasonCustody, pushd.CloseInternal
			c.mu.Unlock()
		}
		c.holdPrepared(ctx)
		c.srv.drains.handoff(ctx, c.custody)
	}
	return pending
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
	defer c.ended.Store(true)
	s := c.srv
	idle := time.AfterFunc(s.cfg.receiveTimeout, func() { c.closeFor(pushd.CloseInternal, reasonReceiveTimeout) })
	defer idle.Stop()
	for {
		kind, data, ok := c.readMessage(ctx)
		if !ok {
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
			c.closeFor(pushd.CloseInternal, reasonApplication)
			continue
		}
		f, err := pushd.ParseFrame(data)
		c.observeFrame(f.Op)
		if err != nil {
			s.m.frame(0, false)
			if errors.Is(err, pushd.ErrUnhashablePhase) {
				c.closeFor(pushd.CloseInternal, reasonApplication)
				continue
			}
			s.log.Warn("pushd invalid frame", "error_type", errorType(err))
			// A protocol error drains queued work before sending 1003.
			if c.mirror != nil {
				c.closeFor(pushd.CloseUnsupported, reasonProtocol)
				continue
			}
			c.recordClose(pushd.CloseUnsupported, reasonProtocol)
			return
		}
		s.m.frame(f.Op, true)
		if !c.dispatch(ctx, f) {
			c.recordClose(pushd.CloseUnsupported, reasonProtocol)
			return
		}
		if c.restart.Load() {
			c.closeFor(pushd.CloseServiceRestart, reasonShutdown)
		}
	}
}

func (c *connection) readMessage(ctx context.Context) (websocket.MessageType, []byte, bool) {
	s := c.srv
	kind, reader, err := c.ws.Reader(ctx)
	if err != nil {
		c.peerClosed(err)
		return 0, nil, false
	}
	// Stop at the first excess byte, before the library sends its own diagnostic reason.
	data, err := io.ReadAll(io.LimitReader(reader, min(s.cfg.maxFrameBytes, math.MaxInt64-1)+1))
	if int64(len(data)) > s.cfg.maxFrameBytes {
		c.peerClosed(websocket.ErrMessageTooBig)
		s.closeSocket(c.ws, int(websocket.StatusMessageTooBig), "")
		return 0, nil, false
	}
	if err != nil {
		c.peerClosed(err)
		return 0, nil, false
	}
	return kind, data, true
}

// dispatch reports whether the frame obeyed the negotiated protocol.
func (c *connection) dispatch(ctx context.Context, f pushd.Frame) bool {
	if c.custody != nil {
		c.custodyMu.Lock()
		defer c.custodyMu.Unlock()
		if f.Op == pushd.OpProcess || f.Op == pushd.OpConversationID {
			defer c.scheduleScan(ctx)
		}
	}
	if c.protocol != nil && f.Op == pushd.OpAudio && !c.protocol.Audio(c.session.ConversationID(), len(f.Audio.PCM)) {
		return false
	}
	if c.protocol != nil && c.custody != nil && f.Process.CloseOnly {
		c.control(ctx, f.Process)
		return true
	}
	if c.mirror != nil && (f.Op == pushd.OpTranscript || f.Op == pushd.OpSpeakerSample) {
		return true
	}
	a := c.session.Handle(f, time.Now())
	if a.OverlapBytes > 0 && c.mirror == nil && (c.custody == nil || c.custody.buffer.Conflicts(f.Audio, a.OverlapBytes)) {
		c.srv.m.replayConflicts.Inc()
	}
	if a.Kind == pushd.ActCustody && c.custody != nil {
		err := c.custody.audio(ctx, a.Run)
		if errors.Is(err, errUnaligned) {
			return false
		}
		c.custodyFailed(err)
		return true
	}
	c.act(ctx, a)
	return true
}

// peerClosed records the peer's close code, or 1006 when the transport just ended.
func (c *connection) peerClosed(err error) {
	code, reason := pushd.CloseAbnormal, reasonPeer
	switch status := websocket.CloseStatus(err); {
	case errors.Is(err, websocket.ErrMessageTooBig):
		code, reason = int(websocket.StatusMessageTooBig), reasonFrameTooLarge
	case status != -1:
		code = int(status)
	}
	c.recordClose(code, reason)
}

func (c *connection) act(ctx context.Context, a pushd.Action) {
	s := c.srv
	if c.mirror != nil {
		if err := c.mirror.accept(a); err != nil {
			c.closeFor(pushd.CloseInternal, reasonCustody)
		}
		return
	}
	switch a.Kind {
	case pushd.ActNone, pushd.ActCustody:
	case pushd.ActConversation:
		if c.custody != nil {
			if !c.custodyFailed(c.custody.switchConversation(ctx, a.Switch)) && c.protocol == nil && a.Switch.From != a.Switch.To {
				// A legacy 103 back to this recording supersedes its rollover.
				// A negotiated terminal boundary, in contrast, rejects further audio.
				c.custody.removeClose(a.Switch.To)
			}
		}
	case pushd.ActProcessClose:
		s.m.recordFinalizationRequest(a.Close)
		// The close notice commits the open window and marks the conversation's producer
		// release before any legacy reply, as pusher.py's 104 branch does; a failed commit
		// closes the socket without a reply.
		if c.custody != nil && c.custodyFailed(c.custody.processClose(ctx, a.Close.ConversationID)) {
			return
		}
		if a.Reply != nil && !s.send(ctx, c.ws, c.legacyReply(ctx, a)) {
			c.closeFor(pushd.CloseInternal, reasonApplication)
		}
	case pushd.ActReply:
		if !s.send(ctx, c.ws, a.Reply) {
			c.closeFor(pushd.CloseInternal, reasonApplication)
		}
	}
}

func (c *connection) legacyReply(ctx context.Context, a pushd.Action) []byte {
	jobs := c.srv.sinks.jobs
	p := a.Close
	if jobs == nil || p.FinalizationJobID == "" || p.DispatchGeneration == nil {
		return a.Reply
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	status, err := jobs.FinalizationStatus(ctx, c.params.UID, p)
	if err != nil {
		return a.Reply
	}
	return pushd.FinalizationReply(p, status)
}

// openCustody builds the socket's custody session, or counts the session as unported when
// this binary lacks a custody port: a serving binary is refused at startup in that case.
func (c *connection) openCustody(settings pushd.Settings) *custodySession {
	s := c.srv
	if !s.sinks.custody.complete() {
		s.m.unported.WithLabelValues("private_cloud_custody").Inc()
		return nil
	}
	framed := c.timelineV2 && c.params.SampleRate == 16000 && s.cfg.adapters.framedPack(c.params.UID)
	buffer := s.sinks.custody.windows(c.params.SampleRate, newCustodyRoot(), c.timelineV2, framed)
	custody := newCustodySession(c.params.UID, settings.Encrypted, s.sinks.custody, buffer, s.m, s.log)
	custody.drains = s.drains
	custody.pcm = &s.pcm
	custody.speaker = s.sinks.speaker
	custody.closing = c.isClosing
	if c.params.AudioCustody != nil {
		ws := c.ws
		custody.ack = func(ctx context.Context, r pushd.Receipt) error {
			frame, err := pushd.AudioCustodyAckFrame(r)
			if err != nil {
				return err
			}
			if !s.send(ctx, ws, frame) {
				return errCustodyAck
			}
			return nil
		}
	}
	return custody
}

// custodyFailed closes the socket 1011 on a custody error and reports whether it did.
func (c *connection) custodyFailed(err error) bool {
	if err == nil {
		return false
	}
	reason := reasonCustody
	if errors.Is(err, errCustodyAck) {
		reason = reasonApplication
	}
	c.closeFor(pushd.CloseInternal, reason)
	return true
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
