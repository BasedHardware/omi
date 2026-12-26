package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// One caller serializes decode, successful sends, capture accounting,
// provider callbacks, transactions and projection. Neither reader writes data.
type liveRun struct {
	pin              *policyPin
	quietTimeout     float64
	images           []partialImage
	lastCleanup      time.Time
	claim            []byte
	wall             clock.Clock
	writer           *listenlive.Replay
	decoder          opusdec.Decoder
	stream           *soniox.Stream
	provider, client *websocket.Conn
	accepted         int64
	disconnected     bool
	browser          *localReplay
	replaced, idle   bool
	retire, pending  <-chan time.Time
	closeReason      string
	reason           string
	receipts         *redisx.Client
	cut              bool
	service          string
	partial          *soniox.Segment
}

func readLive(ctx context.Context, wg *sync.WaitGroup, c *websocket.Conn, kind int) <-chan soniox.Frame {
	out := make(chan soniox.Frame)
	wg.Go(func() {
		defer close(out)
		for {
			got, data, err := c.ReadMessage()
			if err != nil {
				return
			}
			if kind == websocket.TextMessage && got != kind {
				return
			}
			select {
			case out <- soniox.Frame{Binary: got == websocket.BinaryMessage, Data: data}:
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

func (r *liveRun) audio(ctx context.Context, data []byte) error {
	claim := r.claim
	r.claim = nil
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
	if r.browser != nil {
		if err = r.writer.BrowserActivity(ctx, frame.Data, claim); err != nil {
			return err
		}
	}
	if err = writeProvider(r.provider, frame); err != nil {
		return err
	}
	if err = r.writer.Accept(r.accepted, frame); err != nil {
		return err
	}
	r.accepted += int64(len(frame.Data) / 2)
	if r.browser != nil && r.service == "soniox" {
		// Soniox no-frames deadline includes four seconds of hangover for ungated PCM.
		r.retire = r.wall.After(14 * time.Second)
	}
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
		if r.service != "soniox" {
			return false, soniox.ErrProvider
		}
		tail, err := r.stream.EOF(r.wall.Now())
		if err != nil {
			return false, err
		}
		if err := r.persist(ctx, tail); err != nil {
			return false, err
		}
		return false, soniox.ErrProvider
	}
	out, err := r.response(data)
	if saveErr := r.persist(ctx, out); saveErr != nil {
		return false, saveErr
	}
	return out.Finished, err
}

func (r *liveRun) keepalive(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	if r.browser == nil {
		if err := r.writer.Renew(ctx); err != nil {
			return err
		}
	}
	if r.idle || r.service != "soniox" {
		return nil
	}
	frame, err := r.stream.Keepalive(r.wall.Now())
	if err != nil {
		return err
	}
	return writeProvider(r.provider, frame)
}

// Socket end is not a recording lifecycle transition or an archive receipt.
// Bound the final read even if the mock never acknowledges the empty message.
func (r *liveRun) finish(ctx context.Context, responses <-chan soniox.Frame) bool {
	if r.idle || r.provider == nil {
		return true
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	end, pending, err := r.stream.Finish(r.wall.Now())
	if r.service == "parakeet" {
		end.Data = []byte("finalize")
	}
	if r.service == "modulate" {
		end.Data = []byte{}
	}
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
			if !ok && r.service == "parakeet" {
				return true
			}
			finished, err := r.receive(ctx, data.Data, ok)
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
	if r.browser == nil && pong("") != nil {
		closeQuietly(r.client)
		return
	}
	if r.browser == nil {
		r.client.SetPongHandler(pong)
	} else if r.client.SetReadDeadline(time.Time{}) != nil {
		closeQuietly(r.client)
		return
	}
	r.client.SetReadLimit(32000)
	var readers sync.WaitGroup
	lifetime, stop := context.WithCancel(context.WithoutCancel(ctx))
	audio := readLive(lifetime, &readers, r.client, websocket.BinaryMessage)
	var responses <-chan soniox.Frame
	if r.provider != nil {
		r.provider.SetReadLimit(256 << 10)
		responses = readLive(lifetime, &readers, r.provider, websocket.TextMessage)
	}
	defer func() {
		stop()
		closeQuietly(r.client)
		if r.provider != nil {
			closeQuietly(r.provider)
		}
		readers.Wait()
	}()
	code := r.loop(ctx, lifetime, &readers, drain, audio, responses)
	providerCode := websocket.CloseNormalClosure
	if code == websocket.CloseTryAgainLater {
		providerCode = websocket.CloseGoingAway
	}
	for _, end := range []struct {
		conn   *websocket.Conn
		code   int
		reason string
	}{{r.provider, providerCode, ""}, {r.client, int(code), r.closeReason}} {
		if end.conn == nil || r.idle && end.conn == r.provider {
			continue
		}
		err := end.conn.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(end.code, end.reason), time.Now().Add(time.Second))
		if err != nil && !errors.Is(err, websocket.ErrCloseSent) {
			closeError()
		}
	}
}

func (r *liveRun) loop(ctx, lifetime context.Context, readers *sync.WaitGroup, drain <-chan struct{}, audio, responses <-chan soniox.Frame) uint16 {
	var lastActivity time.Time
	var initial <-chan time.Time
	if r.browser != nil {
		r.pending = r.wall.After(7 * time.Second)
		initial = r.wall.After(300 * time.Second)
	}
	watch := r.wall.After(30 * time.Second)
	tick := r.wall.After(10 * time.Second)
	var code uint16
	for !r.disconnected && code == 0 {
		select {
		case <-ctx.Done():
			r.disconnected = true
		case <-drain:
			code = websocket.CloseServiceRestart
		case <-r.retire:
			r.retire = nil
			if !r.retireIdle(ctx, responses) {
				return websocket.CloseTryAgainLater
			}
			responses = nil
		case <-r.pending:
			if r.recoverPending(ctx) != nil {
				return websocket.CloseTryAgainLater
			}
		case <-initial:
			code = websocket.CloseGoingAway
		case data, ok := <-audio:
			initial = nil
			lastActivity = r.wall.Now()
			responses, code = r.nextClient(ctx, lifetime, readers, data, ok, responses)
		case data, ok := <-responses:
			responses, code = r.nextPeer(ctx, lifetime, readers, data, ok, responses)
			if code != 0 {
				return code
			}
		case <-watch:
			if code = r.watchOwner(ctx); code != 0 {
				return code
			}
			watch = r.wall.After(30 * time.Second)
		case <-tick:
			code = r.heartbeat(ctx, lastActivity)
			tick = r.wall.After(10 * time.Second)
		}
	}
	return r.drainPeer(ctx, responses, code)
}

func (r *liveRun) nextClient(ctx, lifetime context.Context, readers *sync.WaitGroup, data soniox.Frame, ok bool, responses <-chan soniox.Frame) (<-chan soniox.Frame, uint16) {
	if !ok {
		r.disconnected = true
		return responses, 0
	}
	if r.idle && data.Binary && len(data.Data) > rules.MaxTinyBytes {
		if !r.writer.ReopenIdle() || !r.dialReplacement(ctx, r.browser) {
			return nil, websocket.CloseTryAgainLater
		}
		responses = readLive(lifetime, readers, r.provider, websocket.TextMessage)
	}
	err := r.clientFrame(ctx, data, responses)
	if errors.Is(err, errImage) {
		return responses, websocket.ClosePolicyViolation
	}
	if err != nil {
		return responses, websocket.CloseTryAgainLater
	}
	return responses, 0
}

func (r *liveRun) retireIdle(ctx context.Context, responses <-chan soniox.Frame) bool {
	if r.keepalive(ctx) != nil {
		return false
	}
	frame, err := r.flushFrame()
	if err != nil || writeProvider(r.provider, frame) != nil || !r.finish(ctx, responses) {
		return false
	}
	closeQuietly(r.provider)
	r.idle = true
	return true
}

func (r *liveRun) drainPeer(ctx context.Context, responses <-chan soniox.Frame, code uint16) uint16 {
	if code == websocket.CloseTryAgainLater || !r.finish(ctx, responses) || r.stop(ctx) != nil {
		return websocket.CloseTryAgainLater
	}
	if code == 0 {
		return websocket.CloseNormalClosure
	}
	return code
}

func (r *liveRun) watchOwner(ctx context.Context) uint16 {
	check, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	err := r.writer.CheckOwner(check)
	if err == nil {
		return 0
	}
	code, reason := ownerClose(err)
	r.closeReason = reason
	if r.browser != nil && r.provider != nil && !r.idle && writeProvider(r.provider, soniox.Frame{Data: []byte{}}) != nil {
		return websocket.CloseTryAgainLater
	}
	return code
}

func (r *liveRun) heartbeat(ctx context.Context, lastActivity time.Time) uint16 {
	now := r.wall.Now()
	if r.ping(ctx) != nil {
		return websocket.CloseTryAgainLater
	}
	if r.browser != nil && !lastActivity.IsZero() && now.Sub(lastActivity) > 90*time.Second {
		return websocket.CloseGoingAway
	}
	return 0
}

func (r *liveRun) ping(ctx context.Context) error {
	if err := r.keepalive(ctx); err != nil {
		return err
	}
	if r.browser != nil {
		if err := r.client.SetWriteDeadline(time.Now().Add(2 * time.Second)); err != nil {
			return err
		}
		return r.client.WriteMessage(websocket.TextMessage, []byte("ping"))
	}
	r.disconnected = r.client.WriteControl(websocket.PingMessage, nil, time.Now().Add(time.Second)) != nil
	return nil
}

func (r *liveRun) recoverPending(ctx context.Context) error {
	if r.pending == nil {
		return nil
	}
	r.pending = nil
	bounded, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	return r.writer.RecoverEmpty(bounded)
}

func (r *liveRun) stop(ctx context.Context) error {
	if r.browser == nil && r.reason == "" {
		return nil
	}
	bounded, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	if r.browser != nil {
		if l := r.browser; l.archive != nil {
			if err := r.writer.SealBrowser(bounded, l.projection.Mark); err != nil {
				return err
			}
		}
		if err := r.recoverPending(bounded); err != nil {
			return err
		}
		if err := r.writer.DrainBrowser(bounded, r.reason); err != nil {
			return err
		}
		if release := r.writer.ReleaseBrowser(); release != nil {
			r.browser.released.Store(release)
		}
		return nil
	}
	return r.writer.Stop(bounded, r.reason)
}

func (r *liveRun) ready() bool {
	event := map[string]any{"type": "service_status", "status": "ready", "provider": r.service, "mobile_standard_batch": false}
	if r.service == "custom" {
		delete(event, "provider")
		delete(event, "mobile_standard_batch")
	} else if primary := r.browser.peers[0].name; primary != r.service {
		event["reason"] = "fallback_from_" + primary
	}
	return r.client.WriteMessage(websocket.TextMessage, []byte("ping")) == nil && r.client.WriteJSON(event) == nil
}
