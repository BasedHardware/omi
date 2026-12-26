package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (b lockBench) handOverSilence(ctx context.Context, held Lease) error {
	changed, err := b.HandoverGPU(ctx, b.a, held.Chunk.Key, held.Reservation(), 3, true, nil)
	if err == nil && !changed {
		return errors.New("nothing settled")
	}
	return err
}

// A Finish waits until every chunk of its recording has a revision. A GPU failure without speech settles
// the chunk for good, so it must leave one too, or the recording never finishes.
func TestAHandoverWithoutSpeechAdvancesOnlyARecording(t *testing.T) {
	for name, tc := range map[string]struct {
		admit    func(lockBench) error
		revision int
	}{
		"a recording": {func(b lockBench) error { return b.recording(b.t.Context(), 100) }, 1},
		"a file":      {func(b lockBench) error { return b.upload(b.t.Context(), session.ExternalUpload, 100) }, 0},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				if err := tc.admit(b); err != nil {
					t.Fatal(err)
				}
				held := b.grant()
				if err := b.handOverSilence(t.Context(), held); err != nil {
					t.Fatal(err)
				}
				var revision, chunk int
				var dirty, publishable, paid bool
				if err := b.pool.QueryRow(t.Context(), `SELECT s.revision,COALESCE(c.result_revision,0),s.dirty_since IS NOT NULL,`+publishableRecord+`,c.paid OR COALESCE(c.metadata ? 'speech_due',false)
					FROM sessions s JOIN session_chunks c USING(uid,session_id)`).Scan(&revision, &chunk, &dirty, &publishable, &paid); err != nil {
					t.Fatal(err)
				}
				advanced := tc.revision == 1
				if revision != tc.revision || chunk != tc.revision || dirty != advanced || publishable != advanced || paid {
					t.Fatalf("session at %d, chunk at %d, dirty %t, publishable %t, paid %t", revision, chunk, dirty, publishable, paid)
				}
				if changed, err := b.HandoverGPU(t.Context(), b.a, held.Chunk.Key, held.Reservation(), 3, true, nil); err != nil || changed {
					t.Fatalf("a repeated report changed the chunk: %t, %v", changed, err)
				}
			})
		})
	}
}

func TestAHandoverWithoutSpeechAndAnUploadTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		if err := b.recording(t.Context(), 100); err != nil {
			t.Fatal(err)
		}
		held := b.grant()
		uploaded, settled := b.race(held.Chunk.SessionID, func(ctx context.Context) error {
			return b.recording(ctx, 100, 102)
		}, func(ctx context.Context) error { return b.handOverSilence(ctx, held) })
		if uploaded != nil || settled != nil {
			t.Fatalf("upload: %v; handover: %v", uploaded, settled)
		}
	})
}

// advanced reads what publication looks at: the session's revision, the chunk's and whether the session is due.
func (b lockBench) advanced() (revision, chunk int, dirty bool) {
	b.t.Helper()
	if err := b.pool.QueryRow(b.t.Context(), `SELECT s.revision,COALESCE(c.result_revision,0),s.dirty_since IS NOT NULL
		FROM sessions s JOIN session_chunks c USING(uid,session_id)`).Scan(&revision, &chunk, &dirty); err != nil {
		b.t.Fatal(err)
	}
	return revision, chunk, dirty
}

