// Package listenws adapts WebSocket data and close frames to the listen stream.
package listenws

import (
	"errors"
	"io"
	"math"
	"net"
	"strconv"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

const (
	// MessageLimit matches uvicorn's default maximum message length.
	MessageLimit = 16 << 20
	writeTimeout = 2 * time.Second
)

// Socket owns one WebSocket and performs bounded writes.
type Socket struct {
	conn       *websocket.Conn
	wall       clock.Clock
	stop       chan struct{}
	done       chan struct{}
	pending    atomic.Uint64
	peerClosed atomic.Bool
	closeError func()
}

// New sets up a WebSocket whose close frames are relayed by the listen pump.
func New(conn *websocket.Conn, wall clock.Clock, closeError func()) *Socket {
	conn.SetReadLimit(MessageLimit)
	s := &Socket{conn: conn, wall: wall, closeError: closeError, stop: make(chan struct{}), done: make(chan struct{})}
	conn.SetCloseHandler(func(int, string) error {
		s.peerClosed.Store(true)
		return nil
	})
	conn.SetPongHandler(func(data string) error {
		if id := s.pending.Load(); id != 0 && data == strconv.FormatUint(id, 10) {
			s.pending.CompareAndSwap(id, 0)
		}
		return nil
	})
	go s.heartbeat()
	return s
}

// Each leg terminates its own control frames. Match uvicorn's 20s ping
// interval and 20s pong timeout even when no application messages arrive.
func (s *Socket) heartbeat() {
	defer close(s.done)
	for id := uint64(1); ; id++ {
		select {
		case <-s.stop:
			return
		case <-s.wall.After(20 * time.Second):
		}
		// After a close the reader exits. Leave the socket open for the relay's
		// acknowledgment, even if a pong was outstanding during the final flush.
		if s.peerClosed.Load() {
			return
		}
		if !s.beginPing(id) {
			return
		}
		err := s.conn.WriteControl(websocket.PingMessage, []byte(strconv.FormatUint(id, 10)), s.wall.Now().Add(writeTimeout))
		if err != nil {
			if !errors.Is(err, websocket.ErrCloseSent) {
				s.drop()
			}
			return
		}
	}
}

// beginPing runs after the heartbeat's initial close check.
func (s *Socket) beginPing(id uint64) bool {
	if s.pending.CompareAndSwap(0, id) {
		return true
	}
	// The reader may have received a close while we checked for a missed pong.
	if !s.peerClosed.Load() {
		s.drop()
	}
	return false
}

// Receive returns one message or the peer's close details.
func (s *Socket) Receive(_ listen.Session) (listen.Message, *rules.Peer) {
	kind, reader, err := s.conn.NextReader()
	if err != nil {
		return listen.Message{}, parseClose(err)
	}
	// The read limit counts wire bytes, so also bound a compressed message once inflated.
	data, err := io.ReadAll(io.LimitReader(reader, MessageLimit+1))
	if err == nil && len(data) > MessageLimit {
		closing := websocket.FormatCloseMessage(websocket.CloseMessageTooBig, "")
		if writeErr := s.conn.WriteControl(websocket.CloseMessage, closing, s.wall.Now().Add(writeTimeout)); writeErr != nil {
			err = writeErr
		} else {
			err = websocket.ErrReadLimit
		}
	}
	if err != nil {
		return listen.Message{}, parseClose(err)
	}
	return listen.Message{Text: kind == websocket.TextMessage, Data: data}, nil
}

func parseClose(err error) *rules.Peer {
	closeErr, ok := errors.AsType[*websocket.CloseError](err)
	if !ok || closeErr.Code == websocket.CloseAbnormalClosure || closeErr.Code < 0 || closeErr.Code > math.MaxUint16 {
		return &rules.Peer{Ending: rules.EndedDropped}
	}
	if closeErr.Code == websocket.CloseNoStatusReceived {
		return &rules.Peer{Ending: rules.EndedEmpty}
	}
	return &rules.Peer{Ending: rules.EndedWithCode, Code: uint16(closeErr.Code), Reason: closeErr.Text}
}

// Send commits one data message in order.
func (s *Socket) Send(_ listen.Session, msg listen.Message) error {
	if err := s.conn.SetWriteDeadline(s.wall.Now().Add(writeTimeout)); err != nil {
		return err
	}
	kind := websocket.BinaryMessage
	if msg.Text {
		kind = websocket.TextMessage
	}
	return s.conn.WriteMessage(kind, msg.Data)
}

// End sends a close exactly when the protocol requests one.
func (s *Socket) End(_ listen.Session, side rules.Side) {
	var payload []byte
	switch side.Act {
	case rules.ActClose:
		payload = websocket.FormatCloseMessage(int(side.Code), side.Reason)
	case rules.ActCloseEmpty:
	case rules.ActNone, rules.ActDrop, rules.ActRefuse:
		return
	}
	err := s.conn.WriteControl(websocket.CloseMessage, payload, s.wall.Now().Add(writeTimeout))
	s.recordCloseWrite(err)
}

func (s *Socket) recordCloseWrite(err error) {
	// The initiating peer may disconnect before reading the framing acknowledgment.
	if s.peerClosed.Load() && (errors.Is(err, syscall.EPIPE) || errors.Is(err, syscall.ECONNRESET)) {
		return
	}
	if err != nil &&
		!errors.Is(err, websocket.ErrCloseSent) && !errors.Is(err, net.ErrClosed) {
		s.closeError()
	}
}

// Abort releases the connection, interrupting any reader.
func (s *Socket) Abort(_ listen.Session) {
	close(s.stop)
	s.drop()
	<-s.done
}

func (s *Socket) drop() {
	if err := s.conn.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
		s.closeError()
	}
}
