package listenbatch

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

const (
	cid      = "119b5e95-98d8-4681-bc43-534c33559aab"
	sid      = "5f221406-3a44-4e04-a436-adda1c52644a"
	sourceID = "307f95ce-4bda-4139-88e9-85995fc2b8de"
)

type object struct {
	meta gcs.Object
	data []byte
}
type bucket struct {
	mu                        sync.Mutex
	objects                   map[string]object
	pinned, creates           int
	failManifest, wrongDigest bool
	afterMedia                func()
}

func (b *bucket) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	b.mu.Lock()
	defer b.mu.Unlock()
	var o object
	if r.Method == http.MethodPost {
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if err != nil || r.URL.Query().Get("ifGenerationMatch") != "0" {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		parts := multipart.NewReader(r.Body, params["boundary"])
		head, err := parts.NextPart()
		if err != nil || json.NewDecoder(head).Decode(&o.meta) != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		data, err := parts.NextPart()
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		o.data, err = io.ReadAll(data)
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if b.failManifest && strings.HasPrefix(o.meta.Name, "audio-outbox/") {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		if _, exists := b.objects[o.meta.Name]; exists {
			w.WriteHeader(http.StatusPreconditionFailed)
			return
		}
		b.creates++
		o.meta.Size = uint64(len(o.data))
		o.meta.Generation = int64(100 + b.creates)
		o.meta.Bucket = strings.Split(strings.Split(r.URL.Path, "/b/")[1], "/")[0]
		b.objects[o.meta.Name] = o
		if b.afterMedia != nil && strings.HasPrefix(o.meta.Name, "raw-live/") {
			b.afterMedia()
		}
	} else {
		_, name, _ := strings.Cut(r.URL.Path, "/o/")
		var found bool
		o, found = b.objects[name]
		if !found {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if gen := r.URL.Query().Get("generation"); gen != "" {
			if gen != strconv.FormatInt(o.meta.Generation, 10) || r.URL.Query().Get("ifGenerationMatch") != gen {
				w.WriteHeader(http.StatusPreconditionFailed)
				return
			}
			if r.Method == http.MethodDelete {
				delete(b.objects, name)
				w.WriteHeader(http.StatusNoContent)
				return
			}
			b.pinned++
			if b.wrongDigest {
				o.meta.Metadata = map[string]string{"sha256": "wrong"}
			}
		}
	}
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(o.meta); err != nil {
		return
	}
}

type mobile struct {
	fixture
	svc           Service
	req           Request
	bucket        *bucket
	storageClient *http.Client
	projection    chan pushd.Frame
}

func newMobile(t *testing.T) mobile {
	t.Helper()
	return mobileFixture(t, false)
}
func mobileFixture(t *testing.T, restart bool) mobile {
	t.Helper()
	f := seed(t)
	c, r, j := f.read(t, f.conv), f.read(t, f.session), f.read(t, f.job)
	f.conv, f.session = f.user+"/conversations/"+cid, f.user+"/recording_sessions/"+sid
	f.job = "conversation_finalization_jobs/" + finalization.QuietID(finalization.Ref{Owner: f.binding.Owner, ID: cid})
	c["id"], c["client_device_id"], c["listen_quiet_timeout_seconds"] = cid, "ios_abcdef01", 120.0
	ext := get[row](c, "external_data")
	ext["recording_origin_id"], ext["recording_session_id"] = sid, sid
	state := get[row](c, field)
	state["origin_id"], state["recording_session_id"] = sid, sid
	r["recording_session_id"], r["conversation_id"], r["lifecycle_sequence"], r["lifecycle_version"] = sid, cid, 7, 1
	j["conversation_id"], j["quiet_timeout_seconds"] = cid, 120.0
	f.set(t, f.conv, c)
	f.set(t, f.session, r)
	f.set(t, f.job, j)
	b := &bucket{objects: map[string]object{}}
	gs := httptest.NewServer(b)
	t.Cleanup(gs.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(gs.URL+"/"), option.WithHTTPClient(gs.Client()))
	if err != nil {
		t.Fatal(err)
	}
	frames := make(chan pushd.Frame, 10)
	ps := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/trigger/listen" || r.Header.Get("X-Pusher-Secret") != "test-only" || r.URL.Query().Get("uid") != f.binding.Owner || r.URL.Query().Get("audio_timeline") != "2" {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		up := websocket.Upgrader{}
		ws, upgradeErr := up.Upgrade(w, r, nil)
		if upgradeErr != nil {
			t.Error(upgradeErr)
			return
		}
		defer func() { observeClose(ws.Close()) }()
		if ackErr := ws.WriteMessage(websocket.BinaryMessage, pushd.AudioTimelineAckFrame()); ackErr != nil {
			t.Error(ackErr)
			return
		}
		for {
			_, msg, readErr := ws.ReadMessage()
			if readErr != nil {
				return
			}
			parsed, parseErr := pushd.ParseFrame(msg)
			if parseErr != nil {
				t.Error(parseErr)
				return
			}
			frames <- parsed
			if restart && parsed.Op == pushd.OpAudio {
				observeClose(ws.WriteMessage(websocket.CloseMessage, websocket.FormatCloseMessage(websocket.CloseServiceRestart, "restart")))
				return
			}
		}
	}))
	t.Cleanup(ps.Close)
	endpoint, err := url.Parse("ws" + strings.TrimPrefix(ps.URL, "http") + "/v1/trigger/listen")
	if err != nil {
		t.Fatal(err)
	}
	return mobile{fixture: f, bucket: b, projection: frames, storageClient: gs.Client(),
		svc: Service{Docs: f.Store, CheckCommitted: func(_ context.Context, uid, id string) (bool, error) {
			return f.Exists(t, "users/"+uid+"/deleted_conversations/"+id), nil
		}, Redis: f.redis, Objects: client.Objects, Bucket: "private", Regional: "regional", RegionalPercent: 100, Codec: crypt.New(strings.Repeat("a", 32)), Clock: clock.Fixed{T: now}, Grace: time.Minute, Missed: f.missed, Pusher: *endpoint, Secret: "test-only"},
		req: Request{UID: f.binding.Owner, Platform: "ios", DeviceHash: "abcdef01", Origin: sid, Source: "omi", Timeout: 120 * time.Second, Shared: true}}
}