// Speech on its way to a vendor, a failure and words of a deleted recording leave the recording where it was.
func TestOnlyAResultAdvancesARecording(t *testing.T) {
	for name, report := range map[string]func(lockBench, Lease) (bool, error){
		"speech goes to a vendor": func(b lockBench, held Lease) (bool, error) {
			return b.HandoverGPU(b.t.Context(), b.a, held.Chunk.Key, held.Reservation(), 3, true, []session.SpeechSpan{{End: 1}})
		},
		"a failure": func(b lockBench, held Lease) (bool, error) {
			return b.Settle(b.t.Context(), b.a, held.Chunk.Key, held.Reservation(), session.Result{Failed: true})
		},
		"words after a deletion": func(b lockBench, held Lease) (bool, error) {
			if _, err := b.pool.Exec(b.t.Context(), "UPDATE sessions SET deleted_at=now()"); err != nil {
				return false, err
			}
			return true, b.settleWords(b.t.Context(), held)
		},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				if err := b.recording(t.Context(), 100); err != nil {
					t.Fatal(err)
				}
				if changed, err := report(b, b.grant()); err != nil || !changed {
					t.Fatalf("report: %t, %v", changed, err)
				}
				if revision, chunk, dirty := b.advanced(); revision != 0 || chunk != 0 || dirty {
					t.Fatalf("session at %d, chunk at %d, dirty %t", revision, chunk, dirty)
				}
			})
		})
	}
}

// Speech advances no session, so it does not wait for one. Silence does, and changes nothing when it cannot.
func TestOnlyAHandoverWithoutSpeechWaitsForItsSession(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		if err := b.recording(t.Context(), 100); err != nil {
			t.Fatal(err)
		}
		held := b.grant()
		b.whileHeld("SELECT FROM sessions FOR NO KEY UPDATE", func(ctx context.Context) {
			brief, cancel := context.WithTimeout(ctx, 300*time.Millisecond)
			defer cancel()
			if err := b.handOverSilence(brief, held); err == nil {
				t.Error("silence did not wait for the session")
			}
			if moved, err := b.HandoverGPU(ctx, b.a, held.Chunk.Key, held.Reservation(), 3, true, []session.SpeechSpan{{End: 1}}); err != nil || !moved {
				t.Errorf("speech waited for the session: %t, %v", moved, err)
			}
		})
	})
}

// A settlement whose session cannot be advanced is undone as a whole.
func TestAHandoverThatCannotAdvanceItsSessionIsUndone(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		if err := b.recording(t.Context(), 100); err != nil {
			t.Fatal(err)
		}
		held := b.grant()
		for _, q := range []string{
			`CREATE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'refused'; END $$`,
			`CREATE TRIGGER refuse BEFORE UPDATE ON sessions FOR EACH ROW EXECUTE FUNCTION refuse()`,
		} {
			if _, err := b.pool.Exec(t.Context(), q); err != nil {
				t.Fatal(err)
			}
		}
		if changed, err := b.HandoverGPU(t.Context(), b.a, held.Chunk.Key, held.Reservation(), 3, true, nil); err == nil || changed {
			t.Fatalf("handover: %t, %v", changed, err)
		}
		var state string
		if err := b.pool.QueryRow(t.Context(), "SELECT state FROM session_chunks").Scan(&state); err != nil || state != "reserved" {
			t.Fatalf("chunk %s, %v", state, err)
		}
	})
}

// Held audio that was backfilled keeps the revision its words belong to.
func TestAdvancingASessionStampsBackfilledAudio(t *testing.T) {
	for _, key := range []string{"journal_content", "hold_content", "source"} {
		t.Run(key, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				held := b.granted(session.ExternalUpload)
				if _, err := b.pool.Exec(t.Context(), "UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||jsonb_build_object($1::text,'content')", key); err != nil {
					t.Fatal(err)
				}
				if err := b.inTx(t.Context(), func(tx pgx.Tx) error {
					if err := advanceSession(t.Context(), tx, "owner", held.Chunk.SessionID, held.Chunk.Key, false); err != nil {
						return err
					}
					var revision *int64
					err := tx.QueryRow(t.Context(), "SELECT backfill_revision FROM session_chunks").Scan(&revision)
					if stamped := revision != nil && *revision == 1; stamped == (key == "source") {
						t.Errorf("backfill revision %v", revision)
					}
					return err
				}); err != nil {
					t.Fatal(err)
				}
			})
		})
	}
}
