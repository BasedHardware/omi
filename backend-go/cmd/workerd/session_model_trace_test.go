package main

import (
	"context"
	"errors"
	"fmt"
	"math/rand/v2"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const recordingCuts = "AKGRIFSDVLBPQ"

// Digits admit pieces. 3 overlaps 0, 4 is silent, 5 is another recording on the same phone.
// b/a abandon a lease before/after authorization.
// w/n/e answer one claim with words, no words or failure. p publishes, s consumes notes,
// c closes, t titles, m merges, d deletes and x erases. < and > lose a Firestore call or reply.
func recordingTrace(seed uint64) string {
	r := rand.New(rand.NewPCG(seed, 1))
	order := []byte("0123")
	r.Shuffle(len(order), func(i, j int) { order[i], order[j] = order[j], order[i] })
	pick := func(s string) byte { return s[r.IntN(len(s))] }
	cut := recordingCuts[(seed-1)%uint64(len(recordingCuts))]
	if seed == 10 {
		// Include a chronological upload alongside the shuffled orders.
		return string(cut) + "0>p0w<p3w>ps1w2w45wsp"
	}
	early := pick("wne")
	if cut == 'D' {
		early = 'n'
	}
	trace := []byte{cut, order[0], pick("<>"), 'p', order[0], pick("abp"), early, pick("<>"), 'p'}
	trace = append(trace, '4', order[1], 'w', pick("<>"), 'p', 's', pick("ctmps"))
	answer := pick("wne")
	if cut == 'V' {
		answer = 'w'
	}
	late := []byte{order[2], order[3], answer, 'p', 'w', '5', 'w'}
	r.Shuffle(len(late), func(i, j int) { late[i], late[j] = late[j], late[i] })
	if pick("+-") == '-' {
		trace = append(trace, '~')
	}
	trace = append(trace, late...)
	end := pick("dxsp")
	if cut == 'P' || cut == 'Q' {
		end = pick("dx")
	}
	return string(append(trace, 'w', 'w', 'w', 's', end))
}

func TestRecordingModel(t *testing.T) {
	for seed := uint64(1); seed <= uint64(len(recordingCuts)); seed++ {
		t.Run(fmt.Sprint(seed), func(t *testing.T) {
			trace := recordingTrace(seed)
			t.Logf("seed=%d trace=%s", seed, trace)
			run := func(candidate string) string {
				var got string
				t.Run("run", func(t *testing.T) { got = runRecording(t, candidate, trace == candidate) })
				return got
			}
			if failure := run(trace); failure != "" {
				short := shrinkRecording(trace, func(candidate string) bool { return run(candidate) == failure })
				t.Fatalf("seed=%d trace=%s reduced=%s: %s", seed, trace, short, failure)
			}
		})
	}
}

func shrinkRecording(trace string, fails func(string) bool) string {
	original := trace
	for width := len(trace) / 2; width > 0; width /= 2 {
		for i := 0; i+width <= len(trace); {
			next := trace[:i] + trace[i+width:]
			if fails(next) {
				trace, i = next, 0
			} else {
				i++
			}
		}
	}
	// Deleting a block can discard a shorter, independent reproducer.
	// Check distinct shorter subsequences of the original in length order.
	var search func(string, string, int) bool
	search = func(prefix, suffix string, remaining int) bool {
		if remaining == 0 {
			if strings.ContainsAny(prefix, "012345") && fails(prefix) {
				trace = prefix
				return true
			}
			return false
		}
		for i := 0; i+remaining <= len(suffix); i++ {
			if strings.IndexByte(suffix[:i], suffix[i]) < 0 && search(prefix+suffix[i:i+1], suffix[i+1:], remaining-1) {
				return true
			}
		}
		return false
	}
	for size := 1; size < len(trace); size++ {
		if search("", original, size) {
			break
		}
	}
	return trace
}

func TestRecordingShrink(t *testing.T) {
	short := shrinkRecording("0w1ps", func(candidate string) bool {
		return strings.Contains(candidate, "0w") || strings.Contains(candidate, "1ps")
	})
	if short != "0w" {
		t.Fatalf("reduced to %q", short)
	}
}

// A deferred trigger aborts a real transaction at commit. A sequence survives rollback,
// so the next worker gets an ordinary database even after an interrupted commit.
func (m *recordingModel) interrupt(target byte) error {
	on := map[byte]string{
		'P': "INSERT ON session_privacy_purges",
		'Q': "UPDATE OF finished_at ON session_privacy_purges",
		'L': "UPDATE OF conversation_id ON sessions",
		'B': "UPDATE OF first_flush_started_at ON sessions",
		'V': "UPDATE OF result ON session_chunks",
		'A': "INSERT ON session_chunks",
		'K': "UPDATE OF reservation ON session_chunks",
		'G': "UPDATE OF authorized_at ON session_chunks",
		'R': "UPDATE OF settled_at ON session_chunks",
		'I': "UPDATE OF initialize_started_at ON sessions",
		'F': "UPDATE OF flushed ON sessions",
		'S': "UPDATE OF summary_at ON sessions",
		'D': "UPDATE OF empty_at ON sessions",
	}[target]
	_, err := m.pool.Exec(m.t.Context(), `CREATE SEQUENCE cut_once;
	CREATE FUNCTION cut_commit() RETURNS trigger LANGUAGE plpgsql AS $$
	BEGIN
		IF TG_ARGV[0]='V' AND (to_jsonb(NEW)->>'route' IS DISTINCT FROM 'modulate' OR to_jsonb(NEW)->>'state'<>'reserved') THEN RETURN NULL; END IF;
		IF TG_ARGV[0]='S' AND to_jsonb(NEW)->>'summary_at' IS NULL THEN RETURN NULL; END IF;
		IF TG_ARGV[0]='F' AND (to_jsonb(NEW)->>'flushed')::bigint=0 THEN RETURN NULL; END IF;
		IF TG_ARGV[0]='D' AND to_jsonb(NEW)->>'empty_at' IS NULL THEN RETURN NULL; END IF;
		IF nextval('cut_once')=1 THEN RAISE EXCEPTION 'model interruption' USING ERRCODE='P0099'; END IF;
		RETURN NULL;
	END $$;
	CREATE CONSTRAINT TRIGGER cut_commit AFTER `+on+`
		DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION cut_commit('`+string(target)+`')`)
	return err
}

func interrupted(err error) bool {
	pgErr, ok := errors.AsType[*pgconn.PgError](err)
	return ok && pgErr.Code == "P0099"
}

func (m *recordingModel) expire(key session.IdempotencyKey) error {
	ctx := m.t.Context()
	if _, err := m.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp()-interval '1 minute' WHERE chunk_key=$1", key); err != nil {
		return err
	}
	if err := m.store.ExpireAuthorized(ctx, 3); err != nil {
		return err
	}
	_, err := m.pool.Exec(ctx, "UPDATE session_chunks SET ready_at=clock_timestamp() WHERE chunk_key=$1 AND state='pending'", key)
	return err
}

func (w recordingCut) DiscardEmpty(ctx context.Context, a queue.Admitting, row session.Session) error {
	if w.cut('<') {
		return context.DeadlineExceeded
	}
	err := w.SessionWriter.DiscardEmpty(ctx, a, row)
	if err == nil && w.cut('>') {
		return context.DeadlineExceeded
	}
	return err
}

func (m *recordingModel) recoverReceipt(a queue.Admitting, key session.IdempotencyKey, token string, result session.Result) error {
	ctx := m.t.Context()
	err := m.store.RecordVendorReceipt(ctx, a, key, token, result)
	if interrupted(err) {
		err = m.store.RecordVendorReceipt(ctx, a, key, token, result)
	}
	if err != nil {
		return err
	}
	return m.expire(key)
}
