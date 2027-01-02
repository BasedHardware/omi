package sessionstore

import (
	"testing"
	"time"
)

func TestLateRecordingWordsReopenNotes(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name     string
		result   string
		revision int
		want     int
	}{
		{"new words", `{"words":[{"word":"more"}]}`, 2, 1},
		{"silent", "null", 2, 0},
		{"empty", `{"words":[]}`, 2, 0},
		{"replay", `{"words":[{"word":"old"}]}`, 1, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			b := newLateBench(t)
			b.exec("INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ('owner','cid',false)")
			b.exec("UPDATE sessions SET kind='native_record',target_conversation_id='cid'")
			b.words("second", 2)
			b.exec("UPDATE session_chunks SET kind='native_record'")
			b.exec("UPDATE session_chunks SET result=NULLIF($1::jsonb,'null'::jsonb),result_revision=$2 WHERE chunk_key='second'", tc.result, tc.revision)
			b.publish(b.now, nil)
			if b.poll(b.now.Add(time.Minute)) != 0 {
				t.Fatal("asked before quiet")
			}
			if got := b.poll(b.now.Add(16 * time.Minute)); got != tc.want {
				t.Fatalf("got %d requests, want %d", got, tc.want)
			}
			if tc.want == 1 && (!b.out.rows[0].SummaryReopened || b.state().late != 1) {
				t.Fatal("missed late request budget")
			}
		})
	}
}

// A recording without a word has nothing to write notes from. It must still close, or its epoch never seals.
func TestSilentRecordingSettlesItsNotes(t *testing.T) {
	t.Parallel()
	b := newLateBench(t)
	b.exec("INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ('owner','cid',false)")
	b.exec(`UPDATE sessions SET kind='native_record',target_conversation_id='cid',summary_at=NULL,finished_at=now(),
		finish='{"job_id":"job","revision":1,"upload_revision":1,"sealed_at":2}'`)
	b.exec("UPDATE session_chunks SET kind='native_record',result=NULL")
	if b.sealed() {
		t.Fatal("sealed before its notes settled")
	}
	if got := b.poll(b.now); got != 0 || !b.state().asked || !b.sealed() {
		t.Fatalf("%d requests, state %+v", got, b.state())
	}
	b.words("second", 2)
	b.exec("UPDATE session_chunks SET kind='native_record',result=$1::jsonb WHERE chunk_key='second'", `{"words":[{"word":"more"}]}`)
	b.publish(b.now, nil)
	if got := b.poll(b.now.Add(16 * time.Minute)); got != 1 {
		t.Fatalf("late words made %d requests", got)
	}
}
