package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Exercise the HTTP intake, claim/settle and both publication transactions.
// The provider result is synthetic. Each arrival has a distinct capture key.
func capturePair(t *testing.T, mode string) (*recordFixture, sessionAdmissionWire) {
	t.Helper()
	f := openRecordFixture(t, nil)
	f.store.ConfigureCaptureFence(clock.System{}, f.db.Store, nil, false)
	f.store.CaptureFence.Mode = func(context.Context) string { return mode }
	f.privacy.CaptureFence = f.store.CaptureFence
	f.edge.admitUpload = f.privacy.Admit
	wire := recordAdmission(f.audio, sessionRecordWire{})
	if got := f.post(f.uid, wire); got != http.StatusOK {
		t.Fatal(got)
	}
	f.settle()
	if _, err := f.pool.Exec(t.Context(), "UPDATE sessions SET conversation_id='recording' WHERE session_id=$1", f.sid); err != nil {
		t.Fatal(err)
	}
	wire.Chunks[0].Meta.ConversationID = ""
	wire.Chunks[0].Capture++
	return f, wire
}

func TestCaptureDeletionArrival(t *testing.T) {
	for _, tt := range []struct {
		name   string
		offset float64
		want   int
	}{
		{"shifted", 1, 503}, {"overlap at end", -2, 503}, {"partial overlap", 5.99, 503}, {"adjacent", 6, 200},
	} {
		t.Run(tt.name, func(t *testing.T) {
			f, wire := capturePair(t, "on")
			// The deletion marker can land before the SQL notice.
			f.writeTombstone("recording")
			wire.Chunks[0].Capture = recordCapture + tt.offset
			if code := f.post(f.uid, wire); code != tt.want {
				t.Fatalf("admission %d", code)
			}
			if tt.want == 503 && f.count("SELECT count(*) FROM session_chunks") != 1 {
				t.Fatal("ambiguous audio admitted")
			}
		})
	}
}

func TestCaptureDeletionDuringRecognition(t *testing.T) {
	for _, tt := range []struct {
		mode                string
		placeholder, notice bool
	}{
		{"off", false, false}, {"shadow", true, false}, {"on", false, false}, {"on", true, false}, {"on", true, true},
	} {
		t.Run(tt.mode, func(t *testing.T) {
			f, wire := capturePair(t, tt.mode)
			var observed int
			f.store.CaptureFence.Observe = func(_, _ string) { observed++ }
			if code := f.post(f.uid, wire); code != 200 {
				t.Fatal(code)
			}
			if tt.placeholder {
				if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM sessions WHERE target_conversation_id=''").Scan(&f.sid); err != nil {
					t.Fatal(err)
				}
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
			}
			f.writeTombstone("recording")
			if tt.notice {
				if err := f.privacy.EnqueueConversation(t.Context(), f.uid, "recording"); err != nil {
					t.Fatal(err)
				}
			}
			f.settle()
			publish := func() error { return f.publishExternal(f.runtime.writer) }
			err := publish()
			if tt.mode == "on" {
				if !errors.Is(err, session.ErrCapturePending) {
					t.Fatalf("publication: %v", err)
				}
				if f.count("SELECT count(*) FROM sessions WHERE target_conversation_id='' AND revision>flushed AND deleted_at IS NULL") != 1 {
					t.Fatal("lost pending revision")
				}

				// Only an authoritative restoration removing the marker allows retry.
				if _, err = f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc("recording").Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
				if tt.notice {
					if err = publish(); !errors.Is(err, session.ErrCapturePending) {
						t.Fatal("SQL notice must still hold publication")
					}
					return
				}
			} else if err != nil || tt.mode == "shadow" && observed == 0 || tt.mode == "off" && observed != 0 {
				t.Fatalf("pass-through: %v, counts %d", err, observed)
			}
			for range 2 {
				if err = publish(); err != nil {
					t.Fatal(err)
				}
			}
			doc, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(f.sid).Get(t.Context())
			if err != nil || doc.Data()["status"] != "completed" || doc.Data()["transcript_segments"] == nil {
				t.Fatalf("missing publication: %v", err)
			}
		})
	}
}

