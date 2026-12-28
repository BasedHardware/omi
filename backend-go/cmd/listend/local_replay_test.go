package main

import (
	"bytes"
	"crypto/rand"
	"crypto/rsa"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"net/url"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	jose "github.com/go-jose/go-jose/v4"
	"github.com/go-jose/go-jose/v4/jwt"
	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type replayClock struct {
	base  time.Time
	delta atomic.Int64
	tick  chan time.Time
}

func (c *replayClock) Now() time.Time { return c.base.Add(time.Duration(c.delta.Load())) }
func (c *replayClock) After(d time.Duration) <-chan time.Time {
	if d == 10*time.Second {
		return c.tick
	}
	return time.After(d)
}

// Use the actual verifier, with a synthetic Firebase issuer and local TLS keys.
func signedReplay(t *testing.T, s *server, project, owner string) string {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	jwk := jose.JSONWebKey{Key: key, KeyID: "fixture", Algorithm: "RS256", Use: "sig"}
	keys := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		if encodeErr := json.NewEncoder(w).Encode(jose.JSONWebKeySet{Keys: []jose.JSONWebKey{jwk.Public()}}); encodeErr != nil {
			t.Error(encodeErr)
		}
	}))
	t.Cleanup(keys.Close)
	client := keys.Client()
	client.Timeout = time.Second
	s.verifier, err = firebaseauth.New(firebaseauth.Config{HTTPClient: client, Clock: s.wall, ProjectID: project, KeysURL: keys.URL})
	if err != nil {
		t.Fatal(err)
	}
	signer, err := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: jwk}, nil)
	if err != nil {
		t.Fatal(err)
	}
	now := s.wall.Now().Unix()
	token, err := jwt.Signed(signer).Claims(map[string]any{"iss": "https://securetoken.google.com/" + project, "aud": project, "sub": owner, "user_id": owner, "iat": now, "auth_time": now, "exp": now + 3600}).Serialize()
	if err != nil {
		t.Fatal(err)
	}
	return "Bearer " + token
}

type replayRig struct {
	docstoretest.Bench
	*server
	wallTime                 *replayClock
	header                   http.Header
	url, user, conv, session string
	mock                     chan *websocket.Conn
	proxied                  atomic.Int32
}

