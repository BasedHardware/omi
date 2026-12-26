package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A cleanup removes chunk after chunk under the owner's privacy lock. Meanwhile another recording settles, the owner's
// usage is read and one of their files turns out to repeat a live recording, or the copy of another file is gone.
func TestAMonthlyCorrectionLeavesTheOwnerToACleanup(t *testing.T) {
	for name, prepare := range map[string]func(lockBench) func(context.Context) error{
		"after a settle": func(b lockBench) func(context.Context) error {
			// releaseSettled hides this error and gives up after three seconds.
			return func(ctx context.Context) error { return b.releaseFitting(ctx, b.a, "2026-12") }
		},
		"for a repeat": func(b lockBench) func(context.Context) error {
			return func(ctx context.Context) error {
				_, err := b.decideSpeech(ctx, "owner", dueFile{key: b.chunk(102).Key, period: "2026-12"}, 1)
				if errors.Is(err, pgx.ErrNoRows) {
					return nil // The cleanup removed the file.
				}
				return err
			}
		},
		"for a gone copy": func(b lockBench) func(context.Context) error {
			held := b.vendorHeld(9000)
			return func(ctx context.Context) error {
				if again, err := b.Claim(ctx, session.Modulate, 1, 7200, time.Minute); err != nil {
					return err
				} else if len(again) == 1 {
					held = again[0] // The cleanup sent the first claim back.
				}
				closed, err := b.CloseCopyGone(ctx, b.a, held)
				if err == nil && !closed {
					return errors.New("nothing closed")
				}
				return err
			}
		},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) { b.correctBesideACleanup(prepare(b)) })
		})
	}
}

// vendorHeld admits a chunk of another session and claims it for the transcription vendor.
func (b lockBench) vendorHeld(start float64) Lease {
	b.t.Helper()
	if err := b.upload(b.t.Context(), session.ExternalUpload, start); err != nil {
		b.t.Fatal(err)
	}
	if _, err := b.pool.Exec(b.t.Context(), "UPDATE session_chunks SET route='modulate'"); err != nil {
		b.t.Fatal(err)
	}
	leases, err := b.Claim(b.t.Context(), session.Modulate, 1, 7200, time.Minute)
	if err != nil || len(leases) != 1 {
		b.t.Fatalf("claim = %v, %v", leases, err)
	}
	return leases[0]
}

func (b lockBench) correctBesideACleanup(correct func(context.Context) error) {
	t := b.t
	t.Helper()
	if err := b.upload(t.Context(), session.ExternalUpload, 100, 102); err != nil {
		t.Fatal(err)
	}
	// The first chunk is still waiting. The second one is finished and not yet accounted.
	for _, q := range []string{
		`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||'{"free_period":"2026-12","free_reserved":1}'::jsonb`,
		`UPDATE session_chunks SET state='complete',settled_at=now(),speech_seconds=0,paid=true
			WHERE chunk_key=(SELECT max(chunk_key) FROM session_chunks WHERE capture_start_s<1000)`,
		`INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) SELECT 'owner','monthly:2026-12','2026-12','none',count(*) FROM session_chunks`,
	} {
		if _, err := b.pool.Exec(t.Context(), q); err != nil {
			t.Fatal(err)
		}
	}
	b.Plans.Clock = clock.Fixed{T: time.Date(2026, 12, 22, 15, 0, 0, 0, time.UTC)}
	if err := pg.InTx(t.Context(), b.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
			return err
		}
		for _, q := range []string{
			`DELETE FROM session_chunks WHERE chunk_key=(SELECT min(chunk_key) FROM session_chunks WHERE capture_start_s<1000)`,
			`UPDATE session_audio_reservations SET seconds=seconds-1 WHERE request_key='monthly:2026-12'`,
		} {
			if _, err := tx.Exec(t.Context(), q); err != nil {
				return err
			}
		}
		limited, cancel := context.WithTimeout(t.Context(), 5*time.Second)
		defer cancel()
		started := time.Now()
		if err := correct(limited); !errors.Is(err, queue.ErrState) || time.Since(started) > 2*time.Second {
			t.Errorf("the correction did not leave the owner to the cleanup: %v", err)
		}
		if _, err := tx.Exec(t.Context(), `DELETE FROM session_chunks WHERE capture_start_s<1000`); err != nil {
			return err
		}
		_, err := tx.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=seconds-1 WHERE request_key='monthly:2026-12'`)
		return err
	}); err != nil {
		t.Fatalf("cleanup: %v", err)
	}
	if _, err := b.pool.Exec(t.Context(), "UPDATE session_chunks SET ready_at=now()"); err != nil {
		t.Fatal(err)
	}
	if err := correct(t.Context()); err != nil {
		t.Fatalf("the correction still leaves the owner to a cleanup that ended: %v", err)
	}
}
