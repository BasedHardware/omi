package main

import (
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

// The three writes of audio_retry_at as the version before 024_audio_mark.sql sends them, word for word.
const (
	oldOwe = `UPDATE sessions s SET audio_retry_at=$3 WHERE s.uid=$1 AND s.session_id=$2
		AND (s.audio_retry_at IS NULL OR s.audio_retry_at<=$4) AND EXISTS (SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false) AND COALESCE(c.result_revision,0)<=s.flushed
		AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card')))`
	oldClaim = `WITH due AS (
			SELECT uid,session_id FROM sessions WHERE audio_retry_at<=$1 AND COALESCE(last_result_at,last_chunk_at)>=$4 AND deleted_at IS NULL
			ORDER BY audio_retry_at LIMIT $2 FOR NO KEY UPDATE SKIP LOCKED
		), claimed AS (
			UPDATE sessions s SET audio_retry_at=$1::timestamptz+$3::interval
			FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
			RETURNING s.uid,s.session_id,s.flushed,COALESCE(s.last_result_at,s.last_chunk_at) AS published
		)
		SELECT uid,session_id,flushed,published FROM claimed`
	oldFree = "UPDATE sessions SET audio_retry_at=$3 WHERE uid=$1 AND session_id=$2"
)

// unmarkedWorker writes what the version before the column writes.
type unmarkedWorker struct{ sessionAudioFixture }

func (w unmarkedWorker) claim(now time.Time, limit int) []string {
	w.t.Helper()
	rows, err := w.pool.Query(w.t.Context(), oldClaim, now, limit, 15*time.Minute, time.Time{})
	if err != nil {
		w.t.Fatal(err)
	}
	ids, err := pgx.CollectRows(rows, func(r pgx.CollectableRow) (id string, err error) {
		return id, r.Scan(nil, &id, nil, nil)
	})
	if err != nil {
		w.t.Fatal(err)
	}
	slices.Sort(ids)
	return ids
}

// save stores every piece of a recording and ends its save.
func (w unmarkedWorker) save(id string) {
	w.t.Helper()
	w.exec("UPDATE session_chunks SET audio_state='saved' WHERE session_id=$1", id)
	w.exec(oldFree, "owner", id, nil)
}

// owe publishes a recording's pieces as new ones.
func (w unmarkedWorker) owe(id string, now time.Time) {
	w.t.Helper()
	w.exec("UPDATE session_chunks SET audio_state=NULL WHERE session_id=$1", id)
	w.exec(oldOwe, "owner", id, now, now)
}

func (f sessionAudioFixture) claim(now time.Time, limit int) (ids []string) {
	f.t.Helper()
	targets, err := f.s.ClaimAudio(f.t.Context(), now, limit)
	if err != nil {
		f.t.Fatal(err)
	}
	for _, target := range targets {
		ids = append(ids, target.ID)
	}
	slices.Sort(ids)
	return ids
}

// Both versions serve while workerd rolls, and a rollback leaves the column and its values where they are.
func TestTheVersionBeforeMarksWorksBesideThisOneAndAfterARollback(t *testing.T) {
	f := newSessionAudioFixture(t)
	old := unmarkedWorker{f}
	marks := make([]audioMark, 6)
	marked := make([]string, len(marks))
	for i := range marks {
		id := fmt.Sprintf("bss_%d", i)
		f.seed("owner", id, "conv-"+id, 1)
		marks[i] = audioMark{"owner", id, time.Date(2026, 1, 21, i, 0, 0, 0, time.UTC)}
		marked[i] = "owner " + id
	}
	f.seed("owner", "bss_waits", "conv-waits", 1)
	f.exec("UPDATE sessions SET last_result_at=now()-interval '9 days'")

	// Without marks, this version saves what the old one published.
	old.owe("bss_waits", f.now)
	f.want("new claim", f.claim(f.now, 9), "bss_waits")
	old.save("bss_waits")
	old.owe("bss_waits", f.now.Add(-4*24*time.Hour))

	// Side by side they claim in the same order, and neither is given what the other one holds.
	f.want("mark", f.marks("mark", marks), marked...)
	long := f.now.Add(-time.Hour)
	f.want("old claim", old.claim(long, 1), "bss_0")
	f.want("new claim", f.claim(long, 1), "bss_1")
	f.want("old claim", old.claim(long, 2), "bss_2", "bss_3")
	f.want("new claim of the rest", f.claim(long, 9), "bss_4", "bss_5", "bss_waits")
	// Leases of either version end for both, and the marks still have their places.
	f.want("new claim after the leases", f.claim(f.now, 2), "bss_0", "bss_1")

	// After a rollback the old version saves the rest, marked or not, on the database as it is.
	f.want("old claim after the leases", old.claim(f.now, 9), "bss_2", "bss_3", "bss_4", "bss_5", "bss_waits")
	f.want("old claim of what is held", old.claim(f.now, 9))
	old.save("bss_waits")
	for _, mark := range marks {
		old.save(mark.Session)
	}
	f.want("old claim once all is saved", old.claim(f.now.Add(time.Hour), 9))
	f.want("new claim once all is saved", f.claim(f.now.Add(time.Hour), 9))
	f.want("others", f.owing(), "0")
	for _, got := range f.marks("poll", marks) {
		if !strings.HasSuffix(got, " settled map[saved:1]") {
			t.Fatalf("poll = %q", got)
		}
	}
	f.want("undo", f.marks("undo", marks))

	// Forward again: the old version left the place of a finished mark. The next publication empties it.
	f.exec("UPDATE session_chunks SET result_revision=9,audio_state=NULL WHERE session_id='bss_0'")
	f.publish("bss_0", 9)
	f.want("poll", f.marks("poll", marks[:1]), "owner bss_0 renewed map[unsettled:1]")
	f.want("undo", f.marks("undo", marks))
	f.want("others", f.owing(), "1")
}

// After a rollback, the older version finds a column and a ledger row that it does not know. So does this one here.
func TestTheSchemaOfANewerVersionDoesNotStopThisOne(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.exec("ALTER TABLE sessions ADD COLUMN of_a_newer_version timestamptz")
	f.exec("INSERT INTO schema_sessionstore(name,checksum) VALUES ('999_newer.sql','-')")
	if err := f.s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := f.s.Ready(t.Context()); err != nil {
		t.Fatal(err)
	}
}
