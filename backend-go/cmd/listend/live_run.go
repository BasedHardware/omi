package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"sync"
	"time"
	"unicode"

	"github.com/google/uuid"
	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// One caller serializes decode, successful sends, capture accounting,
// provider callbacks, transactions and projection. Neither reader writes data.
type liveRun struct {
	wall             clock.Clock
	writer           *listenlive.Replay
	decoder          opusdec.Decoder
	stream           *soniox.Stream
	provider, client *websocket.Conn
	accepted         int64
	disconnected     bool
}

// The loopback reader can skip the same malformed text and invalid End
// requests as ListenReceiver. A valid checkpoint is a barrier: this replay
// has no receipt writer, so it must still stop there.
func replayAdvisory(data []byte) bool {
	var msg map[string]json.RawMessage
	if json.Unmarshal(data, &msg) != nil {
		// Python also reads NaN and Infinity, so those may still be a checkpoint.
		return !bytes.Contains(data, []byte("NaN")) && !bytes.Contains(data, []byte("Infinity"))
	}
	var kind string
	if json.Unmarshal(msg["type"], &kind) != nil {
		return true
	}
	switch kind {
	case "", "client_state", "finalization_reason":
		return true
	case "end_checkpoint":
		var version any
		var id string
		if json.Unmarshal(msg["version"], &version) != nil || version != float64(1) && version != true ||
			json.Unmarshal(msg["end_id"], &id) != nil || len(id) != 36 {
			return true
		}
		// Python's UUID accepts displaced hyphens after the length check.
		hexID := strings.ReplaceAll(strings.Trim(strings.ReplaceAll(id, "urn:", ""), "{}"), "-", "")
		if strings.ContainsFunc(hexID, func(r rune) bool { return r > unicode.MaxASCII || strings.ContainsRune("+_ \t\n\v\f\r", r) }) {
			return false // Python's int() reads more than plain hex digits.
		}
		parsed, err := uuid.Parse(hexID)
		return len(hexID) != 32 || err != nil || parsed.Version() != 4 || parsed.Variant() != uuid.RFC4122
	}
	return false
}

func readLive(ctx context.Context, wg *sync.WaitGroup, c *websocket.Conn, kind int) <-chan []byte {
	out := make(chan []byte)
	wg.Go(func() {
		defer close(out)
		for {
			got, data, err := c.ReadMessage()
			if err != nil {
				return
			}
			if kind == websocket.BinaryMessage && got == websocket.TextMessage && replayAdvisory(data) {
				continue
			}
			if got != kind {
				return
			}
			select {
			case out <- data:
			case <-ctx.Done():
				return
			}
		}
	})
	return out
}

func writeProvider(c *websocket.Conn, frame soniox.Frame) error {
	if frame.Data == nil {
		return nil
	}
	kind := websocket.TextMessage
	if frame.Binary {
		kind = websocket.BinaryMessage
	}
	if err := c.SetWriteDeadline(time.Now().Add(2 * time.Second)); err != nil {
		return err
	}
	return c.WriteMessage(kind, frame.Data)
}

func (r *liveRun) audio(data []byte) error {
	if len(data) <= rules.MaxTinyBytes {
		return nil
	}
	pcm, err := r.decoder.Decode(nil, data)
	if err != nil {
		return err
	}
	frame, err := r.stream.Audio(r.wall.Now(), pcm)
	if err != nil || frame.Data == nil {
		return err
	}
	if err = writeProvider(r.provider, frame); err != nil {
		return err
	}
	if err = r.writer.Accept(r.accepted, frame); err != nil {
		return err
	}
	r.accepted += int64(len(frame.Data) / 2)
	return nil
}

// A disconnected client stops projection, never the commit of a final word.
// Deliver still checks the policy after every commit.
func (r *liveRun) WriteJSON(v any) error {
	if !r.disconnected {
		if r.client.SetWriteDeadline(time.Now().Add(2*time.Second)) != nil || r.client.WriteJSON(v) != nil {
			r.disconnected = true
		}
	}
	return nil
}

func (r *liveRun) persist(ctx context.Context, result soniox.Result) error {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	for _, batch := range result.Batches {
		for _, word := range batch {
			var id [16]byte
			rand.Read(id[:])
			if _, err := r.writer.Deliver(ctx, r, hex.EncodeToString(id[:]), word); err != nil {
				return err
			}
		}
	}
	return nil
}