func TestCaptureDeletionRefusal(t *testing.T) {
	f := openPendingFixture(t)
	f.privacy.CaptureFence.Mode = func(context.Context) string { return "on" }
	f.store.CaptureFence = f.privacy.CaptureFence
	f.edge.admitUpload = f.privacy.Admit
	f.exec("INSERT INTO session_privacy_purges(uid,conversation_id,capture_start_s,capture_end_s,fenced_at,finished_at) VALUES ('owner','prior',100,106,now(),now())")
	if code, reason := f.upload(101, ""); code != 503 || reason != "capture_deletion_pending" {
		t.Fatalf("%d %s", code, reason)
	}
	if err := f.manifest(101, ""); !errors.Is(err, session.ErrCapturePending) {
		t.Fatal(err)
	}
	if code, _ := f.upload(101, "prior"); code != 410 {
		t.Fatal(code)
	}
	spans := []sessionprivacy.Capture{{Start: 101, End: 102, Target: "prior"}, {Start: 104, End: 112}}
	if err := f.privacy.Admit(t.Context(), "owner", spans, 120, func() error { t.Fatal("mixed upload admitted"); return nil }); !errors.Is(err, session.ErrCapturePending) {
		t.Fatal(err)
	}
	if f.admitted() != 0 {
		t.Fatal("refused upload received custody")
	}
}

func TestCaptureDeletionControl(t *testing.T) {
	f := openPendingFixture(t)
	ref := f.docs.Raw.Collection("rollout_cohorts").Doc("_ramp_capture_deletion_fence")
	for _, want := range []string{"off", "shadow", "on", "unknown"} {
		if want != "off" {
			if _, err := ref.Set(t.Context(), map[string]any{"schema_version": 1, "mode": want}); err != nil {
				t.Fatal(err)
			}
		}
		ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
		got := f.store.ConfigureCaptureFence(clock.System{}, f.docs.Store, nil, want == "unknown").Current(ctx)
		cancel()
		if got != want {
			t.Fatalf("mode %s, want %s", got, want)
		}
	}
}

func TestCaptureDeletionAfterPurge(t *testing.T) {
	for name, closed := range map[string]bool{"closed": true, "open": false} {
		t.Run(name, func(t *testing.T) {
			f, wire := capturePair(t, "on")
			if closed {
				if _, err := f.pool.Exec(t.Context(), "UPDATE sessions SET closed_at=now()"); err != nil {
					t.Fatal(err)
				}
			}
			f.writeTombstone("recording")
			if err := f.privacy.EnqueueConversation(t.Context(), f.uid, "recording"); err != nil {
				t.Fatal(err)
			}
			for range 2 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			if f.count("SELECT count(*) FROM sessions") != 0 {
				t.Fatal("fixture did not finish purge")
			}
			if got := f.post(f.uid, wire); got != 503 {
				t.Fatalf("overlap: %d", got)
			}
			wire.Chunks[0].Capture = recordCapture + 6
			if got := f.post(f.uid, wire); got != 200 {
				t.Fatalf("adjacent: %d", got)
			}
		})
	}
}

func TestCaptureDeletionCurrentTarget(t *testing.T) {
	f, wire := capturePair(t, "on")
	if got := f.post(f.uid, wire); got != 200 {
		t.Fatal(got)
	}
	f.settle()
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	f.writeTombstone(f.sid)
	if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrCapturePending) {
		t.Fatal(err)
	}
	if got := f.post(f.uid, wire); got != 503 {
		t.Fatalf("duplicate: %d", got)
	}
	key := session.Key(f.uid, wire.Chunks[0].Capture, sha256.Sum256(f.audio))
	f.scope(func(a queue.Admitting) error {
		status, err := f.store.Status(t.Context(), a, key.UploadID())
		if err != nil || status.Reason != "capture_deletion_pending" || status.Result != nil || status.Successful != 0 {
			t.Fatalf("status: %+v %v", status, err)
		}
		return nil
	})
}

