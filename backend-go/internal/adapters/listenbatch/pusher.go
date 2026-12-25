package listenbatch

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"log/slog"
	"math"
	"net/http"
	"net/url"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// One ordered mono projection per socket. Never expose a pusher PCM
// acknowledgment to a phone. Rebuild debt survives any transport failure.
type pusher struct {
	wall clock.Clock
	ws   *websocket.Conn
	done chan struct{}
}

// A known peer close (including 1012) precedes the next write. Reopen
// and bind a fresh timeline. Never replay an ambiguous PCM write.
func (p *pusher) connected() bool {
	if p.ws == nil {
		return false
	}
	select {
	case <-p.done:
		p.close()
		return false
	default:
		return true
	}
}

func (p *pusher) connect(ctx context.Context, svc *Service, b Binding) error {
	endpoint := svc.Pusher
	endpoint.RawQuery = url.Values{"uid": {b.Owner}, "sample_rate": {"16000"}, "client_kind": {"mobile_" + b.Policy.Platform}, "audio_timeline": {"2"}}.Encode()
	headers := http.Header{}
	if svc.Secret != "" {
		headers.Set("X-Pusher-Secret", svc.Secret)
	}
	dialer := websocket.Dialer{HandshakeTimeout: 2 * time.Second}
	ws, resp, err := dialer.DialContext(ctx, endpoint.String(), headers)
	if resp != nil {
		observeClose(resp.Body.Close())
	}
	if err != nil {
		return errCustody
	}
	ws.SetReadLimit(64 << 10)
	if err = timelineAck(ctx, ws); err != nil {
		observeClose(ws.Close())
		return err
	}
	p.ws = ws
	p.wall = svc.Clock
	p.done = make(chan struct{})
	go func() {
		defer close(p.done)
		for {
			if _, _, readErr := ws.ReadMessage(); readErr != nil {
				return
			}
		}
	}()
	return nil
}

func (p *pusher) bind(ctx context.Context, b Binding) error {
	return p.write(ctx, append(binary.LittleEndian.AppendUint32(nil, uint32(pushd.OpConversationID)), b.Conversation...))
}

func deadline(ctx context.Context) time.Time {
	at, _ := ctx.Deadline()
	return at
}

func timelineAck(ctx context.Context, ws *websocket.Conn) error {
	if err := ws.SetReadDeadline(deadline(ctx)); err != nil {
		return errCustody
	}
	typ, msg, err := ws.ReadMessage()
	if err != nil || typ != websocket.BinaryMessage || len(msg) < 4 || binary.LittleEndian.Uint32(msg) != uint32(pushd.OpAudioTimelineAck) {
		return errCustody
	}
	var ack struct {
		Type    string `json:"type"`
		Version int    `json:"version"`
	}
	if json.Unmarshal(msg[4:], &ack) != nil || ack.Type != "audio_timeline_ack" || ack.Version != 2 {
		return errCustody
	}
	return ws.SetReadDeadline(time.Time{})
}

func (p *pusher) write(ctx context.Context, msg []byte) error {
	select {
	case <-p.done:
		return errCustody
	default:
	}
	if ctx.Err() != nil || p.ws.SetWriteDeadline(deadline(ctx)) != nil || p.ws.WriteMessage(websocket.BinaryMessage, msg) != nil {
		return errCustody
	}
	return nil
}

func (p *pusher) forward(ctx context.Context, start float64, pcm []byte) error {
	msg := binary.LittleEndian.AppendUint32(make([]byte, 0, len(pcm)+12), uint32(pushd.OpAudio))
	msg = binary.LittleEndian.AppendUint64(msg, math.Float64bits(start))
	return p.write(ctx, append(msg, pcm...))
}

func (p *pusher) close() {
	if p.ws == nil {
		return
	}
	observeClose(p.ws.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(websocket.CloseNormalClosure, ""), p.wall.Now().Add(time.Second)))
	observeClose(p.ws.Close())
	<-p.done
	p.ws = nil
}

func observeClose(err error) {
	if err != nil {
		slog.Debug("listen batch pusher close failed")
	}
}