func (f *replayRig) read(t *testing.T, path string) map[string]any {
	t.Helper()
	snap, err := f.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func (f *replayRig) set(t *testing.T, path string, data map[string]any) {
	t.Helper()
	if _, err := f.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func newReplayRig(t *testing.T) *replayRig {
	t.Helper()
	return replayRigFor(t, "en")
}

func replayRigFor(t *testing.T, language string) *replayRig {
	t.Helper()
	f := &replayRig{Bench: docstoretest.Open(t), mock: make(chan *websocket.Conn, 8), wallTime: &replayClock{base: time.Now().UTC().Truncate(time.Microsecond), tick: make(chan time.Time, 1)}}
	project := strings.Split(f.Raw.Doc("a/b").Path, "/")[1]
	uid := redistest.Unique(t, "mobile")
	cid := strings.Split(batchPath, "client_conversation_id=")[1]
	f.user = "users/" + uid
	f.conv, f.session = f.user+"/conversations/"+cid, f.user+"/recording_sessions/recording"
	f.set(t, f.user, map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": true})
	f.set(t, f.conv, map[string]any{"live_producer_version": 1, "id": cid, "status": "in_progress", "started_at": policyNow(), "data_protection_level": "enhanced", "client_processing": true})
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		f.proxied.Add(1)
		ws, err := upgrade(w, req, "")
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		if err = ws.WriteMessage(websocket.TextMessage, []byte(req.URL.RequestURI())); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(proxy.Close)
	target, err := url.Parse(wsURL(proxy.URL))
	if err != nil {
		t.Fatal(err)
	}
	s, registry, err := newServer(config{upstream: *target, project: project}, nil)
	if err != nil || s.localLive != nil {
		t.Fatal("production installed replay")
	}
	f.server, s.wall = s, f.wallTime
	f.header = http.Header{"Authorization": {signedReplay(t, s, project, uid)}, "X-App-Platform": {"iOS"}, "X-Device-Id-Hash": {"abcde012"}}
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.Header.Get("Authorization") != "" || req.Header.Get("X-Device-Id-Hash") != "" || req.RequestURI != "/" {
			t.Error("client metadata forwarded")
		}
		conn, err := upgrade(w, req, "")
		if err != nil {
			t.Error(err)
			return
		}
		f.mock <- conn
	}))
	t.Cleanup(func() {
		provider.Close()
		close(f.mock)
		for conn := range f.mock {
			closeQuietly(conn)
		}
	})
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("OMI_DEPLOYMENT", "")
	body := strings.NewReplacer("2026-12-21T00:00:00Z", s.wall.Now().Format(time.RFC3339),
		"2026-12-21T01:00:00Z", s.wall.Now().Add(time.Hour).Format(time.RFC3339), "based-hardware", project, "omi-uc1", "(default)", `"prod"`, `"local"`).Replace(validPolicy)
	section := strings.Replace(replaySection, `"en"`, `"`+language+`"`, 1)
	pin, ok := loadPolicy(policyFixture(t, strings.Replace(body, "{", "{"+section, 1)), project, "(default)", s.wall.Now())
	if !ok {
		t.Fatal("fixture policy")
	}
	s.policy = pin
	var secret [32]byte
	rand.Read(secret[:])
	s.localLive = &localReplay{store: docstore.Config{Project: project, Emulator: os.Getenv("FIRESTORE_EMULATOR_HOST")},
		binding: listenlive.Binding{Owner: uid, Recording: "recording", Conversation: cid, Connection: "mobile", Origin: policyNow()},
		secret:  hex.EncodeToString(secret[:]), device: "ios_abcde012", mock: netip.MustParseAddrPort(provider.Listener.Addr().String())}
	edge := httptest.NewServer(s.routes(registry))
	f.url = edge.URL
	t.Cleanup(func() { s.startDrain(); edge.Close(); s.sessions.Wait() })
	return f
}

func readReplay(t *testing.T, ws *websocket.Conn, expected int) []byte {
	t.Helper()
	if err := ws.SetReadDeadline(time.Now().Add(5 * time.Second)); err != nil {
		t.Fatal(err)
	}
	kind, data, err := ws.ReadMessage()
	if err != nil || kind != expected {
		t.Fatalf("message type %d: %v", kind, err)
	}
	return data
}

func (f *replayRig) connect(t *testing.T, path string) (*websocket.Conn, *websocket.Conn) {
	t.Helper()
	c := dialRelay(t, f.url+path, f.header)
	if f.proxied.Load() != 0 {
		t.Fatal("unexpected proxy")
	}
	select {
	case p := <-f.mock:
		t.Cleanup(func() { closeQuietly(p) })
		cfg := readReplay(t, p, websocket.TextMessage)
		if bytes.Contains(cfg, []byte("api_key")) || !bytes.Contains(cfg, []byte("pcm_s16le")) || bytes.Contains(cfg, []byte(f.localLive.binding.Owner)) {
			t.Fatal("mock config")
		}
		if bytes.Contains(cfg, []byte("language_hints")) != (f.policy.policy.SonioxReplay.Language == "en") {
			t.Fatal("unexpected provider hints")
		}
		return c, p
	case <-time.After(3 * time.Second):
		t.Fatal("no mock provider")
		return nil, nil
	}
}

const firstWord = `{"tokens":[{"text":"Hello","start_ms":10,"end_ms":180,"speaker":1,"is_final":true},{"text":"<fin>","is_final":true}]}`
const lastWord = `{"tokens":[{"text":" world","start_ms":240,"end_ms":380,"speaker":1,"is_final":true}],"finished":true}`

