package main

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func vendorDeletionDB(t *testing.T, s *sessionstore.Store) docstoretest.Bench {
	t.Helper()
	db := docstoretest.Open(t)
	project := strings.Split(db.Raw.Doc("users/owner").Path, "/")[1]
	r, err := docstore.OpenDeletionReader(t.Context(), docstore.Config{Project: project, Emulator: os.Getenv(docstoretest.HostEnv)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := r.Close(); err != nil {
			t.Error(err)
		}
	})
	// Start the emulator before measuring the bounded worker read.
	if _, err := db.Raw.Doc("users/owner").Set(t.Context(), map[string]any{"test": true}); err != nil {
		t.Fatal(err)
	}
	s.ReadDeletion = r.Deleted
	return db
}

type deletingVendor struct {
	send     func()
	staging  speech.SonioxStaging
	released bool
}

func (v *deletingVendor) SendReserved(ctx context.Context, live queue.Admitting, in speech.Request) (speech.Transcript, error) {
	if v.staging != nil {
		if err := v.staging.CheckSonioxPost(ctx, live, in.ChunkKey); err != nil {
			return speech.Transcript{}, err
		}
	}
	v.send()
	return speech.Transcript{Utterances: heardWords(), Release: func() { v.released = true }}, nil
}

func TestVendorDeletion(t *testing.T) {
	cases := []string{"before", "during", "merged", "card", "sql", "missing", "timeout", "reply_timeout", "post_timeout", "live", "chain", "chain_deleted", "chain_missing", "chain_cycle", "chain_A", "chain_B"}
	for _, id := range []string{"A", "B", "C"} {
		for _, flag := range []string{"v3_audio_purge_pending", "v3_audio_erased"} {
			cases = append(cases, "chain_"+id+"_"+flag)
		}
	}
	for _, when := range cases {
		t.Run(when, func(t *testing.T) {
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			if err := f.gpu.store.RegisterAudioEvents(reg); err != nil {
				t.Fatal(err)
			}
			f.gpu.store.ObserveDeletion = newDeletionMetrics(reg)
			route := session.Modulate
			if when == "post_timeout" {
				route = session.Soniox
			}
			if when == "before" {
				f.gpu.store.SecondTranscriber = false
				f.admit()
				f.failGPU(new(6.0))
				f.gpu.store.SecondTranscriber = true
				if !f.reupload(&restagedObjects{}).Inserted {
					t.Fatal("retry not admitted")
				}
			} else {
				f.admitVendor(route)
			}
			f.exec("UPDATE sessions SET conversation_id='bound'")
			sid := f.want(session.Pending, route).SessionID
			put := func(path string, fields map[string]any) {
				if _, err := f.db.Raw.Doc("users/owner/"+path).Set(t.Context(), fields); err != nil {
					t.Fatal(err)
				}
			}
			mark := func() { put("deleted_conversations/bound", map[string]any{"deleted": true}) }
			if when != "missing" {
				put("conversations/bound", map[string]any{"deleted": false})
			}
			if strings.HasPrefix(when, "chain") {
				cards := map[string]map[string]any{"A": {"deleted": true, "sync_merged_into": "B"}, "B": {"deleted": true, "sync_merged_into": "C"}, "C": {"deleted": false}}
				parts := strings.SplitN(when, "_", 3)
				switch when {
				case "chain_deleted":
					cards["C"]["deleted"] = true
				case "chain_missing":
					delete(cards, "C")
				case "chain_cycle":
					cards["B"]["sync_merged_into"] = "A"
				case "chain_A", "chain_B":
					put("deleted_conversations/"+parts[1], map[string]any{"deleted": true})
				default:
					if len(parts) == 3 {
						cards[parts[1]][parts[2]] = true
					}
				}
				f.exec("UPDATE sessions SET conversation_id='A'")
				for id, fields := range cards {
					put("conversations/"+id, fields)
				}
			}
			switch when {
			case "before":
				mark()
			case "merged":
				put("conversations/bound", map[string]any{"deleted": true, "sync_merged_into": "survivor"})
				put("deleted_conversations/survivor", map[string]any{"deleted": true})
			case "card":
				put("conversations/bound", map[string]any{"deleted": true})
			case "sql":
				if err := f.privacy.EnqueueConversation(t.Context(), "owner", sid); err != nil {
					t.Fatal(err)
				}
			}
			var baseRev int
			if err := f.pool.QueryRow(t.Context(), "SELECT revision FROM sessions").Scan(&baseRev); err != nil {
				t.Fatal(err)
			}
			reads, sends := 0, 0
			read := f.gpu.store.ReadDeletion
			f.gpu.store.ReadDeletion = func(ctx context.Context, a docstore.Live, ids []string) (bool, error) {
				reads++
				if when == "timeout" && reads == 1 || (when == "reply_timeout" || when == "post_timeout") && reads == 2 {
					return false, context.DeadlineExceeded
				}
				return read(ctx, a, ids)
			}
			v := &deletingVendor{send: func() {
				sends++
				if when == "during" {
					mark()
				}
			}}
			if route == session.Soniox {
				v.staging = f.gpu.store
			}
			run := func() {
				l, err := f.gpu.claimVendor(t.Context(), route)
				if err != nil || len(l) != 1 {
					t.Fatalf("claim: %d %v", len(l), err)
				}
				ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
				defer cancel()
				if err := f.gpu.executeVendor(ctx, ctx, ctx, l[0], v); err != nil {
					t.Fatal(err)
				}
			}
			run()
			pending := when == "chain_missing" || when == "chain_cycle"
			if when == "timeout" || when == "post_timeout" || pending {
				f.want(session.Pending, route)
				var attempts int
				if err := f.pool.QueryRow(t.Context(), "SELECT attempts FROM session_chunks").Scan(&attempts); err != nil || attempts != 0 || sends != 0 {
					t.Fatalf("attempts %d sends %d err %v", attempts, sends, err)
				}
				if !pending {
					f.exec("UPDATE session_chunks SET ready_at=now()")
					run()
				}
			}
			var calls, results, rev, paid int
			var seconds float64
			err := f.pool.QueryRow(t.Context(), `SELECT coalesce((SELECT sum(paid_calls) FROM owner_usage),0),
    coalesce((SELECT sum(speech_seconds) FROM owner_usage),0),count(result),max(s.revision),count(*) FILTER(WHERE c.paid)
    FROM session_chunks c JOIN sessions s USING(uid,session_id)`).Scan(&calls, &seconds, &results, &rev, &paid)
			if err != nil {
				t.Fatal(err)
			}
			want, external := 0, 0
			switch when {
			case "live", "chain", "post_timeout", "missing", "timeout", "reply_timeout":
				want, external = 1, 1
			case "during":
				external = 1
			}
			billed := audioMeter(t, reg, "omi_batch_pipeline_vendor_attempt_audio_seconds_total")
			if when == "during" && billed["modulate/abandoned"] != 10 || external == 0 && len(billed) > 0 {
				t.Fatalf("vendor seconds: %v", billed)
			}
			if sends != external || paid != external || v.released != (external == 1) || calls != want || results != want || rev != baseRev+want || seconds != float64(want*6) {
				t.Fatalf("sends=%d provider=%d release=%v calls=%d results=%d revision=%d seconds=%v", sends, paid, v.released, calls, results, rev, seconds)
			}
			if want == 0 && !pending {
				f.tenant(func(a queue.Admitting) error {
					if err := f.gpu.store.CheckVendorDeletion(t.Context(), a, handoverKey(), ""); !errors.Is(err, session.ErrDeleted) {
						t.Fatalf("fence %v", err)
					}
					return nil
				})
			}
		})
	}
}
