package main

import (
	"context"
	"encoding/hex"
	"net/http"
	"net/netip"
	"os"
	"strings"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// There is deliberately no configuration path to install this dependency.
// The harness supplies one synthetic recording, never an endpoint or producer
// token from a request. The provider receives no credentials or client headers.
type localReplay struct {
	store          docstore.Config
	binding        listenlive.Binding
	device, secret string
	mock           netip.AddrPort
}

func localAddress(addr netip.AddrPort) bool {
	return addr.Port() != 0 && addr.Addr().IsLoopback() && addr.Addr().Zone() == ""
}

func (l *localReplay) matches(r *http.Request, p directPolicy) bool {
	peer, err := netip.ParseAddrPort(r.RemoteAddr)
	emulator, parseErr := netip.ParseAddrPort(l.store.Emulator)
	// The Firestore SDK can override an explicit endpoint from its environment.
	env := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if err != nil || !localAddress(peer) || !localAddress(l.mock) || parseErr != nil || !localAddress(emulator) ||
		env != "" && env != l.store.Emulator || p.Project != l.store.Project || p.Database != "(default)" ||
		(p.Stage != "local" && p.Stage != "offline") || p.SonioxReplay == nil || !p.SonioxReplay.Valid() || p.SonioxReplay.Language != "en" {
		return false
	}
	platform := strings.ToLower(r.Header.Get("X-App-Platform"))
	device := strings.ToLower(r.Header.Get("X-Device-Id-Hash"))
	hash, err := hex.DecodeString(device)
	if len(r.Header.Values("Origin")) != 0 || len(r.Header.Values("Sec-WebSocket-Protocol")) != 0 || len(r.Header.Values("X-App-Platform")) != 1 || len(r.Header.Values("X-Device-Id-Hash")) != 1 ||
		(platform != "ios" && platform != "android") || err != nil || len(hash) != 4 || platform+"_"+device != l.device {
		return false
	}
	params := r.URL.Query()
	for key := range params {
		switch key {
		case "codec", "sample_rate", "language", "source", "channels", "client_conversation_id", "stt_service", "uid":
		default:
			return false
		}
	}
	return params.Get("client_conversation_id") == l.binding.Conversation &&
		(!params.Has("uid") || params.Get("uid") == l.binding.Owner) &&
		(!params.Has("stt_service") || params.Get("stt_service") == "soniox")
}

func (s *server) tryLocalReplay(w http.ResponseWriter, r *http.Request, token string) bool {
	l := s.localLive
	if l == nil || s.directPercent != 0 || s.verifier == nil {
		return false
	}
	q, ok := directQuery(r)
	if !ok || q.Codec == "pcm8" || !l.matches(r, s.policy.policy) || !s.policy.current(s.wall.Now()) {
		return false
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	uid, err := s.verifier.Verify(ctx, token)
	if err != nil || uid != l.binding.Owner {
		return false
	}
	decoder, err := opusdec.New(q.Codec, q.SampleRate)
	if err != nil {
		return false
	}
	defer closeQuietly(decoder)
	policy := *s.policy.policy.SonioxReplay
	writer, err := listenlive.OpenReplay(ctx, l.store, l.binding, l.secret, s.wall, policy, s.policy.current)
	if err != nil {
		return false
	}
	defer closeQuietly(writer)
	stream, config, err := soniox.Open(policy, s.policy.current, s.wall.Now())
	if err != nil {
		return false
	}
	// A zero Dialer has no proxy, cookie jar or redirect handling. Construct
	// the whole URL from a checked IP literal to avoid DNS and URL rewriting.
	dialer := websocket.Dialer{HandshakeTimeout: 2 * time.Second}
	provider, resp, err := dialer.DialContext(ctx, "ws://"+l.mock.String(), nil)
	if resp != nil {
		defer closeQuietly(resp.Body)
	}
	if err != nil {
		return false
	}
	defer closeQuietly(provider)
	if writeProvider(provider, config) != nil || s.draining.Load() {
		return false
	}
	attempted, err := writer.Claim(ctx)
	if err != nil {
		if attempted {
			retryLater(w, r)
		}
		return attempted
	}
	// From the first possible commit onward, never replay to Python.
	if writer.Err() != nil || s.draining.Load() {
		retryLater(w, r)
		return true
	}
	upgrader := websocket.Upgrader{HandshakeTimeout: 2 * time.Second}
	client, err := upgrader.Upgrade(w, r, nil)
	if err != nil {
		return true
	}
	run := liveRun{wall: s.wall, writer: writer, decoder: decoder, stream: stream, provider: provider, client: client}
	run.serve(r.Context(), s.directDrain, s.closeErrors.Inc)
	return true
}