func (f *replayRig) transcript(t *testing.T, want string) {
	t.Helper()
	row := f.read(t, f.conv)
	envelope, ok := row["transcript_segments"].(string)
	raw, err := crypt.New(f.localLive.secret).OpenProtectedJSON(f.localLive.binding.Owner, envelope)
	var data []map[string]any
	if !ok || err != nil || json.Unmarshal(raw, &data) != nil || len(data) != 1 || data[0]["text"] != want || data[0]["audio_capture_end"] == nil ||
		row["status"] != "in_progress" || row["client_processing"] != nil || row["home_content_invalidated"] != true {
		t.Fatal("incorrect encrypted projection")
	}
	home := f.user + "/episode_links/"
	control := f.read(t, home+"home_feed_control")
	if control["generation"] == nil || row["home_source_version"] == nil || control["ready"] != false || f.read(t, home+f.localLive.binding.Conversation)["home_dirty"] != true {
		t.Fatal("missing Home writes")
	}
}

func projection(t *testing.T, c *websocket.Conn, want string) {
	t.Helper()
	var lines []map[string]any
	raw := readReplay(t, c, websocket.TextMessage)
	if json.Unmarshal(raw, &lines) != nil || len(lines) != 1 || lines[0]["text"] != want || lines[0]["stt_provider"] != "soniox" ||
		bytes.Contains(raw, []byte("audio_capture_start")) || bytes.Contains(raw, []byte("_provider_word")) || bytes.Contains(raw, []byte("live_producer_token")) {
		t.Fatal("incorrect client projection")
	}
}

func expectClosed(t *testing.T, c *websocket.Conn, code int) {
	t.Helper()
	if err := c.SetReadDeadline(time.Now().Add(6 * time.Second)); err != nil {
		t.Fatal(err)
	}
	_, _, err := c.ReadMessage()
	var end *websocket.CloseError
	if !errors.As(err, &end) || end.Code != code {
		t.Fatalf("expected %d, got %v", code, err)
	}
}

func TestLiveHandlerFinalDrain(t *testing.T) {
	for _, mode := range []string{"disconnect", "pod"} {
		t.Run(mode, func(t *testing.T) {
			f := newReplayRig(t)
			b := f.localLive.binding
			redis := redistest.Open(t, os.Getenv)
			epoch := "listen:conv_epoch:" + b.Owner + ":" + b.Conversation
			if err := redis.SetEX(t.Context(), epoch, "synthetic:17", time.Minute); err != nil {
				t.Fatal(err)
			}
			c, p := f.connect(t, batchPath)
			state := []byte(`{"type":"client_state","foreground":true,"transcript_visible":true,"mobile_batch_capability_v1":true}`)
			send(t, c, websocket.TextMessage, state)
			f.wallTime.delta.Store(int64(10 * time.Second))
			f.wallTime.tick <- f.wallTime.Now()
			if !bytes.Contains(readReplay(t, p, websocket.TextMessage), []byte("keepalive")) {
				t.Fatal("idle ping")
			}
			lease := f.read(t, f.session)
			until, ok := lease["lease_expires_at"].(time.Time)
			if !ok || !until.Equal(f.wallTime.base.Add(310*time.Second)) {
				t.Fatal("not renewed")
			}
			pcm := bytes.Repeat([]byte{1, 0}, 16000)
			send(t, c, websocket.BinaryMessage, pcm[:3])
			send(t, c, websocket.TextMessage, state)
			send(t, c, websocket.BinaryMessage, pcm[3:])
			if !bytes.Equal(readReplay(t, p, websocket.BinaryMessage), pcm[:2]) || !bytes.Equal(readReplay(t, p, websocket.BinaryMessage), pcm[2:]) {
				t.Fatal("changed PCM")
			}
			send(t, p, websocket.TextMessage, []byte(`{"tokens":`))
			send(t, p, websocket.TextMessage, []byte(firstWord))
			projection(t, c, "Hello")
			f.transcript(t, "Hello")
			send(t, c, websocket.TextMessage, []byte(`{"type":"finalization_reason","reason":"user_stop"}`))
			if mode == "pod" {
				f.startDrain()
			} else {
				closeQuietly(c)
			}
			if len(readReplay(t, p, websocket.TextMessage)) != 0 {
				t.Fatal("missing end marker")
			}
			send(t, p, websocket.TextMessage, []byte(lastWord))
			if mode == "pod" {
				projection(t, c, "Hello world")
				expectClosed(t, c, websocket.CloseServiceRestart)
			}
			expectClosed(t, p, websocket.CloseNormalClosure)
			f.sessions.Wait()
			f.transcript(t, "Hello world")
			if f.read(t, f.conv)["live_transcript_replay_receipt"] == nil || f.read(t, f.session)["lifecycle_phase"] != "in_progress" || f.proxied.Load() != 0 {
				t.Fatal("lost receipt or changed authority")
			}
			if value, found, err := redis.Get(t.Context(), epoch); err != nil || !found || value != "synthetic:17" {
				t.Fatal("changed epoch")
			}
		})
	}
}