type socket struct {
	peer
	messages []listen.Message
	sent     [][]byte
	pcm      []byte
}

func (s *socket) Receive(session listen.Session) (listen.Message, *rules.Peer) {
	if len(s.messages) == 0 {
		return s.peer.Receive(session)
	}
	m := s.messages[0]
	s.messages = s.messages[1:]
	return m, nil
}
func (s *socket) Send(_ listen.Session, m listen.Message) error {
	s.sent = append(s.sent, m.Data)
	return nil
}
func (s *socket) Decode(_, _ []byte) ([]byte, error) { return s.pcm, nil }

func (m mobile) prepare(t *testing.T) listen.Batch {
	t.Helper()
	batch, ok := m.svc.Prepare(t.Context(), m.req)
	if !ok {
		t.Fatal("prepared recording was refused")
	}
	if get[row](m.read(t, m.conv), field)["token"] != "old" {
		t.Fatal("read-only admission claimed a producer")
	}
	return batch
}

func runMobile(t *testing.T, b listen.Batch) *socket {
	t.Helper()
	return runPacket(t, b, true)
}

func runPacket(t *testing.T, b listen.Batch, stop bool) *socket {
	t.Helper()
	data, err := os.ReadFile("../opusdec/testdata/silence_16k_20ms.json")
	var golden struct {
		Frames []struct {
			In  []byte `json:"in"`
			Out []byte `json:"out"`
		} `json:"frames"`
	}
	if err != nil || json.Unmarshal(data, &golden) != nil || len(golden.Frames) == 0 {
		t.Fatal("missing Opus parity vector")
	}
	raw := golden.Frames[0].In
	claim := `{"type":"capture_evidence_frame","version":1,"capture_root":"` + sourceID + `","clock_epoch":4,"source_frame":27,"byte_length":8}`
	s := &socket{pcm: golden.Frames[0].Out, messages: []listen.Message{{Text: true, Data: []byte(claim)}, {Data: raw}, {Text: true, Data: []byte(`{"type":"finalization_reason","reason":"user_stop"}`)}}}
	if !stop {
		s.messages[2].Data = []byte(`{"type":"end_checkpoint","end_id":"` + sourceID + `"}`)
	}
	b.Audio = listen.EdgeAudio{Rate: rate, Decoder: s}
	b.Run(t.Context(), frozen{clock.Fixed{T: now}}, s)
	return s
}