func TestCaptureDeletionSharedRecording(t *testing.T) {
	f, wire := capturePair(t, "on")
	// One file spans two sources. The first has been merged into a deleted
	// survivor, the second is still live. Never split or acknowledge the file.
	cards := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations")
	if _, err := cards.Doc("recording").Set(t.Context(), map[string]any{"deleted": true, "sync_merged_into": "survivor"}); err != nil {
		t.Fatal(err)
	}
	if _, err := cards.Doc("other").Set(t.Context(), map[string]any{"deleted": false}); err != nil {
		t.Fatal(err)
	}
	f.writeTombstone("survivor")
	second := recordAdmission(f.audio, sessionRecordWire{})
	second.Chunks[0].Capture += 6
	second.Chunks[0].Meta.ConversationID = "other"
	if got := f.post(f.uid, second); got != 200 {
		t.Fatal(got)
	}
	if got := f.post(f.uid, wire); got != 503 {
		t.Fatal(got)
	}
	if f.count("SELECT count(*) FROM session_chunks") != 2 {
		t.Fatal("unexpected new source")
	}
}

func TestCaptureDeletionAlreadyFlushed(t *testing.T) {
	f, wire := capturePair(t, "on")
	if got := f.post(f.uid, wire); got != 200 {
		t.Fatal(got)
	}
	f.settle()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	key := session.Key(f.uid, wire.Chunks[0].Capture, sha256.Sum256(f.audio))
	f.scope(func(a queue.Admitting) error {
		status, err := f.store.Status(t.Context(), a, key.UploadID())
		if err != nil || status.Status != "completed" || status.Result == nil {
			t.Fatalf("not published: %+v %v", status, err)
		}
		f.writeTombstone(f.sid)
		if err := f.store.CheckReceipt(t.Context(), a, key.UploadID()); !errors.Is(err, session.ErrCapturePending) {
			t.Fatalf("released stale receipt: %v", err)
		}
		return nil
	})
}

func TestCaptureDeletionColdFailure(t *testing.T) {
	for _, strict := range []bool{false, true} {
		f := openPendingFixture(t)
		ref := f.docs.Raw.Collection("rollout_cohorts").Doc("_ramp_capture_deletion_fence")
		if _, err := ref.Set(t.Context(), map[string]any{"schema_version": 1, "mode": "on"}); err != nil {
			t.Fatal(err)
		}
		now := &clock.Fixed{T: time.Unix(1800000000, 0)}
		reg := prometheus.NewRegistry()
		control := f.store.ConfigureCaptureFence(now, f.docs.Store, reg, strict)
		dead, cancel := context.WithCancel(t.Context())
		cancel()
		want := "off"
		if strict {
			want = "unknown"
		}
		if got := control.Current(dead); got != want || control.Blocks("admit", got) != strict {
			t.Fatalf("cold: %s", got)
		}
		metrics, err := reg.Gather()
		if err != nil || len(metrics) == 0 || metrics[0].GetName() != "omi_capture_deletion_control_failures_total" || metrics[0].Metric[0].GetCounter().GetValue() != 1 {
			t.Fatalf("cold counter: %v %v", metrics, err)
		}
		now.T = now.T.Add(time.Second)
		if control.Current(t.Context()) != want {
			t.Fatal("refresh storm")
		}
		now.T = now.T.Add(time.Second)
		if control.Current(t.Context()) != "on" {
			t.Fatal("failed read cached past retry")
		}
		now.T = now.T.Add(30 * time.Second)
		if control.Current(dead) != "on" {
			t.Fatal("lost good decision")
		}
		if _, err := ref.Set(t.Context(), map[string]any{"schema_version": 1, "mode": "off"}); err != nil {
			t.Fatal(err)
		}
		now.T = now.T.Add(2 * time.Second)
		if control.Current(t.Context()) != "off" {
			t.Fatal("rollback ignored")
		}
	}
}