func TestLiveHandlerRejectsBeforeClaim(t *testing.T) {
	f := newReplayRig(t)
	proxy := func(path string, h http.Header) {
		t.Helper()
		c := dialRelay(t, f.url+path, h)
		if string(readReplay(t, c, websocket.TextMessage)) != path {
			t.Fatal("proxy changed request")
		}
		closeQuietly(c)
		f.sessions.Wait()
		if f.Exists(t, f.session) || f.read(t, f.conv)["external_data"] != nil {
			t.Fatal("proxy after claim")
		}
	}
	for _, path := range []string{strings.Replace(batchPath, "language=en", "language=multi", 1), batchPath + "&audio_custody=1", batchPath + "&capture_receipts=1", batchPath + "&uid=other",
		batchPath + "&stt_service=other", batchPath + "&source=omi", strings.Replace(batchPath, "/v4/listen", "/v4/web/listen", 1)} {
		proxy(path, f.header)
	}
	for key, value := range map[string]string{"Authorization": "Bearer invalid", "X-Device-Id-Hash": "abcd1234", "X-Byok-Soniox": "fixture", "X-App-Platform": "web"} {
		h := f.header.Clone()
		h.Set(key, value)
		proxy(batchPath, h)
	}
	original := *f.localLive
	f.localLive.binding.Owner = "wrong"
	proxy(batchPath, f.header)
	*f.localLive = original
	f.localLive.mock = netip.MustParseAddrPort("192.0.2.1:443")
	proxy(batchPath, f.header)
	if len(f.mock) != 0 {
		t.Fatal("unsupported request dialed provider")
	}
	redirect := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "http://"+original.mock.String(), http.StatusTemporaryRedirect)
	}))
	defer redirect.Close()
	f.localLive.mock = netip.MustParseAddrPort(redirect.Listener.Addr().String())
	proxy(batchPath, f.header)
	if len(f.mock) != 0 {
		t.Fatal("mock redirect followed")
	}
	*f.localLive = original
	row := f.read(t, f.conv)
	delete(row, "live_producer_version")
	f.set(t, f.conv, row)
	proxy(batchPath, f.header)
	row["live_producer_version"] = 1
	f.set(t, f.conv, row)
	f.set(t, f.user, map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": false})
	proxy(batchPath, f.header)
	before := len(f.mock)
	if err := os.WriteFile(f.policy.path, []byte("{}"), 0600); err != nil {
		t.Fatal(err)
	}
	proxy(batchPath, f.header)
	if len(f.mock) != before {
		t.Fatal("rotated policy dialed mock")
	}
}

