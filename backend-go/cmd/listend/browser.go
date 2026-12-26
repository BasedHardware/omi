package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func ownerClose(err error) (uint16, string) {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return 4005, "Account deletion in progress"
	}
	return websocket.CloseTryAgainLater, "Account deletion state unavailable; retry later"
}

func webDevice(value any) string {
	hash, ok := value.(string)
	if ok {
		hash = strings.ToLower(strings.TrimSpace(hash))
		if raw, err := hex.DecodeString(hash); err == nil && len(raw) == 4 {
			return "web_" + hash
		}
	}
	return "web"
}

func browserToken(c *websocket.Conn) (string, string, string) {
	c.SetReadLimit(32000)
	if c.SetReadDeadline(time.Now().Add(5*time.Second)) != nil {
		return "", "", "Client disconnected"
	}
	kind, data, err := c.ReadMessage()
	if err != nil {
		return "", "", "Auth timeout"
	}
	if kind != websocket.TextMessage {
		return "", "", "Expected JSON auth message"
	}
	var value any
	if json.Unmarshal(data, &value) != nil {
		return "", "", "Invalid JSON"
	}
	msg, ok := value.(map[string]any)
	if !ok || msg["type"] != "auth" {
		return "", "", "First message must be auth"
	}
	switch v := msg["token"].(type) {
	case string:
		if v != "" {
			return v, webDevice(msg["device_id_hash"]), ""
		}
	case []any:
		if len(v) > 0 {
			return "", "", ""
		}
	case map[string]any:
		if len(v) > 0 {
			return "", "", ""
		}
	case float64:
		if v != 0 {
			return "", "", ""
		}
	case bool:
		if v {
			return "", "", ""
		}
	}
	return "", "", "Missing token"
}

func formatError(q rules.Query) string {
	if rules.PythonAcceptsAudioFormat(q.Codec, q.SampleRate) {
		return ""
	}
	if !rules.PythonAcceptsAudioFormat("pcm16", q.SampleRate) {
		return fmt.Sprintf("unsupported sample_rate %d", q.SampleRate)
	}
	if q.Codec == "lc3" {
		return "lc3 streaming requires the lc3_fs1030 codec (bare lc3 has no frame duration)"
	}
	return fmt.Sprintf("opus requires a sample rate in [8000, 12000, 16000, 24000, 48000], got %d", q.SampleRate)
}

