// Package listenws adapts WebSocket data and close frames to the listen stream.
package listenws

import (
	"errors"
	"math"
	"net"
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
	observe    func(listen.Message, *rules.Peer)
	closeError func()
}

// New sets up a WebSocket whose close frames are relayed by the listen pump.
func New(conn *websocket.Conn, wall clock.Clock, observe func(listen.Message, *rules.Peer), closeError func()) *Socket {
	conn.SetReadLimit(MessageLimit)
	conn.SetCloseHandler(func(int, string) error { return nil })
	return &Socket{conn: conn, wall: wall, observe: observe, closeError: closeError}
}

// Receive returns one message or the peer's close details.
func (s *Socket) Receive(_ listen.Session) (listen.Message, *rules.Peer) {
	kind, data, err := s.conn.ReadMessage()
	var msg listen.Message
	var peer *rules.Peer
	if err == nil {
		msg = listen.Message{Text: kind == websocket.TextMessage, Data: data}
	} else {
		peer = parseClose(err)
	}
	if s.observe != nil {
		s.observe(msg, peer)
	}
	return msg, peer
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
	if err := s.conn.WriteControl(websocket.CloseMessage, payload, s.wall.Now().Add(writeTimeout)); err != nil &&
		!errors.Is(err, websocket.ErrCloseSent) && !errors.Is(err, net.ErrClosed) {
		s.closeError()
	}
}

// Abort releases the connection, interrupting any reader.
func (s *Socket) Abort(_ listen.Session) {
	if err := s.conn.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
		s.closeError()
	}
}