func TestLiveHandlerFencedAfterClaim(t *testing.T) {
	for _, mode := range []string{"superseded", "deleting", "privacy", "policy", "timeout", "provider"} {
		t.Run(mode, func(t *testing.T) {
			f := newReplayRig(t)
			c, p := f.connect(t, batchPath)
			send(t, c, websocket.BinaryMessage, make([]byte, 32000))
			readReplay(t, p, websocket.BinaryMessage)
			switch mode {
			case "superseded":
				l := *f.localLive
				predecessor, ok := f.read(t, f.session)["live_producer_token"].(string)
				if !ok {
					t.Fatal("no producer")
				}
				l.binding.Predecessor = predecessor
				next, err := listenlive.OpenReplay(t.Context(), l.store, l.binding, l.secret, f.wall, *f.policy.policy.SonioxReplay, f.policy.current)
				if err != nil {
					t.Fatal(err)
				}
				defer closeQuietly(next)
				if err := next.Bind(t.Context()); err != nil {
					t.Fatal(err)
				}
				send(t, p, websocket.TextMessage, []byte(firstWord))
			case "deleting":
				f.set(t, "account_deletions/"+f.localLive.binding.Owner, map[string]any{"wipe_status": "pending_deletion"})
				send(t, p, websocket.TextMessage, []byte(firstWord))
			case "privacy":
				f.set(t, f.user, map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": false})
				f.wallTime.tick <- f.wallTime.Now()
			case "policy":
				if err := os.WriteFile(f.policy.path, []byte("{}"), 0600); err != nil {
					t.Fatal(err)
				}
				send(t, p, websocket.TextMessage, []byte(firstWord))
			case "timeout":
				f.startDrain()
				if len(readReplay(t, p, websocket.TextMessage)) != 0 {
					t.Fatal("missing end")
				}
			case "provider":
				send(t, p, websocket.TextMessage, []byte(`{"error_code":500}`))
			}
			expectClosed(t, c, websocket.CloseTryAgainLater)
			f.sessions.Wait()
			if f.proxied.Load() != 0 || f.read(t, f.conv)["transcript_segments"] != nil || f.read(t, f.session)["lifecycle_phase"] != "in_progress" ||
				f.Exists(t, f.user+"/episode_links/home_feed_control") {
				t.Fatal("crossed admission or persistence fence")
			}
		})
	}
}

func TestLocalReplayContinuesAfterIgnoredPythonControls(t *testing.T) {
	var trace struct {
		Normal struct {
			Controls []string `json:"controls"`
		} `json:"normal"`
	}
	data, err := os.ReadFile("testdata/relay.json")
	if err != nil || json.Unmarshal(data, &trace) != nil || len(trace.Normal.Controls) != 13 {
		t.Fatal("missing recorded control sequence", err)
	}
	f := newReplayRig(t)
	client, provider := f.connect(t, batchPath)
	for _, text := range trace.Normal.Controls {
		send(t, client, websocket.TextMessage, []byte(text))
	}
	pcm := bytes.Repeat([]byte{16, 0}, 16000)
	send(t, client, websocket.BinaryMessage, pcm)
	if !bytes.Equal(readReplay(t, provider, websocket.BinaryMessage), pcm) {
		t.Fatal("provider did not receive the next audio unchanged")
	}
	closeQuietly(client)
	if len(readReplay(t, provider, websocket.TextMessage)) != 0 {
		t.Fatal("missing provider end marker")
	}
	send(t, provider, websocket.TextMessage, []byte(`{"finished":true}`))
	expectClosed(t, provider, websocket.CloseNormalClosure)
}

func TestLocalReplayStillStopsAtValidCheckpoint(t *testing.T) {
	t.Parallel()
	for _, version := range []string{"1", "1.0", "true"} {
		for _, id := range []string{"123e4567-e89b-42d3-a456-426614174000", "123E-4567E89B-42D3-A456-426614174000"} {
			control := `{"extra":1e400,"type":"end_checkpoint","version":` + version + `,"end_id":"` + id + `"}`
			if replayAdvisory([]byte(control)) {
				t.Fatal("cannot skip a checkpoint that needs a receipt")
			}
		}
	}
	for _, control := range []string{
		`{"type":"end_checkpoint","version":1,"end_id":"123e4567-e89b-42d3-a456-426614174000","through_s":NaN}`,
		`{"type":"end_checkpoint","version":1,"end_id":"+23e4567-e89b-42d3-a456-426614174000"}`,
	} {
		if replayAdvisory([]byte(control)) {
			t.Fatal("skipped a checkpoint that Python accepts", control)
		}
	}
}