// Browser auth consumes a frame. Once upgraded, no failure can fall through to the relay.
func (s *server) browserReplay(w http.ResponseWriter, r *http.Request) {
	q, ok := liveQuery(r)
	if !ok {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	u := websocket.Upgrader{HandshakeTimeout: 2 * time.Second}
	c, err := u.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	defer closeQuietly(c)
	closeWith := s.replayClose(c)
	token, device, reason := browserToken(c)
	if reason != "" {
		closeWith(1008, reason)
		return
	}
	if c.SetWriteDeadline(time.Now().Add(5*time.Second)) != nil {
		return
	}
	auth := func(ok bool) error { return c.WriteJSON(map[string]any{"type": "auth_response", "success": ok}) }
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	l := s.localLive
	uid, err := s.verifier.Verify(ctx, token)
	if err != nil || uid != l.binding.Owner {
		if auth(false) == nil {
			closeWith(1008, "Invalid token")
		}
		return
	}
	policy := *s.policy.policy.SonioxReplay
	writer, err := listenlive.OpenReplay(ctx, l.store, l.binding, l.secret, s.wall, policy, s.policy.current, l.accounting...)
	if err == nil {
		defer closeQuietly(writer)
		err = writer.CheckOwner(ctx)
	}
	if err != nil {
		if auth(false) == nil {
			closeWith(ownerClose(err))
		}
		return
	}
	if device != l.device {
		closeWith(1013, "")
		return
	}
	if auth(true) != nil {
		return
	}
	s.runAccepted(w, r, c, q, writer)
}

func (s *server) runAccepted(w http.ResponseWriter, r *http.Request, c *websocket.Conn, q rules.Query, writer *listenlive.Replay) {
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	closeWith := s.replayClose(c)
	if !s.admitSession(ctx, c, writer, q, closeWith) {
		return
	}
	audio := q
	if q.CustomSTT && s.localLive.quiet != nil && s.localLive.archive == nil && r.URL.Path == "/v4/web/listen" {
		audio.CustomSTT = false
	}
	if rules.Admit(&audio, true) != rules.AdmitEdge || q.SampleRate != 16000 || r.URL.Query().Get("source") != "phone" || !s.startReplay(r.Context(), w, r, c, q, writer) {
		closeWith(1013, "")
	}
}

func (s *server) sessionProfile(ctx context.Context, c *websocket.Conn, writer *listenlive.Replay, q rules.Query, closeWith func(uint16, string)) bool {
	selected, managed, err := writer.Bootstrap(ctx, q.Language, q.CustomSTT)
	if errors.Is(err, docstore.ErrMissing) {
		closeWith(1008, "Bad user")
		return false
	}
	if err != nil || (!managed && s.localLive.quiet == nil) || selected != s.policy.policy.SonioxReplay.Language {
		closeWith(1013, "")
		return false
	}
	if writer.PlusWarning() {
		return c.WriteJSON(map[string]any{"type": "freemium_threshold_reached", "remaining_seconds": 0, "action": "setup_on_device_stt"}) == nil
	}
	return true
}

func (s *server) admitSession(ctx context.Context, c *websocket.Conn, writer *listenlive.Replay, q rules.Query, closeWith func(uint16, string)) bool {
	l := s.localLive
	now := s.wall.Now()
	if !l.budget.AllowN(now, 1) {
		retry := max(1, int(math.Ceil((1-l.budget.TokensAt(now))*10)))
		if c.WriteJSON(map[string]any{"type": "service_status", "status": "stt_failed", "status_text": "Transcription temporarily unavailable", "reason": "reconnect_budget", "retryable": true, "retry_after": retry, "outcome": "upstream_error"}) == nil {
			closeWith(1011, "transcription_service_unavailable")
		}
		return false
	}
	gone, err := writer.Tombstoned(ctx)
	if err != nil {
		closeWith(ownerClose(err))
		return false
	}
	if gone {
		closeWith(1008, "Conversation was deleted")
		return false
	}
	if why := formatError(q); why != "" {
		closeWith(1003, why)
		return false
	}
	return s.sessionProfile(ctx, c, writer, q, closeWith)
}

func liveQuery(r *http.Request) (rules.Query, bool) {
	q := rules.ParseQuery(r.URL.RawQuery)
	for key, values := range r.URL.Query() {
		value := values[len(values)-1]
		switch key {
		case "sample_rate", "channels", "conversation_timeout":
			n, err := strconv.Atoi(strings.TrimSpace(value))
			if err != nil {
				return q, false
			}
			if key == "sample_rate" {
				q.SampleRate = n
			}
			if key == "channels" {
				q.Channels = n
			}
		case "include_speech_profile", "create_speakers":
			switch strings.ToLower(value) {
			case "0", "1", "false", "true", "off", "on", "yes", "no", "t", "f", "y", "n":
			default:
				return q, false
			}
		}
	}
	return q, true
}

func (s *server) replayClose(c *websocket.Conn) func(uint16, string) {
	return func(code uint16, reason string) {
		if c.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(int(code), reason), time.Now().Add(time.Second)) != nil {
			s.closeErrors.Inc()
		}
	}

}

func (s *server) headerSession(ctx context.Context, w http.ResponseWriter, r *http.Request, q rules.Query, writer *listenlive.Replay) {
	if s.localLive.budget == nil || writer.CheckOwner(ctx) != nil {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	u := websocket.Upgrader{HandshakeTimeout: 2 * time.Second}
	c, err := u.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	defer closeQuietly(c)
	if c.SetWriteDeadline(time.Now().Add(5*time.Second)) != nil {
		return
	}
	s.runAccepted(w, r, c, q, writer)
}
