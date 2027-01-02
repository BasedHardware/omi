package main

import (
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type frameCase struct {
	Regional    string          `json:"regional"`
	Encrypted   bool            `json:"encrypted"`
	Compression bool            `json:"compression"`
	Framed      string          `json:"framed"`
	Job         map[string]any  `json:"job"`
	Occupied    int64           `json:"occupied"`
	Name        string          `json:"name"`
	Query       string          `json:"query"`
	Frames      [][]byte        `json:"frames"`
	Then        json.RawMessage `json:"then"`
}

func TestPythonFrames(t *testing.T) {
	data, err := os.ReadFile("testdata/frames.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []frameCase
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("cases: %v", err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			if tc.Job == nil && !strings.HasPrefix(tc.Name, "private-") {
				t.Parallel()
			}
			got := playFrames(t, tc)
			encoded, marshalErr := json.Marshal(got)
			if marshalErr != nil {
				t.Fatal(marshalErr)
			}
			if responseJSON(t, string(encoded)) != responseJSON(t, string(tc.Then)) {
				t.Fatalf("got %s, Python %s", encoded, tc.Then)
			}
		})
	}
}

func playFrames(t *testing.T, tc frameCase) map[string]any {
	t.Helper()
	one := 1
	r := newRecorder(pushd.Settings{AudioApps: true, WebhookSeconds: &one})
	cfg := testConfig()
	cfg.sharedSecretRequired = true
	cfg.sharedSecret = []byte("local-test")
	cfg.adapters.closeNotify = readCloseNotify(env(map[string]string{"PUSHER_RECORD_CLOSE_NOTIFY_ENABLED": "true"}))
	ports := r.sinks()
	if tc.Job != nil {
		e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
		defer e.seedJob(t, tc)()
		ports.jobs = pushdowner.Store{Docs: e.raw, Clock: clock.System{}}
	}
	var e emulatorCustody
	private := strings.HasPrefix(tc.Name, "private-")
	if private {
		cfg.adapters.framedPercent = captureconfig.CustodyPercent(env(map[string]string{"AUDIO_CUSTODY_FRAMED_PERCENT": tc.Framed}), "AUDIO_CUSTODY_FRAMED_PERCENT")
		cfg.adapters.pcmLimit = 27 << 20
		storage := adapterConfig{compressPCM: tc.Compression}
		if tc.Regional != "" {
			storage.regionalBucket = "regional"
			storage.regionalPercent = captureconfig.CustodyPercent(env(map[string]string{"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": tc.Regional}), "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT")
		}
		e = emulatorWithStorage(t, pushdrecord.LeaseSettings{}, strings.HasSuffix(tc.Name, "-error"), storage)
		if tc.Name != "private-missing" && tc.Name != "private-gone" {
			e.set(t, conversationRef(t, tc.Name), map[string]any{"record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true})
		}
		r.settings = pushd.Settings{PrivateCloudSync: true, Encrypted: tc.Encrypted}
		ports.custody = e.ports
		ports.custody.windows = func(rate int, _ string, v2, framed bool) windowBuffer {
			return newC1Windows(rate, "00000000000000000000000000000001", v2, framed)
		}
	}
	m := e.m
	if m == nil {
		m = newMetrics()
	}
	if strings.HasPrefix(tc.Name, "private-active-") {
		cfg.consumerInterval = 20 * time.Millisecond
	}
	h := harnessWithMetrics(t, cfg, ports, m)
	if !h.srv.pcm.admit(tc.Occupied, true) {
		t.Fatal("initial PCM occupancy")
	}
	ctx, cancel := context.WithTimeout(t.Context(), ioTimeout)
	defer cancel()
	headers := http.Header{}
	if tc.Name == "wrong-auth" {
		headers.Set(sharedSecretHeader, "wrong")
	} else if tc.Name != "missing-auth" {
		headers.Set(sharedSecretHeader, string(cfg.sharedSecret))
	}
	url := "ws" + strings.TrimPrefix(h.http.URL, "http") + "/v1/trigger/listen?" + tc.Query
	ws, resp, err := websocket.Dial(ctx, url, &websocket.DialOptions{HTTPHeader: headers})
	closeBody(t, resp)
	if err != nil {
		if resp == nil {
			t.Fatal(err)
		}
		return map[string]any{"code": resp.StatusCode, "metrics": socketCounters(t, h.m, false)}
	}
	if tc.Name == "prestop" {
		eventually(t, "registration", func() bool { return h.srv.sessions() == 1 })
		h.srv.mu.Lock()
		for c := range h.srv.conns {
			c.restart.Store(true)
		}
		h.srv.mu.Unlock()
	}
	var active map[string]any
	for i, compressed := range tc.Frames {
		if i == len(tc.Frames)-1 && strings.HasPrefix(tc.Name, "private-active-") {
			active = e.activeRecording(t, tc.Name)
		}
		reader, openErr := zlib.NewReader(bytes.NewReader(compressed))
		if openErr != nil {
			t.Fatal(openErr)
		}
		data, readErr := io.ReadAll(io.LimitReader(reader, 1<<20))
		if closeErr := reader.Close(); closeErr != nil || readErr != nil {
			t.Fatalf("frame: %v, %v", readErr, closeErr)
		}
		if tc.Name == "text" {
			if writeErr := ws.Write(ctx, websocket.MessageText, data); writeErr != nil {
				t.Fatal(writeErr)
			}
		} else {
			send(t, ws, data)
		}
	}
	replies, code := readUntilClose(t, ws)
	eventually(t, "session drain", func() bool { return h.srv.sessions() == 0 })
	trace := map[string]any{"accepted": true, "code": code, "metrics": socketCounters(t, h.m, true)}
	if active != nil {
		trace["active"] = active
	}
	for _, f := range replies {
		if len(f) < 4 {
			t.Fatalf("short reply %x", f)
		}
		appendEvent(trace, "replies", []any{binary.LittleEndian.Uint32(f), json.RawMessage(f[4:])})
	}
	if private {
		close(h.srv.drains.stopLearning)
		if !waitGroup(ctx, &h.srv.drains.drainWork) {
			t.Fatal("drain timeout")
		}
		if h.srv.pcm.used != tc.Occupied || value(h.m.pcmInflight) != 0 {
			t.Error("unsettled PCM admission")
		}
		row := rowOf(t, e.raw, tc.Name)
		sessions := []bool{}
		for _, token := range mapField(row, "record_upload_sessions") {
			fields, ok := token.(map[string]any)
			if !ok {
				t.Fatalf("producer %T", token)
			}
			sessions = append(sessions, fields["abandoned_at"] != nil)
		}
		state := map[string]any{"sessions": sessions, "debt": e.marker(t, tc.Name)["kind"] == "record_projection_rebuild_due",
			"sealed": row["record_sealed_at"] != nil, "admitted": row["record_admitted_at"] != nil}
		for _, key := range []string{"record_upload_revision", "record_audio_closed", "record_lane_owner"} {
			if value, ok := row[key]; ok {
				state[key] = value
			}
		}
		trace["state"] = state
		trace["objects"] = e.uploads()
		if tc.Regional != "" {
			trace["routes"] = e.routes(t)
		}
	}
	r.effects(trace)
	return trace
}

func appendEvent(trace map[string]any, key string, event any) {
	if items, ok := trace[key].([]any); ok {
		trace[key] = append(items, event)
	} else {
		trace[key] = []any{event}
	}
}

func (r *recorder) effects(trace map[string]any) {
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, item := range r.transcripts[sinkIntegrations] {
		appendEvent(trace, "apps", []any{item.MemoryID, item.Segments})
	}
	for _, item := range r.transcripts[sinkTranscriptWebhook] {
		appendEvent(trace, "hooks", item.Segments)
	}
	for _, item := range r.learned {
		appendEvent(trace, "learn", []any{item.PersonID, item.ConversationID, item.SegmentIDs})
	}
	for _, item := range r.audio {
		kind := "app"
		if item.Kind == pushd.AudioWebhook {
			kind = "webhook"
		}
		appendEvent(trace, "audio", []any{kind, item.SampleRate, fmt.Sprintf("%x", sha256.Sum256(item.Data))})
	}
}

func socketCounters(t *testing.T, m *metrics, accepted bool) map[string]float64 {
	t.Helper()
	counters := map[string]float64{}
	eventually(t, "close accounting", func() bool {
		all, err := m.registry.Gather()
		if err != nil {
			t.Fatal(err)
		}
		closed := false
		for _, family := range all {
			name := family.GetName()
			switch name {
			case "omi_audio_pcm_storage_total", "omi_audio_pcm_storage_seconds", "omi_audio_pcm_storage_stage_seconds", "omi_audio_pcm_storage_saved_bytes_total", "omi_audio_pcm_storage_input_bytes_total", "omi_audio_timeline_replay_conflicts_total",
				"omi_journey_accepted_total", "omi_journey_terminal_total", "omi_journey_latency_seconds", "omi_journey_failure_reason_total", "omi_pusher_http_response_seconds",
				"pusher_queue_drops_total", "pusher_queue_dropped_bytes_total", "omi_pusher_trigger_auth_total", "pusher_socket_closed_total", "pusher_socket_frames_total", "omi_pusher_http_requests_total",
				"omi_pusher_storage_pcm_refusals_total", "omi_pusher_record_barrier_failures_total", "omi_live_audio_unreceipted_sessions_total", "omi_pusher_record_seal_refused_total", "omi_audio_custody_commits_total", "omi_audio_custody_failures_total", "omi_audio_custody_would_drop_total":
			default:
				continue
			}
			for _, metric := range family.Metric {
				v := metric.GetCounter().GetValue()
				key := name
				if histogram := metric.GetHistogram(); histogram != nil {
					key += "_count"
					v = float64(histogram.GetSampleCount())
				}
				if v == 0 {
					continue
				}
				labels := map[string]string{}
				for _, l := range metric.Label {
					labels[l.GetName()] = l.GetValue()
				}
				for _, label := range []string{"journey", "status_class", "queue", "outcome", "stage", "child_result", "result", "reason", "bucket_mode", "kind", "age_bucket", "frames_seen"} {
					if value, ok := labels[label]; ok {
						key += "/" + value
					}
				}
				counters[key] = v
				if name == "pusher_socket_closed_total" {
					closed = true
				}
			}
		}
		return !accepted || closed
	})
	return counters
}

func (e emulatorCustody) seedJob(t *testing.T, tc frameCase) func() {
	t.Helper()
	ref, err := docstore.Doc("conversation_finalization_jobs", tc.Name)
	if err != nil {
		t.Fatal(err)
	}
	for key, val := range tc.Job {
		if n, ok := val.(float64); ok {
			tc.Job[key] = int64(n)
		}
		if key == "lease_expires_at" {
			expiry, parseErr := time.Parse(time.RFC3339, fmt.Sprint(val))
			if parseErr != nil {
				t.Fatal(parseErr)
			}
			tc.Job[key] = expiry
		}
	}
	if len(tc.Job) != 0 {
		e.set(t, ref, tc.Job)
	}
	version := func() time.Time {
		var stamp time.Time
		readErr := e.raw.FencedRead(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
			var row map[string]any
			var getErr error
			stamp, getErr = tx.GetVersion(ref, &row)
			return getErr
		})
		if readErr != nil {
			t.Fatal(readErr)
		}
		return stamp
	}
	before := version()
	return func() {
		if !version().Equal(before) {
			t.Error("legacy request changed durable job")
		}
	}
}

func (e emulatorCustody) activeRecording(t *testing.T, cid string) map[string]any {
	t.Helper()
	blocked := cid == "private-active-blocked" || cid == "private-active-held"
	deadline := time.Now().Add(4 * time.Second)
	for {
		row := rowOf(t, e.raw, cid)
		sealed := row["record_sealed_at"] != nil
		tokens := len(mapField(row, "record_upload_sessions"))
		if blocked {
			if tokens > 0 {
				// Observe at least one full worker interval with the socket still open
				// after the upload token is visible, confirming the recording stays unsealed.
				time.Sleep(50 * time.Millisecond)
				row = rowOf(t, e.raw, cid)
				return map[string]any{"sealed": row["record_sealed_at"] != nil, "tokens": len(mapField(row, "record_upload_sessions"))}
			}
		} else if sealed {
			return map[string]any{"sealed": sealed, "tokens": tokens}
		}
		if time.Now().After(deadline) {
			return map[string]any{"sealed": sealed, "tokens": tokens}
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func (e emulatorCustody) routes(t *testing.T) map[string]any {
	t.Helper()
	owner, err := docstore.Doc("users", "u")
	if err != nil {
		t.Fatal(err)
	}
	var rows []docstore.ScanRow
	if err = e.raw.FencedRead(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
		var scanErr error
		rows, scanErr = tx.ScanChildren(owner, docstore.GroupScan{Collection: "raw_live_routes", Limit: 10, FullDocument: true})
		return scanErr
	}); err != nil {
		t.Fatal(err)
	}
	result := map[string]any{}
	for _, row := range rows {
		result[strings.TrimPrefix(row.Path, "users/u/raw_live_routes/")] = row.Fields
	}
	return result
}
