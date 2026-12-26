package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/netip"
	"strings"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// The test harness supplies endpoints in the recorded serving order.
type replayPeer struct {
	name string
	addr netip.AddrPort
}

func (l *localReplay) hasLocalPeers() bool {
	first, second := l.peers[0], l.peers[1]
	if !localAddress(first.addr) || second != (replayPeer{}) && !localAddress(second.addr) {
		return false
	}
	switch first.name {
	case "parakeet":
		return second == (replayPeer{}) || second.name == "soniox"
	case "soniox":
		return second == (replayPeer{}) || second.name == "modulate" || second.name == "parakeet"
	case "modulate":
		return second.name == "soniox" || second.name == "parakeet"
	}
	return false
}

func (l *localReplay) available(peer replayPeer, now time.Time) bool {
	if peer.name == "modulate" && l.modulateUntil != nil && now.UnixNano() < l.modulateUntil.Load() {
		return false
	}
	return localAddress(peer.addr)
}

func (l *localReplay) openProvider(ctx context.Context, lang string, config soniox.Frame, terms []string, now time.Time) (*websocket.Conn, string, error) {
	velma := "/api/velma-2-stt-streaming?speaker_diarization=true&partial_results=true&sample_rate=16000&audio_format=s16le&num_channels=1"
	if lang != "multi" {
		velma += "&language=" + lang
	}
	for _, peer := range l.peers {
		if !l.available(peer, now) {
			continue
		}
		path := ""
		switch peer.name {
		case "soniox":
		case "modulate":
			path = velma
		case "parakeet":
			path = "/v3/stream?sample_rate=16000"
		default:
			return nil, "", soniox.ErrProvider
		}
		// No proxy, cookies, redirects, authorization or client-controlled hosts.
		dialer := websocket.Dialer{HandshakeTimeout: 2 * time.Second}
		c, resp, err := dialer.DialContext(ctx, "ws://"+peer.addr.String()+path, nil)
		if resp != nil {
			defer closeQuietly(resp.Body)
		}
		if err != nil {
			if resp != nil && resp.StatusCode == http.StatusServiceUnavailable {
				continue
			}
			return nil, "", err
		}
		err = preparePeer(c, peer.name, config)
		if err == nil && peer.name == "modulate" && l.quiet != nil {
			err = c.WriteJSON(map[string]any{"custom_terms": terms})
		}
		if err != nil {
			closeQuietly(c)
			return nil, "", err
		}
		return c, peer.name, nil
	}
	return nil, "", soniox.ErrProvider
}

func preparePeer(c *websocket.Conn, service string, config soniox.Frame) error {
	switch service {
	case "soniox":
		return writeProvider(c, config)
	case "parakeet":
		c.SetReadLimit(256 << 10)
		if err := c.SetReadDeadline(time.Now().Add(2 * time.Second)); err != nil {
			return err
		}
		kind, raw, err := c.ReadMessage()
		var ready map[string]any
		if err != nil || kind != websocket.TextMessage || json.Unmarshal(raw, &ready) != nil || ready["type"] != "ready" {
			return soniox.ErrProvider
		}
		return c.SetReadDeadline(time.Time{})
	}
	return nil
}

func (r *liveRun) flushFrame() (soniox.Frame, error) {
	if r.service == "parakeet" {
		return soniox.Frame{Data: []byte("flush")}, nil
	}
	return r.stream.Finalize(r.wall.Now())
}

func (r *liveRun) response(raw []byte) (soniox.Result, error) {
	if r.service == "soniox" {
		return r.stream.Receive(r.wall.Now(), raw)
	}
	if err := r.writer.Err(); err != nil {
		return soniox.Result{}, err
	}
	return r.fallbackResponse(raw)
}

func (r *liveRun) fallbackResponse(raw []byte) (soniox.Result, error) {
	var msg map[string]json.RawMessage
	var kind string
	valid := json.Unmarshal(raw, &msg) == nil && (msg["type"] == nil || json.Unmarshal(msg["type"], &kind) == nil)
	if !valid {
		return soniox.Result{}, nil
	}
	if r.service == "modulate" {
		return r.modulate(kind, msg, raw)
	}
	var word soniox.Segment
	if kind == "flush_failed" {
		return soniox.Result{}, soniox.ErrProvider
	}
	if json.Unmarshal(raw, &word) != nil {
		return soniox.Result{}, soniox.ErrProtocol
	}
	word.Provider = "parakeet"
	out := soniox.Result{Checkpoint: kind == "flushed"}
	if word.Text != "" {
		out.Batches = [][]soniox.Segment{{word}}
	}
	return out, nil
}

func (r *liveRun) modulate(kind string, msg map[string]json.RawMessage, raw []byte) (soniox.Result, error) {
	var out soniox.Result
	switch kind {
	case "done", "error":
		if r.partial != nil {
			out.Batches = [][]soniox.Segment{{*r.partial}}
			r.partial = nil
		}
		if kind == "error" {
			return out, soniox.ErrProvider
		}
		out.Finished = true
	case "utterance", "partial_utterance":
		if nested := msg[kind]; nested != nil {
			raw = nested
		}
		var v struct {
			Text     string `json:"text"`
			Speaker  any    `json:"speaker"`
			Start    int    `json:"start_ms"`
			Duration int    `json:"duration_ms"`
			Language string `json:"language"`
		}
		if json.Unmarshal(raw, &v) != nil {
			return out, soniox.ErrProtocol
		}
		text := strings.TrimSpace(v.Text)
		if text == "" {
			return out, nil
		}
		word := soniox.Segment{Provider: "modulate", Text: text, Start: float64(v.Start) / 1000, Speaker: "SPEAKER_00"}
		if kind == "partial_utterance" {
			word.End = float64(v.Start+1) / 1000
			r.partial = &word
			return out, nil
		}
		r.partial = nil
		if n, ok := v.Speaker.(float64); ok && n >= 1 && n == float64(int(n)) {
			word.Speaker = fmt.Sprintf("SPEAKER_%02d", int(n)-1)
		}
		word.Language = v.Language
		word.End = float64(v.Start+v.Duration) / 1000
		out.Batches = [][]soniox.Segment{{word}}
	}
	return out, nil
}