func TestBatchMobileOriginalReceiptAndProjection(t *testing.T) {
	m := newMobile(t)
	s := runMobile(t, m.prepare(t))
	if s.side.Code != 1000 || len(s.sent) != 4 {
		t.Fatalf("close %v, events %d", s.side, len(s.sent))
	}
	var event struct {
		Type    string  `json:"type"`
		Client  string  `json:"client_session_id"`
		Session string  `json:"recording_session_id"`
		Frames  []frame `json:"frames"`
		Receipt row     `json:"receipt"`
	}
	if err := json.Unmarshal(s.sent[3], &event); err != nil {
		t.Fatal(err)
	}
	if event.Type != "audio_custody" || event.Client != sid || event.Session != sid || len(event.Frames) != 1 || event.Frames[0].Source == nil || event.Frames[0].Source.Ordinal != 27 {
		t.Fatal("missing mobile proof")
	}
	b := m.bucket
	b.mu.Lock()
	defer b.mu.Unlock()
	receipt := event.Receipt
	media, manifest := b.objects[get[string](receipt, "path")], b.objects[get[string](receipt, "manifest_path")]
	if b.pinned != 2 || b.creates != 2 || media.meta.Bucket != "regional" || manifest.meta.Bucket != "regional" || media.meta.Metadata["receipt_root"] != sourceID {
		t.Fatal("missing pinned generations or shared receipt index")
	}
	open := func(o object) []byte {
		data, n, err := m.svc.Codec.OpenAudioChunk(m.req.UID, o.data)
		if err != nil || n != len(o.data) {
			t.Fatal("invalid encrypted object")
		}
		return data
	}
	raw, payload := open(media), open(manifest)
	if binary.LittleEndian.Uint32(raw) != 8 || len(raw) != 12 || digest(raw[4:]) != event.Frames[0].Digest || digest(raw) != receipt["sha256"] || digest(payload) != receipt["manifest_sha256"] {
		t.Fatal("receipt did not bind original bytes")
	}
	for _, op := range []pushd.Opcode{pushd.OpConversationID, pushd.OpAudio} {
		select {
		case msg := <-m.projection:
			if msg.Op != op || op == pushd.OpConversationID && msg.ConversationID != cid || op == pushd.OpAudio && (digest(msg.Audio.PCM) != receipt["pcm_sha256"] || msg.Audio.Start != receipt["start"]) {
				t.Fatal("pusher projection differs from receipt")
			}
		case <-time.After(time.Second):
			t.Fatal("no projection")
		}
	}
	key, err := json.Marshal([]string{m.req.UID, cid})
	if err != nil {
		t.Fatal(err)
	}
	if !m.Exists(t, "record_projection_rebuild_jobs/"+digest(key)) || get[row](m.read(t, m.conv), field)["phase"] != "ended" {
		t.Fatal("missing repair debt or disconnect")
	}
	if python := os.Getenv("LISTEND_TEST_PYTHON"); python != "" {
		cmd := exec.CommandContext(t.Context(), python, "testdata/receipt.py")
		cmd.Stdin = bytes.NewReader(bytes.Join([][]byte{payload, s.sent[3], []byte(base64.StdEncoding.EncodeToString(raw))}, []byte("\n")))
		if out, runErr := cmd.CombinedOutput(); runErr != nil {
			t.Fatalf("Python receipt compatibility %v: %s", runErr, out)
		}
	}
}

