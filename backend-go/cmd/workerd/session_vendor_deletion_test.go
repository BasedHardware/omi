package main

import (
	"context"
	"crypto/sha256"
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
	if _, err := db.Raw.Doc("users/owner").Set(t.Context(), map[string]any{"test": true}); err != nil {
		t.Fatal(err)
	}
	// The first read of a fresh emulator can outlast the worker's limit, and the worker then sends nothing.
	if _, err := r.Deleted(t.Context(), traceTenant("owner"), []docstore.DeletionBinding{{IDs: []string{"warm"}, Start: 1, End: 2}}); err != nil {
		t.Fatal(err)
	}
	s.ReadDeletion = r.Deleted
	s.ReadServerTextOff = func(ctx context.Context, live docstore.Live) (bool, error) {
		return r.ServerTextOff(ctx, live, "prod")
	}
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
	cases := []string{"before", "during", "during_overlap", "during_block", "merged", "card", "sql", "missing", "timeout", "reply_timeout", "post_timeout", "live", "chain", "chain_deleted", "span_inside", "span_chain", "span_touch", "span_overlap", "span_unknown", "span_untrusted", "bad_type", "chain_missing", "chain_cycle", "chain_A", "chain_B"}
	blocks := map[string]bool{ // Whether the chunk must wait.
		"block_whole": true, "block_part": true, "block_touch": false, "block_untrusted": true, "block_unknown": true,
		"block_kept_by_neighbor": false, "block_half_kept": true, "block_neighbor_deleted": true,
		"claim_live": false, "claim_deleted": true, "claim_deleted_elsewhere": false, "block_chain": true, "block_lifted": true,
	}
	for name := range blocks {
		cases = append(cases, name)
	}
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
			case "span_inside", "span_chain", "span_touch", "span_overlap", "span_unknown", "span_untrusted":
				// Capture [100,110) starts 40s into the underlying recording.
				span := func(start, end int64) map[string]any {
					return map[string]any{"start": time.Unix(start, 0), "end": time.Unix(end, 0)}
				}
				cuts := []any{span(105, 111), span(99, 105)}
				id := "bound"
				switch when {
				case "span_chain":
					put("conversations/bound", map[string]any{"deleted": true, "sync_merged_into": "mid"})
					put("conversations/mid", map[string]any{"deleted": true, "sync_merged_into": "target"})
					id = "target"
				case "span_touch":
					cuts = []any{span(94, 100), span(110, 120)}
				case "span_overlap":
					cuts = []any{span(104, 106)}
				case "span_unknown":
					cuts = []any{map[string]any{"start": time.Unix(104, 0)}}
				case "span_untrusted":
					f.exec(`UPDATE session_chunks SET metadata=metadata||'{"untrusted_capture":true}'`)
				}
				put("conversations/"+id, map[string]any{"started_at": time.Unix(60, 0), "deleted": false, "v3_audio_purge_pending": false, "deleted_spans": cuts})
			case "block_whole", "block_part", "block_touch", "block_untrusted", "block_unknown", "block_kept_by_neighbor", "block_half_kept",
				"block_neighbor_deleted", "claim_live", "claim_deleted", "claim_deleted_elsewhere", "block_chain", "block_lifted":
				own := func(card string, start, end int64) map[string]any {
					return map[string]any{"conversation_id": card, "start": time.Unix(start, 0), "end": time.Unix(end, 0)}
				}
				put("deleted_conversations/gone", map[string]any{"deleted_at": time.Unix(200, 0)})
				block, claims, id := []any{own("gone", 90, 120)}, []any{own("gone", 90, 120)}, "bound"
				switch when {
				case "block_part":
					block = []any{own("gone", 90, 101)}
					claims = nil
				case "block_touch":
					block, claims = []any{own("gone", 90, 100)}, []any{own("gone", 90, 100), own("kept", 110, 120)}
				case "block_untrusted":
					f.exec(`UPDATE session_chunks SET metadata=metadata||'{"untrusted_capture":true}'`)
					block, claims = []any{own("gone", 1, 2)}, nil
				case "block_unknown":
					block, claims = []any{map[string]any{"conversation_id": "gone"}}, nil
				case "block_kept_by_neighbor":
					claims = append(claims, own("kept", 95, 115))
				case "block_half_kept":
					claims = append(claims, own("kept", 95, 105))
				case "block_neighbor_deleted":
					claims = append(claims, own("other", 95, 115))
					put("deleted_conversations/other", map[string]any{"deleted_at": time.Unix(200, 0)})
				case "claim_live":
					block, claims = nil, []any{own("kept", 90, 120)}
				case "claim_deleted":
					block = nil // A full recording has no room for the block.
				case "claim_deleted_elsewhere":
					block, claims = nil, []any{own("gone", 0, 90), own("kept", 90, 120)}
				case "block_chain":
					put("conversations/bound", map[string]any{"deleted": true, "sync_merged_into": "target"})
					id = "target"
				}
				put("conversations/"+id, map[string]any{"recording": true, "deleted": false, "send_blocked_spans": block, "claims": claims})
			case "bad_type":
				put("conversations/bound", map[string]any{"deleted": "malformed"})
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
			reads, sends, blind := 0, 0, true
			read := f.gpu.store.ReadDeletion
			f.gpu.store.ReadDeletion = func(ctx context.Context, a docstore.Live, ids []docstore.DeletionBinding) (bool, error) {
				reads++
				if when == "timeout" && blind || (when == "reply_timeout" || when == "post_timeout") && reads == 2 {
					return false, context.DeadlineExceeded
				}
				return read(ctx, a, ids)
			}
			v := &deletingVendor{send: func() {
				sends++
				switch when {
				case "during":
					mark()
				case "during_overlap":
					put("conversations/bound", map[string]any{"deleted": false, "deleted_spans": []any{
						map[string]any{"start": time.Unix(104, 0), "end": time.Unix(106, 0)}}})
				case "during_block":
					own := []any{map[string]any{"conversation_id": "gone", "start": time.Unix(90, 0), "end": time.Unix(120, 0)}}
					put("deleted_conversations/gone", map[string]any{"deleted": true})
					put("conversations/bound", map[string]any{"deleted": false, "send_blocked_spans": own, "claims": own})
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
			began := time.Now()
			run()
			if strings.HasPrefix(when, "during_") {
				if time.Since(began) > 2*time.Second || sends != 1 {
					t.Fatalf("a cut or a block during the call held the slot for %v", time.Since(began))
				}
				f.exec("UPDATE session_chunks SET ready_at=now()")
				run() // The next pass reads it before the grant.
				f.want(session.Pending, route)
			}
			spanWait := when == "span_overlap" || when == "span_unknown" || when == "span_untrusted"
			pending := spanWait || blocks[when] || when == "bad_type" || when == "chain_missing" || when == "chain_cycle"
			if when == "timeout" || when == "post_timeout" || pending {
				f.want(session.Pending, route)
				var attempts int
				if err := f.pool.QueryRow(t.Context(), "SELECT attempts FROM session_chunks").Scan(&attempts); err != nil || attempts != 0 || sends != 0 {
					t.Fatalf("attempts %d sends %d err %v", attempts, sends, err)
				}
				if pending || when == "timeout" {
					outcome := "unavailable"
					if pending {
						outcome = "invalid_binding"
					}
					if spanWait {
						outcome = "span_unknown"
					}
					if when == "span_overlap" {
						outcome = "span_overlap"
					}
					if blocks[when] {
						outcome = "send_blocked"
					}
					if audioMeter(t, reg, "omi_session_vendor_deletion_checks_total")[outcome] != 1 {
						t.Fatalf("missing outcome %s", outcome)
					}
					if pending {
						f.exec("UPDATE session_chunks SET received_at=now()-interval '1 day',ready_at=now()")
					} else {
						f.exec("UPDATE session_chunks SET received_at=now()-interval '1 day'")
					}
					var first, second float64
					delay := func() float64 {
						t.Helper()
						var d float64
						if err := f.pool.QueryRow(t.Context(), "SELECT EXTRACT(EPOCH FROM ready_at-now()) FROM session_chunks WHERE attempts=0 AND state='pending'").Scan(&d); err != nil {
							t.Fatal(err)
						}
						return d
					}
					if !pending {
						if d := delay(); d <= 0 || d > 3 {
							t.Fatalf("young retry delay %f", d)
						}
					}
					for i := range 2 {
						f.exec("UPDATE session_chunks SET ready_at=now()")
						run()
						d := delay()
						low, high := 599.0, 900.0
						if !pending {
							low, high = 79, 120 // A missed read never parks live audio for long.
						}
						if d < low || d > high || sends != 0 {
							t.Fatalf("old retry delay %f, sends %d", d, sends)
						}
						if i == 0 {
							first = d
						} else {
							second = d
						}
					}
					if first == second {
						t.Fatal("missing jitter")
					}
				}
				if !pending {
					blind = false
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
			case "live", "span_touch", "chain", "post_timeout", "missing", "timeout", "reply_timeout":
				want, external = 1, 1
			case "block_touch", "block_kept_by_neighbor", "claim_live", "claim_deleted_elsewhere":
				want, external = 1, 1
			case "during", "during_overlap", "during_block":
				external = 1
			}
			billed := audioMeter(t, reg, "omi_batch_pipeline_vendor_attempt_audio_seconds_total")
			if strings.HasPrefix(when, "during") && billed["modulate/abandoned"] != 10 || external == 0 && len(billed) > 0 {
				t.Fatalf("vendor seconds: %v", billed)
			}
			if sends != external || paid != external || v.released != (external == 1) || calls != want || results != want || rev != baseRev+want || seconds != float64(want*6) {
				t.Fatalf("sends=%d provider=%d release=%v calls=%d results=%d revision=%d seconds=%v", sends, paid, v.released, calls, results, rev, seconds)
			}
			if when == "span_overlap" {
				upload := handoverKey().UploadID()
				receipt := func() (err error) {
					f.tenant(func(a queue.Admitting) error {
						err = f.gpu.store.CheckVendorDeletion(t.Context(), a, "", upload)
						return nil
					})
					return err
				}
				if err := receipt(); err != nil {
					t.Fatalf("a cut inside a chunk refused the whole upload: %v", err)
				}
				next := session.Key("owner", 110, sha256.Sum256([]byte("next")))
				if _, e := f.pool.Exec(t.Context(), `INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,metadata,object_uri,object_generation,upload_ids)
 SELECT uid,$1,session_id,110,120,'pending',route,metadata,$2,7,upload_ids FROM session_chunks`, next, handoverURI("owner", next)); e != nil {
					t.Fatal(e)
				}
				if err := receipt(); err != nil {
					t.Fatalf("live neighbor blocked the upload: %v", err)
				}
				run()
				if sends != 1 {
					t.Fatal("live neighbor blocked")
				}
			}
			if blocks[when] {
				f.tenant(func(a queue.Admitting) error {
					if err := f.gpu.store.CheckVendorDeletion(t.Context(), a, "", handoverKey().UploadID()); err != nil {
						t.Fatalf("an unfinished delete refused the upload's receipt: %v", err)
					}
					return nil
				})
			}
			if when == "block_lifted" {
				// A merge gave the interval to a live card, so the waiting chunk is sent.
				put("conversations/bound", map[string]any{"recording": true, "deleted": false, "send_blocked_spans": []any{},
					"claims": []any{map[string]any{"conversation_id": "merged", "start": time.Unix(90, 0), "end": time.Unix(120, 0)}}})
				f.exec("UPDATE session_chunks SET ready_at=now()")
				run()
				if sends != 1 {
					t.Fatal("a lifted block still held the chunk")
				}
			}
			if want == 0 && !pending && !strings.HasPrefix(when, "during_") {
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

func TestDiscardedSonioxReplyDoesNotResumeDeletedJob(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	f.discardSonioxReply()
	if !f.vendor(session.Soniox, &countingVendor{words: heardWords()}) {
		t.Fatal("retry did not complete")
	}
	f.want(session.Complete, session.Soniox)
}

func (f *handoverFixture) discardSonioxReply() {
	t := f.t
	ctx := t.Context()
	held, err := f.gpu.claimVendor(ctx, session.Soniox)
	if err != nil || len(held) != 1 {
		t.Fatal("claim", err)
	}
	v := &deletingVendor{send: func() {
		f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"/transcriptions/old"}'`)
		held[0].Until = time.Now()
	}}
	// Treat the reply check as out of time while the SQL grant is still valid.
	f.gpu.store.ReadDeletion = func(ctx context.Context, _ docstore.Live, _ []docstore.DeletionBinding) (bool, error) {
		return false, ctx.Err()
	}
	short, cancel := context.WithCancel(ctx)
	defer cancel()
	send := v.send
	v.send = func() { send(); cancel() }
	if err := f.gpu.executeVendor(ctx, short, ctx, held[0], v); err != nil {
		t.Fatal(err)
	}
	row := f.want(session.Pending, session.Soniox)
	if !v.released || !row.Paid || row.Result != nil || strings.Contains(string(row.Metadata), "vendor_job") {
		t.Fatal("stale Soniox pointer after release")
	}
	f.exec("UPDATE session_chunks SET ready_at=now()")
}

// A temporary refusal allows the ordinary retry above. If the remaining
// claims expire before a grant, a replacement upload must not start over.
func TestReuploadAfterDiscardedPaidReply(t *testing.T) {
	f := newResendFixture(t)
	clip := clipAt(handoverKeyStart)
	f.mustSend(600, clip)
	f.exec(`UPDATE session_chunks SET route='soniox',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'::jsonb`)
	f.discardSonioxReply()
	f.loseClaimsBeforeGrant(session.Soniox)
	v := &countingVendor{}
	if f.vendor(session.Soniox, v) {
		t.Fatal("unexpected grant")
	}
	f.want(session.Failed, session.Soniox)
	receipt := f.mustSend(600, clip)
	if f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND route='gpu'") > 0 {
		f.failGPU(new(6.0))
	}
	f.vendor(session.Modulate, v)
	f.vendor(session.Soniox, v)
	if receipt.Inserted || v.sends != 0 {
		t.Fatalf("discarded paid reply: reinserted=%t additional sends=%d", receipt.Inserted, v.sends)
	}
	row := f.want(session.Failed, session.Soniox)
	if !row.Paid || row.Result != nil {
		t.Fatal("lost payment evidence or stored the refused reply")
	}
	f.wantPaidCalls(0)
}

// A pause must not outlive the saved Soniox job: a later pass would find it
// swept, and the chunk would fail or be paid for at the other vendor.
func TestRefusedReadKeepsOnlyAResumableSonioxJob(t *testing.T) {
	const job = "/transcriptions/9a1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e"
	for name, test := range map[string]struct {
		grace, age string
		cause      error
		kept       bool
	}{
		"fresh job, brief miss": {"15 minutes", "1 day", context.DeadlineExceeded, true},
		"job about to go":       {"3 minutes", "1 day", context.DeadlineExceeded, false},
		"long wait for a cut":   {"11 minutes", "1 day", docstore.ErrSpanOverlap, false},
		"new audio, long wait":  {"11 minutes", "1 second", docstore.ErrSpanOverlap, true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(session.Soniox)
			f.exec(`INSERT INTO soniox_staging(path,retry_at) VALUES ('` + job + `',now()+interval '` + test.grace + `')`)
			f.exec(`UPDATE session_chunks SET received_at=now()-interval '` + test.age + `',metadata=metadata||'{"vendor_job":"` + job + `"}'`)
			f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
				return false, test.cause
			}
			held, err := f.gpu.claimVendor(t.Context(), session.Soniox)
			if err != nil || len(held) != 1 {
				t.Fatal("claim", err)
			}
			v := &deletingVendor{send: func() { t.Error("sent before a clear read") }}
			if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held[0], v); err != nil {
				t.Fatal(err)
			}
			if kept := strings.Contains(string(f.want(session.Pending, session.Soniox).Metadata), job); kept != test.kept {
				t.Fatalf("job kept = %t", kept)
			}
		})
	}
}

func TestUnrecordedRefusalKeepsTheRemoteJob(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	held, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(held) != 1 {
		t.Fatal("claim", err)
	}
	// Another pass took the lease while the reply was on its way.
	v := &deletingVendor{send: func() {
		f.exec("UPDATE session_chunks SET reservation='999'")
		if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+held[0].Chunk.SessionID).Set(t.Context(), map[string]any{"deleted": true}); err != nil {
			t.Error(err)
		}
	}}
	if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held[0], v); !errors.Is(err, session.ErrLease) || v.released {
		t.Fatalf("released = %t, err = %v", v.released, err)
	}
}
