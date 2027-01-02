package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

func TestMissingConversationWaitsForEvidence(t *testing.T) {
	for _, tc := range []string{"own marker", "merged marker", "explicit notice", "restored", "expiry", "expired account", "mixed", "held", "account"} {
		t.Run(tc, func(t *testing.T) {
			ctx := t.Context()
			f := lateWords(t, func(f *recordFixture) {
				if tc == "merged marker" {
					f.mergeAway(f.sid, "middle")
					f.mergeAway("middle", "survivor")
					return
				}
				f.removeConversation(f.sid)
			})
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			if f.count("SELECT count(*) FROM session_privacy_purges WHERE inferred") != 1 {
				t.Fatal("missing card did not queue an inferred purge")
			}
			p := sessionPurger{queue: f.queue, docs: f.db.Store, gate: noHold, purgeMetrics: newPurgeMetrics(prometheus.NewRegistry())}
			e := p.eraser()
			expired, held := false, false
			probes, removals := 0, 0
			e.Expired = func(context.Context, string, string) (bool, error) { probes++; return expired, nil }
			e.Remove = func(context.Context, string, string) error { removals++; return nil }
			e.Begin = func(ctx context.Context, uid string) (bool, func(context.Context) error, error) {
				if held {
					return true, nil, nil
				}
				return noHold(ctx, uid)
			}
			exec := func(sql string) {
				t.Helper()
				if _, err := f.pool.Exec(ctx, sql); err != nil {
					t.Fatal(err)
				}
			}
			pass := func() {
				t.Helper()
				exec("UPDATE session_privacy_purges SET retry_at=clock_timestamp()")
				if _, err := f.privacy.Purge(ctx, e); err != nil {
					t.Fatal(err)
				}
			}
			pass()
			pass()
			checkMissingResults(t, f, p, 0)
			if f.count("SELECT count(*) FROM session_privacy_purges WHERE wait_reason='missing' AND retry_at > now() AND finished_at IS NULL") != 1 ||
				f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 2 || probes != 0 || removals != 0 || metricValue(t, p.missing) != 1 {
				t.Fatal("missing conversation did not wait once with both parts intact")
			}
			if drained, err := f.store.SealEpoch(ctx, f.uid, 1<<40); err != nil || !drained {
				t.Fatalf("wait blocks handback: %t %v", drained, err)
			}
			switch tc {
			case "own marker":
				f.writeTombstone(f.sid)
			case "merged marker":
				f.writeTombstone("survivor")
			case "explicit notice":
				if err := f.privacy.EnqueueConversation(ctx, f.uid, f.sid); err != nil {
					t.Fatal(err)
				}
				if f.count("SELECT count(*) FROM session_privacy_purges WHERE NOT inferred AND retry_at<=now()") != 1 {
					t.Fatal("explicit notice did not wake purge")
				}
			case "restored":
				f.setConversation(f.sid, map[string]any{"deleted": false})
				pass()
				f.checkKept()
				return
			case "expiry", "expired account", "mixed", "held":
				exec("UPDATE session_privacy_purges SET enqueued_at=now()-interval '15 days'")
				held = tc == "held"
				pass()
				if removals != 0 || f.count("SELECT count(*) FROM session_chunks") != 2 || held != (probes == 0) || metricValue(t, p.missing) != 1 {
					t.Fatalf("early removal: probes=%d removals=%d", probes, removals)
				}
				if held {
					return
				}
				check := e.Expired
				e.Expired = func(context.Context, string, string) (bool, error) { return false, errors.New("list unavailable") }
				if _, err := f.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=now()"); err != nil {
					t.Fatal(err)
				}
				if _, err := f.privacy.Purge(ctx, e); !errors.Is(err, sessionprivacy.ErrStorage) {
					t.Fatalf("listing failure: %v", err)
				}
				e.Expired = check
				expired = true
				want := 2
				if tc == "mixed" {
					exec(`UPDATE session_chunks SET result=NULL, speech_seconds=0 WHERE chunk_key=(SELECT min(chunk_key) FROM session_chunks)`)
					want = 1
				}
				snapshot := func() string {
					t.Helper()
					var text string
					if err := f.pool.QueryRow(ctx, `SELECT string_agg(result::text,',' ORDER BY chunk_key) FROM session_chunks WHERE result IS NOT NULL`).Scan(&text); err != nil {
						t.Fatal(err)
					}
					return text
				}
				before := snapshot()
				pass()
				pass()
				if removals != 0 || f.count("SELECT count(*) FROM session_chunks") != want ||
					f.count("SELECT count(*) FROM session_chunks WHERE object_uri IS NULL AND object_generation IS NULL AND result IS NOT NULL") != want ||
					f.count("SELECT count(*) FROM session_privacy_purges WHERE wait_reason='missing' AND finished_at IS NULL AND retry_at>now()") != 1 || before != snapshot() {
					t.Fatal("expiry changed retained words, retained audio links or ended the wait")
				}
				checkMissingResults(t, f, p, want)
				if tc != "expired account" {
					f.writeTombstone(f.sid)
					pass()
					pass()
					f.checkErased(f.sid)
					checkMissingResults(t, f, p, 0)
					return
				}
				fallthrough
			case "account":
				if err := f.privacy.Apply(ctx, sessionprivacy.Notice{UID: f.uid, Revision: time.Now().Truncate(time.Microsecond), Refused: true, Deleting: true}); err != nil {
					t.Fatal(err)
				}
				for range 6 {
					pass()
				}
				f.checkErased("")
				checkMissingResults(t, f, p, 0)
				return
			}
			pass()
			pass()
			f.checkErased(f.sid)
			if removals == 0 {
				t.Fatal("confirmed deletion did not remove staging")
			}
		})
	}
}