func TestBatchMobileNeverAcknowledgesPartialCustody(t *testing.T) {
	for _, key := range []string{"manifest", "digest", "revoked", "race", "hold", "tombstone", "pusher"} {
		t.Run(key, func(t *testing.T) {
			m := newMobile(t)
			b := m.prepare(t)
			switch key {
			case "manifest":
				m.bucket.failManifest = true
			case "digest":
				m.bucket.wrongDigest = true
			case "pusher":
				m.svc.Secret = "denied"
				b = m.prepare(t)
			case "revoked", "tombstone":
				target := m.privacy
				if key == "tombstone" {
					target = m.user + "/deleted_conversations/" + cid
				}
				m.bucket.afterMedia = func() {
					if _, err := m.Raw.Doc(target).Set(t.Context(), row{"generation": 4, "blocked": true}); err != nil {
						t.Error(err)
					}
				}
			case "race":
				c := m.read(t, m.conv)
				get[row](c, field)["token"] = "other"
				m.set(t, m.conv, c)
			case "hold":
				m.set(t, "legal_hold_deletion_gates/"+m.req.UID, row{"id": "busy"})
			}
			s := runMobile(t, b)
			m.bucket.mu.Lock()
			defer m.bucket.mu.Unlock()
			if key == "tombstone" && (m.bucket.creates != 1 || len(m.bucket.objects) != 0) {
				t.Fatal("did not erase exact generation raced by tombstone")
			}
			if key == "manifest" || key == "digest" || key == "pusher" {
				state := get[row](m.read(t, m.conv), field)
				if state["drained"] != false || state["phase"] != "active" || get[time.Time](state, "lease_expires_at").After(now) || get[time.Time](m.read(t, m.session), "lease_expires_at").After(now) {
					t.Fatal("failure left active lease or false drain")
				}
			}
			if s.side.Code == 1000 || len(s.sent) > 3 || len(m.projection) != 0 || get[row](m.read(t, m.conv), field)["phase"] == "ended" {
				t.Fatalf("acknowledged failure %s: %v", key, s.side)
			}
		})
	}
}

func TestAccountDeletionDuringUploadErasesOnlyTheNewGeneration(t *testing.T) {
	m := newMobile(t)
	var checkErr error
	m.svc.CheckCommitted = func(context.Context, string, string) (bool, error) { return false, checkErr }
	a, ok := m.prepare(t).Sink.(*archive)
	if !ok {
		t.Fatal("missing archive")
	}
	unreadable := errors.New("authority cannot be read")
	create := func(path string, answer, want error, creates, objects int) {
		t.Helper()
		checkErr = answer
		if _, err := a.create(t.Context(), "private", path, []byte("audio"), row{}, false); !errors.Is(err, want) {
			t.Fatalf("%s: create() = %v, want %v", path, err, want)
		}
		m.bucket.mu.Lock()
		defer m.bucket.mu.Unlock()
		if m.bucket.creates != creates || len(m.bucket.objects) != objects {
			t.Fatalf("%s: creates=%d objects=%d, want %d and %d", path, m.bucket.creates, len(m.bucket.objects), creates, objects)
		}
	}
	create("raw-live/new", docstore.ErrOwnerDeleting, listen.ErrOwnerDeleting, 1, 0)
	create("raw-live/kept", nil, nil, 2, 1)
	create("raw-live/kept", docstore.ErrOwnerDeleting, listen.ErrOwnerDeleting, 2, 1)
	create("raw-live/unknown", unreadable, unreadable, 3, 2)
}

