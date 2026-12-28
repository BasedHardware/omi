package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type quietVendor struct {
	ms     float64
	during func()
}

func (f *handoverFixture) finishQuiet(route session.Route, ms float64) bool {
	f.t.Helper()
	ctx := f.t.Context()
	leases, err := f.gpu.claimVendor(ctx, route)
	if err != nil {
		f.t.Fatal(err)
	}
	if len(leases) == 0 {
		return false
	}
	if err = f.gpu.executeVendor(ctx, ctx, ctx, leases[0], quietVendor{ms: ms}); err != nil {
		f.t.Fatal(err)
	}
	return true
}

func (v quietVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	if v.during != nil {
		v.during()
	}
	return speech.Transcript{AudioDurationMS: v.ms}, nil
}

func TestQuietVendorReply(t *testing.T) {
	for _, tc := range []struct {
		name     string
		seconds  float64
		complete bool
	}{
		{"one", 1, true}, {"resumed-first", 1.1, true}, {"resumed-full", 1.15, true},
		{"old-empty", 1.9, false}, {"short-first", 1.9, false}, {"short-last", 1.9, false},
		{"exact-tolerance", 1.9, true}, {"reverse", 1.25, true}, {"short", 1.9, true}, {"boundary", 2, false}, {"long", 3, false},
		{"first-error", 1.9, false}, {"second-error", 1.9, false}, {"invalid", 1.9, false}, {"unknown", 1.9, false}, {"resumed", 1.9, false}, {"timeout", 1.9, false}, {"deletion", 1.9, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			f.gpu.observeQuiet = quietUploads(reg)
			t.Cleanup(func() {
				families, err := reg.Gather()
				if err != nil || len(families) != 1 || len(families[0].Metric) != 2 {
					t.Fatal("missing pair totals", err)
				}
				for _, m := range families[0].Metric {
					want := 0.0
					if tc.complete && (tc.name == "reverse" || tc.name == "resumed-first") == (m.Label[0].GetValue() == "soniox_modulate") {
						want = 1
					}
					if len(m.Label) != 1 || m.GetCounter().GetValue() != want {
						t.Error("wrong empty reply total", m)
					}
				}
			})
			firstRoute, secondRoute := session.Modulate, session.Soniox
			if tc.name == "reverse" || tc.name == "resumed-first" {
				firstRoute, secondRoute = secondRoute, firstRoute
			}
			f.admitVendor(firstRoute)
			f.exec(fmt.Sprintf(`UPDATE session_chunks SET metadata='{"engine_epoch":1,"client_device_id":"phone","source":"omi","vendor_spans":[{"start":0,"end":%g}]}'`, tc.seconds))
			var first sessionVendor = quietVendor{ms: 10_000}
			switch tc.name {
			case "short-first":
				first = quietVendor{ms: 9400}
			case "exact-tolerance":
				first = quietVendor{ms: 9500}
			case "resumed-first":
				f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"resumed"}'`)
			case "first-error":
				first = refusingVendor{}
			case "timeout":
				first = timeoutEmptyVendor{}
			case "invalid":
				first = &countingVendor{words: []speech.Utterance{{Text: "bad", Start: -1, End: -1}}}
			}
			f.fail(firstRoute, first)
			f.want(session.Pending, secondRoute) // One provider alone never settles an empty upload.
			if tc.name == "resumed" || tc.name == "resumed-full" {
				f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"resumed"}'`)
			}
			if tc.name == "old-empty" {
				f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"empty_reply"}'`)
			}
			if tc.name == "unknown" {
				f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"no_words"}'`)
			}
			if tc.name == "deletion" {
				ctx := t.Context()
				leases, err := f.gpu.claimVendor(ctx, secondRoute)
				if err != nil || len(leases) != 1 {
					t.Fatal(err)
				}
				v := quietVendor{ms: 10_000, during: func() {
					if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+leases[0].Chunk.SessionID).Set(ctx, map[string]any{"deleted": true}); err != nil {
						t.Fatal(err)
					}
				}}
				if execErr := f.gpu.executeVendor(ctx, ctx, ctx, leases[0], v); execErr != nil {
					t.Fatal(execErr)
				}
				var safe bool
				if err := f.pool.QueryRow(ctx, "SELECT state!='complete' AND result IS NULL FROM session_chunks WHERE uid='owner'").Scan(&safe); err != nil || !safe {
					t.Fatal("deleted piece settled", err)
				}
				return
			}
			if !tc.complete {
				var second sessionVendor = quietVendor{ms: 10_000}
				if tc.name == "short-last" {
					second = quietVendor{ms: 9400}
				}
				if tc.name == "resumed" {
					second = quietVendor{}
				}
				if tc.name == "second-error" {
					second = refusingVendor{}
				}
				f.fail(secondRoute, second)
				f.want(session.Failed, secondRoute)
				return
			}
			if !f.finishQuiet(secondRoute, 10_000) {
				t.Fatal("missing second call")
			}
			row := f.want(session.Complete, secondRoute)
			if row.SpeechSeconds != 0 || len(row.Result) != 0 {
				t.Fatal("not empty")
			}
			f.admit()
			f.tenant(func(a queue.Admitting) error {
				w := sessionstore.PieceWindow{Conversation: "live", Source: "omi", Device: "phone", Start: 100, End: 110}
				pieces, ok, err := f.gpu.store.Pieces(t.Context(), a, w, 4, nil)
				if err != nil || !ok || len(pieces) != 1 || pieces[0].State != sessionstore.PieceNoWords {
					t.Fatal("expected no_words for late rollover", pieces, err)
				}
				status, err := f.gpu.store.Status(t.Context(), a, handoverKey().UploadID())
				if err == nil && (status.Successful != 1 || status.Failed != 0 || status.Result == nil || len(status.Result.New)+len(status.Result.Updated) != 0) {
					t.Fatal("nonterminal empty receipt", status)
				}
				return err
			})
			for _, r := range []session.Route{firstRoute, secondRoute} {
				if f.vendor(r, &countingVendor{}) {
					t.Fatal("replayed paid call")
				}
			}
		})
	}
}

