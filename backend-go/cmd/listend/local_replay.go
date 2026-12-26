package main

import (
	"context"
	"encoding/hex"
	"net/http"
	"net/netip"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"
	"golang.org/x/time/rate"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// There is deliberately no configuration path to install this dependency.
// The harness supplies one synthetic recording, never an endpoint or producer
// token from a request. The provider receives no credentials or client headers.
type localReplay struct {
	accounting     []docstore.Accounting
	archive        *os.Root
	projection     pushdprojection.Debt
	modulateUntil  *atomic.Int64
	released       *atomic.Pointer[listenlive.BrowserRelease]
	store          docstore.Config
	binding        listenlive.Binding
	device, secret string
	peers          [2]replayPeer
	budget         *rate.Limiter
	receipts       *redisx.Client
	quiet          *finalization.Service
}

func localAddress(addr netip.AddrPort) bool {
	return addr.Port() != 0 && addr.Addr().IsLoopback() && addr.Addr().Zone() == ""
}

func (l *localReplay) matches(r *http.Request, p directPolicy) bool {
	peer, err := netip.ParseAddrPort(r.RemoteAddr)
	emulator, parseErr := netip.ParseAddrPort(l.store.Emulator)
	// The Firestore SDK can override an explicit endpoint from its environment.
	env := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if err != nil || !localAddress(peer) || !l.hasLocalPeers() || parseErr != nil || !localAddress(emulator) ||
		env != "" && env != l.store.Emulator || p.Project != l.store.Project || p.Database != "(default)" ||
		(p.Stage != "local" && p.Stage != "offline") || p.SonioxReplay == nil || !p.SonioxReplay.Valid() {
		return false
	}
	return l.matchesProfile(r)
}

func (l *localReplay) matchesProfile(r *http.Request) bool {
	if l.archive != nil && (l.quiet == nil || l.device != "web" || r.URL.Query().Get("codec") != "pcm16" || l.projection.Docs == nil) {
		return false
	}
	if !l.matchesDevice(r) {
		return false
	}
	params := r.URL.Query()
	for key := range params {
		switch key {
		case "conversation_timeout", "create_speakers", "custom_stt":
			if l.quiet == nil {
				return false
			}
		case "include_speech_profile":
			if l.quiet == nil && (r.URL.Path != "/v4/web/listen" || params.Get(key) != "false") {
				return false
			}
		case "codec", "sample_rate", "language", "source", "channels", "client_conversation_id", "stt_service", "uid":
		default:
			return false
		}
	}
	return params.Get("client_conversation_id") == l.binding.Conversation &&
		(!params.Has("uid") || params.Get("uid") == l.binding.Owner) &&
		(l.quiet != nil || !params.Has("stt_service") || params.Get("stt_service") == "soniox")
}

func (s *server) tryLocalReplay(w http.ResponseWriter, r *http.Request, token string) bool {
	l := s.localLive
	if l == nil || s.directPercent != 0 || s.verifier == nil {
		return false
	}
	if !l.matches(r, s.policy.policy) || !s.policy.current(s.wall.Now()) {
		return false
	}
	if r.URL.Path == "/v4/web/listen" {
		s.browserReplay(w, r)
		return true
	}
	return s.tryHeaderReplay(w, r, token)
}

func (s *server) tryHeaderReplay(w http.ResponseWriter, r *http.Request, token string) bool {
	l := s.localLive
	policy := *s.policy.policy.SonioxReplay
	q, ok := directQueryFor(r, policy.Language)
	if l.quiet != nil && r.URL.Path == listenPath {
		parsed, valid := liveQuery(r)
		if !valid || token == "" || !strings.HasPrefix(r.Header.Get("Authorization"), "Bearer ") {
			w.WriteHeader(http.StatusForbidden)
			return true
		}
		if formatError(parsed) != "" {
			q, ok = parsed, true
		}
	}
	if !ok {
		return false
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	uid, err := s.verifier.Verify(ctx, token)
	if err != nil || uid != l.binding.Owner {
		if l.quiet != nil {
			w.WriteHeader(http.StatusForbidden)
			return true
		}
		return false
	}
	writer, err := listenlive.OpenReplay(ctx, l.store, l.binding, l.secret, s.wall, policy, s.policy.current)
	if err != nil {
		return false
	}
	defer closeQuietly(writer)
	if l.quiet != nil {
		s.headerSession(ctx, w, r, q, writer)
		return true
	}
	selected, managed, err := writer.Bootstrap(ctx, q.Language, false)
	if err != nil || !managed || selected != policy.Language {
		return false
	}
	return s.startReplay(r.Context(), w, r, nil, q, writer)
}

func conversationTimeout(r *http.Request) float64 {
	values := r.URL.Query()["conversation_timeout"]
	if len(values) == 0 {
		return 120
	}
	// liveQuery has validated the final value.
	n, err := strconv.Atoi(strings.TrimSpace(values[len(values)-1]))
	if err != nil {
		return 120
	}
	if n == -1 {
		return 14400
	}
	return float64(max(n, 120))
}

func (s *server) startReplay(lifetime context.Context, w http.ResponseWriter, r *http.Request, client *websocket.Conn, q rules.Query, writer *listenlive.Replay) bool {
	ctx, cancel := context.WithTimeout(lifetime, 5*time.Second)
	defer cancel()
	l := s.localLive
	policy := *s.policy.policy.SonioxReplay
	if r.URL.Path == listenPath && l.quiet != nil && policy.Language == "en" && l.peers[1].name == "parakeet" &&
		strings.EqualFold(strings.TrimSpace(r.URL.Query().Get("stt_service")), "parakeet") {
		selected := *l
		selected.peers[0], selected.peers[1] = l.peers[1], l.peers[0]
		l = &selected
	}
	decoder, err := opusdec.New(q.Codec, q.SampleRate)
	if err != nil {
		return false
	}
	defer closeQuietly(decoder)
	stream, config, err := soniox.Open(policy, s.policy.current, s.wall.Now())
	if err != nil {
		return false
	}
	run := liveRun{receipts: l.receipts, wall: s.wall, writer: writer, decoder: decoder, stream: stream, client: client}
	if l.quiet != nil {
		run.browser, run.pin = l, &s.policy
		run.quietTimeout = conversationTimeout(r)
		if client == nil || r.URL.Query().Get("include_speech_profile") != "false" || s.draining.Load() || run.startBrowser(ctx) != nil {
			return false
		}
	}
	if q.CustomSTT {
		run.service = "custom"
		if !run.ready() {
			return false
		}
		run.serve(lifetime, s.directDrain, s.closeErrors.Inc)
		return true
	}
	provider, name, err := l.openProvider(ctx, policy.Language, config, writer.ModulateTerms(), s.wall.Now())
	if err != nil {
		return false
	}
	defer closeQuietly(provider)
	if s.draining.Load() {
		return false
	}
	if ok, handled := s.claimReplay(ctx, w, r, client, writer); !ok {
		return handled
	}
	if client == nil {
		upgrader := websocket.Upgrader{HandshakeTimeout: 2 * time.Second}
		client, err = upgrader.Upgrade(w, r, nil)
		if err != nil {
			return true
		}
	}
	run.service, run.provider, run.client = name, provider, client
	if l.quiet != nil {
		if !run.ready() {
			return false
		}
	}
	run.serve(lifetime, s.directDrain, s.closeErrors.Inc)
	return true
}

func (l *localReplay) matchesDevice(r *http.Request) bool {
	platform := strings.ToLower(r.Header.Get("X-App-Platform"))
	device := strings.ToLower(r.Header.Get("X-Device-Id-Hash"))
	hash, err := hex.DecodeString(device)
	if len(r.Header.Values("Sec-WebSocket-Protocol")) != 0 {
		return false
	}
	if r.URL.Path == "/v4/web/listen" {
		if (l.device != "web" && !strings.HasPrefix(l.device, "web_")) || len(r.Header.Values("Authorization")) != 0 || l.budget == nil {
			return false
		}
		for key := range r.Header {
			if strings.HasPrefix(strings.ToLower(key), "x-byok-") {
				return false
			}
		}
	} else if len(r.Header.Values("Origin")) != 0 || len(r.Header.Values("X-App-Platform")) != 1 || len(r.Header.Values("X-Device-Id-Hash")) != 1 ||
		(platform != "ios" && platform != "android") || err != nil || len(hash) != 4 || platform+"_"+device != l.device {
		return false
	}
	return true
}

func (r *liveRun) startBrowser(ctx context.Context) error {
	l, c, writer := r.browser, r.client, r.writer
	for _, status := range [][2]string{{"initiating", "Service Starting"}, {"in_progress_conversations_processing", "Processing Conversations"}, {"stt_initiating", "STT Service Starting"}} {
		if err := c.WriteJSON(map[string]string{"type": "service_status", "status": status[0], "status_text": status[1]}); err != nil {
			return err
		}
	}
	if l.released == nil {
		return listenlive.ErrFenced
	}
	if prior := l.released.Swap(nil); prior != nil {
		if err := writer.ResumeBrowser(ctx, l.receipts, prior); err != nil {
			return err
		}
	} else if err := writer.StartBrowser(ctx, l.receipts, l.archive, l.device); err != nil {
		return err
	}
	if err := r.arm(ctx, l.binding); err != nil {
		return err
	}
	return sendSession(c, l.binding)
}

func (r *liveRun) arm(ctx context.Context, b listenlive.Binding) error {
	check, err := r.browser.quiet.ArmQuiet(ctx, finalization.Ref{Owner: b.Owner, ID: b.Conversation}, r.quietTimeout, false)
	if err != nil {
		return err
	}
	if check.Generation != 1 {
		return listenlive.ErrFenced
	}
	return nil
}

func sendSession(c *websocket.Conn, b listenlive.Binding) error {
	if err := c.SetWriteDeadline(time.Now().Add(2 * time.Second)); err != nil {
		return err
	}
	return c.WriteJSON(map[string]any{"type": "conversation_session", "conversation_id": b.Conversation, "status": "in_progress", "recording_session_id": b.Recording, "lifecycle_version": 1, "lifecycle_phase": "in_progress", "lifecycle_sequence": 0})
}

func (s *server) claimReplay(ctx context.Context, w http.ResponseWriter, r *http.Request, client *websocket.Conn, writer *listenlive.Replay) (bool, bool) {
	if s.localLive.quiet == nil {
		attempted, err := writer.Claim(ctx)
		if err != nil {
			if attempted && client == nil {
				retryLater(w, r)
			}
			return false, attempted && client == nil
		}
	}
	// Once a write could have committed, never replay to Python.
	if writer.Err() != nil || s.draining.Load() {
		if client == nil {
			retryLater(w, r)
		}
		return false, client == nil
	}
	return true, false
}
