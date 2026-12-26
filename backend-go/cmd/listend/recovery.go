package main

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"math/big"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// The local profile only forwards new PCM to the replacement socket.
func (r *liveRun) replacePeer(ctx context.Context, data []byte, cause error) uint16 {
	if r.browser == nil || !errors.Is(cause, soniox.ErrProvider) {
		return websocket.CloseTryAgainLater
	}
	var msg struct {
		Code  int    `json:"error_code"`
		Type  string `json:"type"`
		Error string `json:"error"`
	}
	if data != nil && json.Unmarshal(data, &msg) != nil {
		return websocket.CloseTryAgainLater
	}
	peer := *r.browser
	reason := "connection_lost"
	primary, fallback := peer.peers[0], peer.peers[1]
	peer.peers = [2]replayPeer{}
	switch {
	case r.service == "parakeet" && data == nil && fallback.name == "soniox":
		peer.peers[0] = fallback
	case r.service == "soniox" && msg.Code == 429:
		reason = "provider_rate_limited"
		peer.peers[0] = fallback
	case r.service == "soniox" && msg.Code == 500:
		peer.peers[0] = primary
	case r.service == "modulate" && msg.Type == "error" && msg.Error == "Internal server error":
		if peer.modulateUntil != nil {
			peer.modulateUntil.Store(r.wall.Now().Add(180 * time.Second).UnixNano())
		}
		peer.peers[0] = fallback
	default:
		return websocket.CloseTryAgainLater
	}
	if !r.replaced && !r.cut && localAddress(peer.peers[0].addr) && r.writer.BeginReplacement(peer.peers[0].name != r.service) && r.dialReplacement(ctx, &peer) {
		return 0
	}
	if r.writer.CheckOwner(ctx) != nil {
		return websocket.CloseTryAgainLater
	}
	if err := r.WriteJSON(map[string]any{"type": "service_status", "status": "stt_failed", "status_text": "The transcription provider could not complete the request.",
		"outcome": "upstream_error", "provider": r.service, "retryable": true, "reason": reason}); err != nil {
		return websocket.CloseTryAgainLater
	}
	r.closeReason = "transcription_service_unavailable"
	if writeProvider(r.provider, soniox.Frame{Data: []byte{}}) != nil || r.stop(ctx) != nil {
		return websocket.CloseTryAgainLater
	}
	return websocket.CloseInternalServerErr
}

func (r *liveRun) dialReplacement(ctx context.Context, l *localReplay) bool {
	bounded, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	if !r.idle && r.service == "soniox" && l.peers[0].name == "soniox" {
		jitter, err := rand.Int(rand.Reader, big.NewInt(int64(400*time.Millisecond)))
		if err != nil {
			return false
		}
		select {
		case <-bounded.Done():
			return false
		case <-time.After(100*time.Millisecond + time.Duration(jitter.Int64())):
		}
	}
	policy := *r.pin.policy.SonioxReplay
	stream, cfg, err := soniox.Open(policy, r.pin.current, r.wall.Now())
	if err != nil || r.writer.CheckOwner(bounded) != nil {
		return false
	}
	c, service, err := l.openProvider(bounded, policy.Language, cfg, r.writer.ModulateTerms(), r.wall.Now())
	if err != nil {
		return false
	}
	c.SetReadLimit(256 << 10)
	if !r.idle && r.service == "modulate" {
		if err := r.provider.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(1000, ""), time.Now().Add(time.Second)); err != nil {
			closeQuietly(c)
			return false
		}
	} else if !r.idle && r.service != "parakeet" && writeProvider(r.provider, soniox.Frame{Data: []byte{}}) != nil {
		closeQuietly(c)
		return false
	}
	closeQuietly(r.provider)
	r.provider, r.service, r.stream = c, service, stream
	r.replaced, r.idle, r.retire = r.replaced || !r.idle, false, nil
	return true
}

func (r *liveRun) nextPeer(ctx, lifetime context.Context, readers *sync.WaitGroup, frame soniox.Frame, ok bool, current <-chan soniox.Frame) (<-chan soniox.Frame, uint16) {
	finished, err := r.receive(ctx, frame.Data, ok)
	if err == nil && !finished {
		return current, 0
	}
	if code := r.replacePeer(ctx, frame.Data, err); code != 0 {
		return nil, code
	}
	return readLive(lifetime, readers, r.provider, websocket.TextMessage), 0
}