type timeoutEmptyVendor struct{}

func (timeoutEmptyVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{}, context.DeadlineExceeded
}

// Zero measured speech and below-floor uploads never need either provider.
func TestQuietVendorExistingEdge(t *testing.T) {
	ctx := t.Context()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	objects := &memoryObjects{}
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store, Objects: objects}, admitUpload: privacy.AdmitPrepared,
		vendor: make(map[session.Route]sessionVendor)}
	edge.vendor[session.Modulate] = blockingVendor{}
	raw, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", Chunks: []sessionAudioWire{
		{Bytes: silentSessionWAV(), Capture: 100, Route: session.Modulate, Meta: session.Metadata{EngineEpoch: 1, VendorSkip: true}},
		{Bytes: silentSessionWAV(), Capture: 101, Route: session.Modulate, Meta: session.Metadata{EngineEpoch: 1, VendorSkip: true, VendorSpans: []session.SpeechSpan{{End: 0.0001}}}},
	}})
	if err != nil {
		t.Fatal(err)
	}
	res := httptest.NewRecorder()
	edge.admit(res, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(raw)), sessionOwnerProof{uid: "owner"})
	var silent int
	err = pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE state='silent' AND object_uri IS NULL AND NOT paid AND speech_seconds=0").Scan(&silent)
	if res.Code != 200 || err != nil || silent != 2 || objects.creates != 0 {
		t.Fatal(res.Code, silent, objects.creates, err)
	}
}

// A deletion committed after the last read can leave an empty success receipt.
// It must never publish text, advance a revision or permit a replay.
func TestQuietVendorDeletionAfterReplyCheck(t *testing.T) {
	ctx := t.Context()
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	f.exec(`UPDATE session_chunks SET metadata='{"engine_epoch":1,"vendor_spans":[{"start":0,"end":1.9}]}'`)
	f.fail(session.Modulate, quietVendor{ms: 10_000})
	sid := f.want(session.Pending, session.Soniox).SessionID
	before := f.gpu.store.ReadDeletion
	reads := 0
	f.gpu.store.ReadDeletion = func(ctx context.Context, a docstore.Live, ids []docstore.DeletionBinding) (bool, error) {
		gone, err := before(ctx, a, ids)
		reads++
		if reads == 2 && err == nil && !gone {
			_, err = f.db.Raw.Doc("users/owner/deleted_conversations/"+sid).Set(ctx, map[string]any{"deleted": true})
		}
		return gone, err
	}
	if !f.finishQuiet(session.Soniox, 10_000) || reads != 2 {
		t.Fatal("missed the check", reads)
	}
	f.gpu.store.ReadDeletion = before
	row := f.want(session.Complete, session.Soniox)
	var clean bool
	err := f.pool.QueryRow(ctx, "SELECT c.result IS NULL AND c.result_revision IS NULL AND s.revision=0 FROM session_chunks c JOIN sessions s USING(uid,session_id)").Scan(&clean)
	if err != nil || !clean || row.SpeechSeconds != 0 {
		t.Fatal("unexpected publication or charge", err)
	}
	edge := sessionHTTP{queue: f.gpu.queue, store: f.gpu.store}
	for _, replay := range []bool{false, true} {
		req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/", nil)
		req.SetPathValue("handle", handoverKey().UploadID())
		if replay {
			req.Header.Set("X-Omi-Session-Replay", "1")
		}
		res := httptest.NewRecorder()
		edge.status(res, req, "owner")
		if replay {
			if res.Code != http.StatusConflict {
				t.Fatal("replay", res.Code)
			}
		} else {
			var status sessionstore.UploadStatus
			if res.Code != http.StatusOK || json.Unmarshal(res.Body.Bytes(), &status) != nil || status.Successful != 1 || status.Result == nil || len(status.Result.New)+len(status.Result.Updated) != 0 {
				t.Fatal("poll", res.Code, status)
			}
		}
	}
}