func TestMergeMarkerFollowsLastTarget(t *testing.T) {
	for _, state := range []string{"live", "missing", "deleted", "soft deleted", "loop", "legacy donor", "legacy redirect"} {
		t.Run(state, func(t *testing.T) {
			f := lateWords(t, func(f *recordFixture) {
				f.removeConversation(f.sid)
				mark := func(id, target string) {
					_, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc(id).Set(t.Context(), map[string]any{"sync_merged_into": target})
					if err != nil {
						t.Fatal(err)
					}
				}
				mark(f.sid, "first")
				f.mergeAway("first", "second")
				mark("second", "last")
				if state == "legacy donor" || state == "legacy redirect" {
					data := map[string]any{"kept_by_merge": true}
					if state == "legacy redirect" {
						data["sync_merged_into"] = "last"
						f.writeTombstone("last")
					}
					_, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc("second").Set(t.Context(), data)
					if err != nil {
						t.Fatal(err)
					}
				}
				switch state {
				case "live":
					f.setConversation("last", map[string]any{"deleted": false})
				case "deleted":
					f.writeTombstone("last")
				case "soft deleted":
					f.setConversation("last", map[string]any{"deleted": true})
				case "loop":
					mark("last", f.sid)
				}
			})
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			if f.count("SELECT count(*) FROM session_privacy_purges WHERE inferred") != 1 {
				t.Fatal("missing merge source did not queue an inferred purge")
			}
			f.passes(2)
			switch state {
			case "deleted", "soft deleted", "legacy redirect":
				f.checkErased(f.sid)
			case "missing", "legacy donor":
				if f.count("SELECT count(*) FROM session_privacy_purges WHERE wait_reason='missing'") != 1 || f.count("SELECT count(*) FROM session_chunks") != 2 {
					t.Fatal("missing survivor was erased")
				}
			default:
				f.checkKept()
			}
		})
	}
}

func checkMissingResults(t *testing.T, f *recordFixture, p sessionPurger, want int) {
	t.Helper()
	backlog, err := f.privacy.Backlog(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	p.observe(backlog)
	if got := metricValue(t, p.missingResults); got != float64(want) {
		t.Fatalf("waiting results %v, want %d", got, want)
	}
}