func (r *liveRun) receive(ctx context.Context, data []byte, ok bool) (bool, error) {
	if !ok {
		tail, err := r.stream.EOF(r.wall.Now())
		if err != nil {
			return false, err
		}
		if err := r.persist(ctx, tail); err != nil {
			return false, err
		}
		return false, soniox.ErrProvider
	}
	out, err := r.stream.Receive(r.wall.Now(), data)
	if saveErr := r.persist(ctx, out); saveErr != nil {
		return false, saveErr
	}
	return out.Finished, err
}

func (r *liveRun) keepalive(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	if err := r.writer.Renew(ctx); err != nil {
		return err
	}
	frame, err := r.stream.Keepalive(r.wall.Now())
	if err != nil {
		return err
	}
	return writeProvider(r.provider, frame)
}

// Socket end is not a recording lifecycle transition or an archive receipt.
// Bound the final read even if the mock never acknowledges the empty message.
func (r *liveRun) finish(ctx context.Context, responses <-chan []byte) bool {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	end, pending, err := r.stream.Finish(r.wall.Now())
	if err != nil || r.persist(ctx, pending) != nil || writeProvider(r.provider, end) != nil {
		return false
	}
	if end.Data == nil {
		return true
	}
	for {
		select {
		case <-ctx.Done():
			return false
		case data, ok := <-responses:
			finished, err := r.receive(ctx, data, ok)
			if err != nil || finished {
				return err == nil && finished
			}
		}
	}
}

func (r *liveRun) serve(ctx context.Context, drain <-chan struct{}, closeError func()) {
	// No compression on the local socket. Account for pong deadlines on
	// the reader goroutine and keep control writes separate from data.
	pong := func(string) error { return r.client.SetReadDeadline(time.Now().Add(40 * time.Second)) }
	if pong("") != nil {
		closeQuietly(r.client)
		return
	}
	r.client.SetPongHandler(pong)
	r.client.SetReadLimit(32000)
	r.provider.SetReadLimit(256 << 10)
	var readers sync.WaitGroup
	lifetime, stop := context.WithCancel(context.WithoutCancel(ctx))
	audio := readLive(lifetime, &readers, r.client, websocket.BinaryMessage)
	responses := readLive(lifetime, &readers, r.provider, websocket.TextMessage)
	defer func() {
		stop()
		closeQuietly(r.client)
		closeQuietly(r.provider)
		readers.Wait()
	}()
	code := r.loop(ctx, drain, audio, responses)
	providerCode := websocket.CloseNormalClosure
	if code == websocket.CloseTryAgainLater {
		providerCode = websocket.CloseGoingAway
	}
	for _, end := range []struct {
		conn *websocket.Conn
		code int
	}{{r.provider, providerCode}, {r.client, int(code)}} {
		err := end.conn.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(end.code, ""), time.Now().Add(time.Second))
		if err != nil && !errors.Is(err, websocket.ErrCloseSent) {
			closeError()
		}
	}
}

func (r *liveRun) loop(ctx context.Context, drain <-chan struct{}, audio, responses <-chan []byte) uint16 {
	tick := r.wall.After(10 * time.Second)
	code := uint16(websocket.CloseNormalClosure)
stream:
	for !r.disconnected {
		select {
		case <-ctx.Done():
			r.disconnected = true
		case <-drain:
			code = websocket.CloseServiceRestart
			break stream
		case data, ok := <-audio:
			if !ok {
				r.disconnected = true
			} else if r.audio(data) != nil {
				return websocket.CloseTryAgainLater
			}
		case data, ok := <-responses:
			finished, err := r.receive(ctx, data, ok)
			if err != nil || finished {
				// An unsolicited terminal event cannot acknowledge our close.
				return websocket.CloseTryAgainLater
			}
		case <-tick:
			if r.keepalive(ctx) != nil {
				return websocket.CloseTryAgainLater
			}
			if r.client.WriteControl(websocket.PingMessage, nil, time.Now().Add(time.Second)) != nil {
				r.disconnected = true
			}
			tick = r.wall.After(10 * time.Second)
		}
	}
	if r.finish(ctx, responses) {
		return code
	}
	return websocket.CloseTryAgainLater
}
