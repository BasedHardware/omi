package main

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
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

type vadModel interface {
	Stream() *silero.Stream
	Close()
}

type server struct {
	reconnect     *reconnectMetrics
	census        [classCount]occupancy
	directPercent float64
	policy        policyPin
	// Installed only when custody, policy and pusher are configured together.
	localLive      *localReplay // Injected by loopback tests only.
	prepareBatch   batchFactory
	upstream       url.URL
	percent        float64
	wall           clock.Clock
	model          vadModel
	verifier       *firebaseauth.Verifier
	shadow         *firebaseauth.Shadow
	active         *prometheus.GaugeVec
	refusedControl prometheus.Counter
	closeErrors    prometheus.Counter
	draining       atomic.Bool
	drain          <-chan struct{}
	directDrain    chan struct{}
	drainJitter    time.Duration
	sessions       sync.WaitGroup
	sessionLock    sync.Mutex
}

func (s *server) ready(w http.ResponseWriter, _ *http.Request) {
	if s.draining.Load() || (s.directPercent > 0 && !s.directAvailable()) {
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
	if s.tryLocalReplay(w, r, token) || s.tryBatch(w, r, token) {
		return
	}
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
	observer := s.observeAuth(r.Context(), token, r.URL.Path)
	if observer != nil {
		defer observer.finish()
	}
	upstream, refusal, err := s.dial(r, audio != nil)
	if refusal.lep1 && audio != nil {
		audio = nil
		mode = "edge_refused"
		upstream, refusal, err = s.dial(r, false)
	}
	if err != nil {
		outcome := writeDialRefusal(w, r, refusal, observer != nil)
		if observer != nil && outcome != 0 {
			observer.observe(0, outcome)
			// The refusal has been flushed. Allow verification to finish.
			<-observer.done
		}
		return
	}

	// /v4/listen resolves get_current_user_uid_ws_listen before accept().
	// Later policy closes (including 1008) do not reject the token.
	if observer != nil {
		observer.observe(0, firebaseauth.PythonAccepted)
	}
	client, err := upgrade(w, r, upstream.Subprotocol())
	if err != nil {
		closeQuietly(upstream)
		return
	}
	defer s.track(mode, proxyClass(r, token))()
	ctx, stop := context.WithCancel(r.Context())
	defer stop()
	s.observeReconnect(r.Header)
	go s.drainSession(ctx, stop, s.drain)
	listen.Relay(ctx, s.wall, listenws.New(client, s.wall, s.closeErrors.Inc),
		listenws.New(upstream, s.wall, s.closeErrors.Inc),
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
	dialer := websocket.Dialer{HandshakeTimeout: 5 * time.Second, Subprotocols: websocket.Subprotocols(r), EnableCompression: true}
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
	// Begin direct jitter when readiness drops. A pending upload and
	// a separate seal can then both fit within the termination allowance.
	if !s.draining.Swap(true) && s.directDrain != nil {
		close(s.directDrain)
	}
}

func upgrade(w http.ResponseWriter, r *http.Request, subprotocol string) (*websocket.Conn, error) {
	header := make(http.Header)
	if subprotocol != "" {
		header.Set("Sec-WebSocket-Protocol", subprotocol)
	}
	// The client may be a browser with an Origin. Python's authentication is
	// authoritative and the relay forwards Origin to its upstream.
	// Python's listen negotiated permessage-deflate; without it client egress ran ~6x larger.
	upgrader := websocket.Upgrader{
		HandshakeTimeout:  5 * time.Second,
		CheckOrigin:       func(*http.Request) bool { return true },
		EnableCompression: true,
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

func (s *server) drainSession(ctx context.Context, cancel context.CancelFunc, drain <-chan struct{}) {
	select {
	case <-ctx.Done():
		return
	case <-drain:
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

// A handshake ends on the second verdict, timeout, or disconnect.
// Zero denotes a pending verdict. Only the first terminal event wins.
type handshakeObserver struct {
	mu     sync.Mutex
	edge   firebaseauth.EdgeOutcome
	python firebaseauth.PythonOutcome
	shadow *firebaseauth.Shadow
	cancel context.CancelFunc
	done   chan struct{}
}

func (s *server) observeAuth(ctx context.Context, token, path string) *handshakeObserver {
	if s.verifier == nil || path != listenPath {
		return nil
	}
	verifyCtx, cancel := context.WithTimeout(ctx, 3*time.Second)
	o := &handshakeObserver{shadow: s.shadow, cancel: cancel, done: make(chan struct{})}
	context.AfterFunc(verifyCtx, o.finish)
	go func() {
		_, err := s.verifier.Verify(verifyCtx, token)
		if verifyCtx.Err() == nil {
			o.observe(firebaseauth.EdgeOutcomeOf(err), 0)
		}
	}()
	return o
}

func (o *handshakeObserver) observe(edge firebaseauth.EdgeOutcome, python firebaseauth.PythonOutcome) {
	o.mu.Lock()
	defer o.mu.Unlock()
	if o.cancel == nil {
		return
	}
	if edge != 0 {
		o.edge = edge
	}
	if python != 0 {
		o.python = python
	}
	if o.edge != 0 && o.python != 0 {
		o.shadow.Record(o.edge, o.python)
		o.finishLocked()
	}
}

func (o *handshakeObserver) finish() {
	o.mu.Lock()
	defer o.mu.Unlock()
	if o.cancel != nil {
		o.finishLocked()
	}
}

func (o *handshakeObserver) finishLocked() {
	o.cancel()
	o.cancel = nil
	close(o.done)
}
