package main

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenws"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

const listenPath = "/v4/listen"

type dialRefusal struct {
	status       int
	lep1         bool
	authRejected bool
}

type server struct {
	upstream       url.URL
	percent        float64
	wall           clock.Clock
	model          *silero.Model
	verifier       *firebaseauth.Verifier
	shadow         *firebaseauth.Shadow
	active         *prometheus.GaugeVec
	refusedControl prometheus.Counter
	closeErrors    prometheus.Counter
	draining       atomic.Bool
	drain          <-chan struct{}
	drainJitter    time.Duration
	sessions       sync.WaitGroup
	sessionLock    sync.Mutex
}

func (s *server) ready(w http.ResponseWriter, _ *http.Request) {
	if s.draining.Load() {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func (s *server) listen(w http.ResponseWriter, r *http.Request) {
	key, keyErr := base64.StdEncoding.DecodeString(r.Header.Get("Sec-WebSocket-Key"))
	if r.Method != http.MethodGet || !websocket.IsWebSocketUpgrade(r) ||
		r.Header.Get("Sec-WebSocket-Version") != "13" || keyErr != nil || len(key) != 16 {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	if !s.startSession() {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	defer s.sessions.Done()

	token := bearer(r.Header.Get("Authorization"))
	admission, q := s.admit(r, token)
	var audio *listen.EdgeAudio
	if admission == rules.AdmitEdge {
		decoder, err := opusdec.New(q.Codec, q.SampleRate)
		if err != nil {
			retryLater(w, r)
			return
		}
		defer closeQuietly(decoder)
		audio = &listen.EdgeAudio{Rate: q.SampleRate, Decoder: decoder}
		if q.SampleRate == 16000 && s.model != nil {
			audio.VAD = s.model.Stream()
		}
	}
	mode := admission.String()
	observe, finish := s.observeAuth(r.Context(), token, r.URL.Path)
	var verdict firebaseauth.PythonOutcome
	defer func() { finish(verdict) }()
	upstream, refusal, err := s.dial(r, audio != nil)
	if refusal.lep1 && audio != nil {
		audio = nil
		mode = "edge_refused"
		upstream, refusal, err = s.dial(r, false)
	}
	if err != nil {
		verdict = writeDialRefusal(w, r, refusal, observe != nil)
		return
	}

	client, err := upgrade(w, r, upstream.Subprotocol())
	if err != nil {
		closeQuietly(upstream)
		return
	}
	ctx, stop := context.WithCancel(r.Context())
	defer stop()
	go s.drainSession(ctx, stop)
	gauge := s.active.WithLabelValues(mode)
	gauge.Inc()
	defer gauge.Dec()
	listen.Relay(ctx, s.wall, listenws.New(client, s.wall, nil, s.closeErrors.Inc),
		listenws.New(upstream, s.wall, observe, s.closeErrors.Inc),
		audio, s.refusedControl.Inc)
}

func writeDialRefusal(w http.ResponseWriter, r *http.Request, refusal dialRefusal, shadow bool) firebaseauth.PythonOutcome {
	if refusal.status == 0 {
		retryLater(w, r)
		return 0
	}
	w.WriteHeader(refusal.status)
	if !refusal.authRejected || !shadow {
		return 0
	}
	// Deliver the refusal while the bounded shadow comparison finishes.
	if err := http.NewResponseController(w).Flush(); err != nil {
		slog.Debug("listen auth refusal flush failed")
	}
	return firebaseauth.PythonRejected
}

func (s *server) admit(r *http.Request, token string) (rules.Admission, rules.Query) {
	if r.URL.Path != listenPath {
		return rules.PassCohort, rules.Query{}
	}
	q := rules.ParseQuery(r.URL.RawQuery)
	sub, ok := firebaseauth.ExtractUnverifiedSubject(token)
	return rules.Admit(&q, ok && listen.InCohort(sub, s.percent)), q
}

func bearer(value string) string {
	_, token, ok := strings.Cut(value, " ")
	if ok && !strings.Contains(token, " ") {
		return token
	}
	return ""
}

func (s *server) dial(r *http.Request, edge bool) (*websocket.Conn, dialRefusal, error) {
	target := s.upstream
	target.Path, target.RawQuery, target.ForceQuery = r.URL.Path, r.URL.RawQuery, r.URL.ForceQuery
	header := upstreamHeaders(r.Header)
	if s.verifier != nil && r.URL.Path == listenPath {
		header.Set("X-Omi-Edge-Auth-Shadow", "1")
	}
	if edge {
		var id [16]byte
		if _, err := rand.Read(id[:]); err != nil {
			return nil, dialRefusal{}, err
		}
		header.Set("X-Omi-Edge", "lep1")
		header.Set("X-Omi-Edge-Session", hex.EncodeToString(id[:]))
	}
	dialer := websocket.Dialer{HandshakeTimeout: 5 * time.Second, Subprotocols: websocket.Subprotocols(r)}
	conn, resp, err := dialer.DialContext(r.Context(), target.String(), header)
	if err != nil && resp != nil {
		defer closeQuietly(resp.Body)
		forbidden := resp.StatusCode == http.StatusForbidden
		return nil, dialRefusal{
			status:       resp.StatusCode,
			lep1:         forbidden && resp.Header.Get("X-Omi-Edge-Refused") == "lep1",
			authRejected: forbidden && resp.Header.Get("X-Omi-Edge-Auth-Verdict") == "rejected",
		}, err
	}
	return conn, dialRefusal{}, err
}

// Copy end-to-end headers, including Python's BYOK and auth context.
func upstreamHeaders(source http.Header) http.Header {
	header := source.Clone()
	for _, field := range header.Values("Connection") {
		for token := range strings.SplitSeq(field, ",") {
			header.Del(strings.TrimSpace(token))
		}
	}
	for name := range header {
		key := strings.ToLower(name)
		if strings.HasPrefix(key, "sec-websocket-") || strings.HasPrefix(key, "x-forwarded-") ||
			strings.HasPrefix(key, "x-omi-edge") {
			delete(header, name)
		}
	}
	for _, key := range []string{
		"Connection", "Keep-Alive", "Proxy-Authenticate", "Proxy-Authorization", "Proxy-Connection",
		"TE", "Trailer", "Transfer-Encoding", "Upgrade", "Forwarded", "X-Omi-Via-Lb",
	} {
		header.Del(key)
	}
	return header
}

func (s *server) startSession() bool {
	s.sessionLock.Lock()
	defer s.sessionLock.Unlock()
	if s.draining.Load() {
		return false
	}
	s.sessions.Add(1)
	return true
}

func (s *server) startDrain() {
	s.sessionLock.Lock()
	defer s.sessionLock.Unlock()
	s.draining.Store(true)
}

func upgrade(w http.ResponseWriter, r *http.Request, subprotocol string) (*websocket.Conn, error) {
	header := make(http.Header)
	if subprotocol != "" {
		header.Set("Sec-WebSocket-Protocol", subprotocol)
	}
	// The client may be a browser with an Origin. Python's authentication is
	// authoritative and the relay forwards Origin to its upstream.
	upgrader := websocket.Upgrader{
		HandshakeTimeout: 5 * time.Second,
		CheckOrigin:      func(*http.Request) bool { return true },
	}
	return upgrader.Upgrade(w, r, header)
}

func retryLater(w http.ResponseWriter, r *http.Request) {
	client, err := upgrade(w, r, "")
	if err != nil {
		return
	}
	defer closeQuietly(client)
	if err := client.WriteControl(websocket.CloseMessage,
		websocket.FormatCloseMessage(websocket.CloseTryAgainLater, "retry later"), time.Now().Add(time.Second)); err != nil {
		slog.Debug("listen retry close could not be sent")
	}
}

func closeQuietly(transport io.Closer) {
	if err := transport.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
		slog.Debug("listen transport close failed")
	}
}

func (s *server) drainSession(ctx context.Context, cancel context.CancelFunc) {
	select {
	case <-ctx.Done():
		return
	case <-s.drain:
	}
	jitter := time.Duration(0)
	if s.drainJitter > 0 {
		n, err := rand.Int(rand.Reader, big.NewInt(int64(s.drainJitter)))
		if err == nil {
			jitter = time.Duration(n.Int64())
		}
	}
	timer := time.NewTimer(jitter)
	defer timer.Stop()
	select {
	case <-ctx.Done():
	case <-timer.C:
		cancel()
	}
}

func (s *server) observeAuth(ctx context.Context, token, path string) (func(listen.Message, *rules.Peer), func(firebaseauth.PythonOutcome)) {
	if s.verifier == nil || path != listenPath {
		return nil, func(firebaseauth.PythonOutcome) {}
	}
	verifyCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	result := make(chan firebaseauth.EdgeOutcome, 1)
	go func() {
		_, err := s.verifier.Verify(verifyCtx, token)
		result <- firebaseauth.EdgeOutcomeOf(err)
	}()
	var python firebaseauth.PythonOutcome
	var once sync.Once
	observe := func(message listen.Message, peer *rules.Peer) {
		if peer != nil {
			if known, ok := firebaseauth.PythonOutcomeOfClose(int(peer.Code)); ok {
				once.Do(func() { python = known })
			}
		} else if message.Text && admitted(message.Data) {
			once.Do(func() { python = firebaseauth.PythonAccepted })
		}
	}
	return observe, func(handshake firebaseauth.PythonOutcome) {
		defer cancel()
		if handshake != 0 {
			python = handshake
		}
		if python == 0 {
			return
		}
		edge := <-result
		s.shadow.Record(edge, python)
	}
}

func admitted(data []byte) bool {
	var status struct {
		Type string `json:"type"`
	}
	return json.Unmarshal(data, &status) == nil && status.Type == "service_status"
}