func TestBatchMobileAdmissionNeedsAuthoritativeBinding(t *testing.T) {
	m := newMobile(t)
	req := m.req
	req.DeviceHash = "ffffffff"
	if _, ok := m.svc.Prepare(t.Context(), req); ok {
		t.Fatal("cross-device")
	}
	m.set(t, m.session, row{"uid": m.req.UID, "recording_session_id": sid, "conversation_id": cid, "live_continuation": row{"recording_session_id": "retired"}})
	if _, ok := m.svc.Prepare(t.Context(), m.req); ok {
		t.Fatal("mistook old root for live successor")
	}
	if source([]byte(`{"type":"capture_evidence_frame","version":1,"capture_root":"`+sourceID+`","byte_length":1,"clock_epoch":0,"source_frame":0}`), 2) != nil {
		t.Fatal("paired wrong packet")
	}
}

func TestBatchMobileRouteRetryPinsOriginalDestinationAndGenerations(t *testing.T) {
	for _, region := range []float64{0, 100} {
		t.Run(strconv.Itoa(int(region)), func(t *testing.T) {
			m := newMobile(t)
			m.svc.RegionalPercent = region
			b := m.prepare(t)
			ctx := t.Context()
			var session listen.Session
			if err := b.Producer.Claim(ctx, session); err != nil {
				t.Fatal(err)
			}
			a, ok := b.Sink.(*archive)
			if !ok {
				t.Fatal("missing archive")
			}
			w := pack{raw: []byte{1, 0, 0, 0, 4}, pcm: []byte{0, 0}, start: float64(now.Unix()) - 0.25, end: float64(now.Unix()) - 0.25 + 1.0/rate}
			w.frames = []frame{{Bytes: 5, Start: w.start, Samples: 1, Digest: digest(w.raw[4:])}}
			r, err := a.reserve(ctx, w)
			if err != nil {
				t.Fatal(err)
			}
			path := "users/" + a.p.binding.Owner + "/raw_live_routes/" + digest([]byte(strings.TrimSuffix(r.media, ".enc")))
			if pending := m.read(t, path)["pending_for"]; (pending == a.p.binding.Conversation) != (region > 0) {
				t.Fatal("only an unpublished regional route is pending", pending)
			}
			first, err := a.commit(ctx, session, w)
			if err != nil {
				t.Fatal(err)
			}
			if pending := m.read(t, path)["pending_for"]; pending != nil {
				t.Fatal("published route is still pending")
			}
			m.svc.RegionalPercent = 100 - region
			next, err := a.commit(ctx, session, w)
			if err != nil || next["bucket"] != first["bucket"] || next["generation"] != first["generation"] || next["manifest_generation"] != first["manifest_generation"] {
				t.Fatal("retry changed route or identity", err)
			}
			m.bucket.mu.Lock()
			if m.bucket.creates != 2 || m.bucket.pinned != 4 {
				m.bucket.mu.Unlock()
				t.Fatal("replaced content")
			}
			delete(m.bucket.objects, get[string](first, "manifest_path"))
			m.bucket.mu.Unlock()
			if region > 0 {
				if _, err = a.commit(ctx, session, w); err == nil {
					t.Fatal("recreated published manifest")
				}
			}
		})
	}
}

func TestBatchMobileCheckpointNeverCertifiesTranscript(t *testing.T) {
	m := newMobile(t)
	b := m.prepare(t)
	var session listen.Session
	if err := b.Producer.Claim(t.Context(), session); err != nil {
		t.Fatal(err)
	}
	if err := b.Sink.Control(t.Context(), session, []byte(`{"type":"end_checkpoint","end_id":"`+sourceID+`"}`)); err != nil {
		t.Fatal(err)
	}
	msgs := b.Sink.Events(session)
	var event row
	if len(msgs) != 1 || json.Unmarshal(msgs[0], &event) != nil || event["status"] != "unsupported" || event["type"] != "end_checkpoint_ack" {
		t.Fatal("bad checkpoint")
	}
	v, exists, err := m.redis.Get(t.Context(), "end_checkpoint:"+m.req.UID+":"+sourceID)
	var receipt row
	if err != nil || !exists || json.Unmarshal([]byte(v), &receipt) != nil || receipt["conversation_id"] != cid || receipt["status"] != "unsupported" {
		t.Fatal("bad checkpoint receipt")
	}
}
