package sessionstore

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const repeatOwner = "owner"

type repeatFixture struct {
	t *testing.T
	s *Store
	q *queue.Store
}

func newRepeatFixture(t *testing.T) repeatFixture {
	t.Helper()
	s, q := testStore(t)
	return repeatFixture{t, s, q}
}

func repeatMeta(t *testing.T, change func(*session.Metadata)) json.RawMessage {
	t.Helper()
	meta := session.Metadata{EngineEpoch: 1, Source: "omi", ClientDeviceID: "phone"}
	if change != nil {
		change(&meta)
	}
	raw, err := json.Marshal(meta)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func repeatChunk(t *testing.T, uid string, start, end float64, clip string, change func(*session.Metadata)) session.Chunk {
	t.Helper()
	return session.Chunk{UID: uid, Key: session.Key(uid, start, sha256.Sum256([]byte(clip))),
		CaptureStart: start, CaptureEnd: end, State: session.Pending, Route: session.GPU,
		Metadata: repeatMeta(t, change), Object: session.ObjectRef{URI: "gs://fixture/" + clip, Generation: 5}}
}

func repeatContent(name string) string {
	return string(session.Key(repeatOwner, 0, sha256.Sum256([]byte("content:"+name))))
}

// admit sends one content upload: its own chunks plus the held chunks it covers.
func (f repeatFixture) admit(content string, chunks []session.Chunk, covered ...session.IdempotencyKey) (string, error) {
	keys := append([]session.IdempotencyKey{}, covered...)
	for _, c := range chunks {
		keys = append(keys, c.Key)
	}
	handle := session.UploadHandle(keys)
	details := session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1, ContentID: content, Keys: keys, Covered: covered}
	err := f.q.Tenant(f.t.Context(), repeatOwner, func(sc *queue.Scope) error {
		_, _, err := f.s.AdmitUpload(f.t.Context(), sc.Admitting(), handle, chunks, details)
		return err
	})
	return handle, err
}

func (f repeatFixture) candidates(start, end float64, change func(*RepeatQuery)) []session.IdempotencyKey {
	q := RepeatQuery{Epoch: 1, Source: "omi", Device: "phone", Start: start, End: end}
	if change != nil {
		change(&q)
	}
	var found []RepeatChunk
	if err := f.q.Tenant(f.t.Context(), repeatOwner, func(sc *queue.Scope) error {
		var err error
		found, err = f.s.RepeatCandidates(f.t.Context(), sc.Admitting(), q)
		return err
	}); err != nil {
		f.t.Fatal(err)
	}
	keys := make([]session.IdempotencyKey, len(found))
	for i, c := range found {
		if !strings.HasPrefix(c.Audio, "gs://fixture/") || !strings.HasSuffix(c.Audio, "#5") || c.Session == "" {
			f.t.Fatalf("candidate lacks its audio or session: %+v", c)
		}
		keys[i] = c.Key
	}
	return keys
}

func (f repeatFixture) receipt(name string) *RepeatReceipt {
	var out *RepeatReceipt
	if err := f.q.Tenant(f.t.Context(), repeatOwner, func(sc *queue.Scope) error {
		var err error
		out, err = f.s.RepeatReceipt(f.t.Context(), sc.Admitting(), repeatContent(name), 1)
		return err
	}); err != nil {
		f.t.Fatal(err)
	}
	return out
}

func (f repeatFixture) count(query string) int {
	var n int
	if err := f.s.pool.QueryRow(f.t.Context(), query).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

// settle marks chunks transcribed. A chunk can be covered only once it is.
func (f repeatFixture) settle(keys ...session.IdempotencyKey) {
	if _, err := f.s.pool.Exec(f.t.Context(), `UPDATE session_chunks SET state='complete',settled_at=clock_timestamp()
		WHERE chunk_key=ANY($1)`, keys); err != nil {
		f.t.Fatal(err)
	}
}

// unchanged reports that a refused repeat left nothing: no receipt but the
// original one and no chunk shared by a second upload.
func (f repeatFixture) unchanged(original string) {
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE cardinality(upload_ids)>1`) +
		f.count(`SELECT count(*) FROM session_external_receipts WHERE handle<>'`+original+`'`); n != 0 {
		f.t.Fatalf("a refused repeat left %d rows behind", n)
	}
}

func (f repeatFixture) status(handle string) UploadStatus {
	var out UploadStatus
	if err := f.q.Tenant(f.t.Context(), repeatOwner, func(sc *queue.Scope) error {
		var err error
		out, err = f.s.Status(f.t.Context(), sc.Admitting(), handle)
		return err
	}); err != nil {
		f.t.Fatal(err)
	}
	return out
}

// The phone sends A+B, loses the reply, then sends B alone and later B+C. A+B
// has been transcribed and the edge proved B identical to it, so only C is.
func TestRebundledFileIsNotTranscribedTwice(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	first, err := f.admit(repeatContent("A+B"), []session.Chunk{whole})
	if err != nil {
		t.Fatal(err)
	}
	f.settle(whole.Key)
	if got := f.candidates(1060, 1120, nil); len(got) != 1 || got[0] != whole.Key {
		t.Fatalf("transcribed A+B is not offered for B: %v", got)
	}
	alone, err := f.admit(repeatContent("B"), nil, whole.Key)
	if err != nil {
		t.Fatal(err)
	}
	tail := repeatChunk(t, repeatOwner, 1120, 1180, "C", nil)
	both, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}, whole.Key)
	if err != nil {
		t.Fatal(err)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE state='pending'`); n != 1 {
		t.Fatalf("%d chunks pending transcription; only C is new", n)
	}
	// Each receipt reports the pieces it holds: B is done with A+B, B+C waits for C.
	for handle, want := range map[string]UploadStatus{
		first: {Total: 1, Status: "completed"}, alone: {Total: 1, Status: "completed"}, both: {Total: 2, Status: "processing"},
	} {
		if st := f.status(handle); st.Total != want.Total || st.Status != want.Status {
			t.Fatalf("%s: %+v", handle, st)
		}
	}
}

// B arriving while A+B is still being transcribed is sent whole: both are transcribed.
func TestRepeatOfAudioStillBeingTranscribedIsSentWhole(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
		t.Fatal(err)
	}
	if got := f.candidates(1060, 1120, nil); len(got) != 0 {
		t.Fatalf("pending audio offered: %v", got)
	}
	if _, err := f.admit(repeatContent("B"), []session.Chunk{repeatChunk(t, repeatOwner, 1060, 1120, "B", nil)}); err != nil {
		t.Fatal(err)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE state='pending'`); n != 2 {
		t.Fatalf("%d chunks pending; both must be transcribed", n)
	}
}

// Only transcribed audio is proof. Pending, reserved and allowance-held pieces,
// and a piece a phone retry reopened, are never offered and cannot be covered.
func TestOnlyTranscribedAudioIsCovered(t *testing.T) {
	t.Parallel()
	for name, change := range map[string]string{
		"pending":        ``,
		"reserved":       `state='reserved',reservation='r',reserved_at=clock_timestamp(),lease_until=clock_timestamp()+interval '1 hour'`,
		"allowance held": `allowance_deadline=clock_timestamp()+interval '1 day'`,
		"phone retry":    `state='complete',settled_at=clock_timestamp(),metadata=metadata||'{"phone_retry":true}'::jsonb`,
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newRepeatFixture(t)
			whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
			if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
				t.Fatal(err)
			}
			if change != "" {
				if _, err := f.s.pool.Exec(t.Context(), `UPDATE session_chunks SET `+change); err != nil {
					t.Fatal(err)
				}
			}
			if got := f.candidates(1060, 1120, nil); len(got) != 0 {
				t.Fatalf("offered: %v", got)
			}
			if _, err := f.admit(repeatContent("B"), nil, whole.Key); !errors.Is(err, session.ErrCoveredChanged) {
				t.Fatalf("covering it: %v", err)
			}
			f.unchanged(whole.Key.UploadID())
		})
	}
}

// A session the owner can no longer see is never proof: a refused owner, an
// account-wide purge, or a purge of the session's target conversation. A
// refused owner's admission stops at the owner fence before the covered check.
func TestHiddenSessionsAreNeverCovered(t *testing.T) {
	t.Parallel()
	refusal := map[string]error{"refused owner": queue.ErrErased}
	for name, hide := range map[string]string{
		"refused owner": `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting)
			VALUES ('owner',clock_timestamp(),0,'m',true,false)`,
		"account purge": `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')`,
		"target purge": `WITH s AS (UPDATE sessions SET target_conversation_id='target' RETURNING uid)
			INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,'target' FROM s`,
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newRepeatFixture(t)
			whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
			if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
				t.Fatal(err)
			}
			f.settle(whole.Key)
			if _, err := f.s.pool.Exec(t.Context(), hide); err != nil {
				t.Fatal(err)
			}
			if got := f.candidates(1060, 1120, nil); len(got) != 0 {
				t.Fatalf("offered: %v", got)
			}
			want := refusal[name]
			if want == nil {
				want = session.ErrCoveredChanged
			}
			if _, err := f.admit(repeatContent("B"), nil, whole.Key); !errors.Is(err, want) {
				t.Fatalf("covering a hidden session: %v, want %v", err, want)
			}
			f.unchanged(whole.Key.UploadID())
		})
	}
}

// Three groups in a chain: A+B, then B+C covering A+B, then C+D covering both.
func TestRepeatChainCoversEachHeldPiece(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	ab := repeatChunk(t, repeatOwner, 1000, 1060, "A+B", nil)
	c := repeatChunk(t, repeatOwner, 1060, 1090, "C", nil)
	d := repeatChunk(t, repeatOwner, 1090, 1120, "D", nil)
	if _, err := f.admit(repeatContent("1"), []session.Chunk{ab}); err != nil {
		t.Fatal(err)
	}
	f.settle(ab.Key)
	if _, err := f.admit(repeatContent("2"), []session.Chunk{c}, ab.Key); err != nil {
		t.Fatal(err)
	}
	f.settle(c.Key)
	if got := f.candidates(1050, 1120, nil); len(got) != 2 {
		t.Fatalf("both held pieces should be offered: %v", got)
	}
	last, err := f.admit(repeatContent("3"), []session.Chunk{d}, ab.Key, c.Key)
	if err != nil {
		t.Fatal(err)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks`); n != 3 {
		t.Fatalf("%d chunks for three pieces of sound", n)
	}
	if st := f.status(last); st.Total != 3 {
		t.Fatalf("chain receipt: %+v", st)
	}
}

// Only the same owner, device, source, lock, generation and epoch, with a
// trusted clock and no bound conversation, can be a proof.
func TestRepeatCandidatesKeepTheirScope(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	base := repeatChunk(t, repeatOwner, 1000, 1060, "base", nil)
	others := []session.Chunk{
		repeatChunk(t, repeatOwner, 1000, 1060, "device", func(m *session.Metadata) { m.ClientDeviceID = "other" }),
		repeatChunk(t, repeatOwner, 1000, 1060, "source", func(m *session.Metadata) { m.Source = "phone" }),
		repeatChunk(t, repeatOwner, 1000, 1060, "locked", func(m *session.Metadata) { m.Locked = true }),
		repeatChunk(t, repeatOwner, 1000, 1060, "generation", func(m *session.Metadata) { m.PrivacyGeneration = 2 }),
		repeatChunk(t, repeatOwner, 1000, 1060, "clock", func(m *session.Metadata) { m.UntrustedCapture = true }),
	}
	for i, c := range append([]session.Chunk{base}, others...) {
		if _, err := f.admit(repeatContent(string(rune('a'+i))), []session.Chunk{c}); err != nil {
			t.Fatal(err)
		}
	}
	stranger := repeatChunk(t, "stranger", 1000, 1060, "stranger", nil)
	if err := f.q.Tenant(t.Context(), "stranger", func(sc *queue.Scope) error {
		_, _, err := f.s.Admit(t.Context(), sc.Admitting(), stranger)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.s.pool.Exec(t.Context(), `UPDATE session_chunks SET state='complete',settled_at=clock_timestamp()`); err != nil {
		t.Fatal(err)
	}
	if got := f.candidates(1010, 1050, nil); len(got) != 1 || got[0] != base.Key {
		t.Fatalf("only the same scope may be offered: %v", got)
	}
	if got := f.candidates(1010, 1050, func(q *RepeatQuery) { q.Epoch = 2 }); len(got) != 0 {
		t.Fatalf("another epoch's chunk was offered: %v", got)
	}
	if got := f.candidates(1061, 1100, nil); len(got) != 0 {
		t.Fatalf("audio outside the capture was offered: %v", got)
	}
}

// B+C covers B and its new audio C fails. The retry must cut B+C the same way, or its receipt refuses it for good.
func TestRetryOfAFailedUploadIsCutByItsOwnReceipt(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	f.s.SecondTranscriber = true
	raw, err := os.ReadFile("../sessionprivacy/migrations/005_refused_staging.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err = f.s.pool.Exec(t.Context(), string(raw)); err != nil {
		t.Fatal(err)
	}
	held := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err = f.admit(repeatContent("A+B"), []session.Chunk{held}); err != nil {
		t.Fatal(err)
	}
	f.settle(held.Key)
	tail := repeatChunk(t, repeatOwner, 1120, 1180, "C", nil)
	first, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}, held.Key)
	if err != nil {
		t.Fatal(err)
	}
	// Another upload holds C too by the time of the retry. It is not on this receipt.
	later := repeatChunk(t, repeatOwner, 1120, 1240, "C+D", nil)
	if _, err = f.admit(repeatContent("C+D"), []session.Chunk{later}); err != nil {
		t.Fatal(err)
	}
	f.settle(later.Key)
	if _, err = f.s.pool.Exec(t.Context(), `UPDATE session_chunks SET state='failed',settled_at=NULL WHERE chunk_key=$1`, tail.Key); err != nil {
		t.Fatal(err)
	}
	// The covered piece's stored audio is not needed: its key and times are enough to cut B+C the same way.
	if receipt := f.receipt("B+C"); receipt == nil || !receipt.Committed || len(receipt.Chunks) != 2 {
		t.Fatalf("receipt = %+v", receipt)
	} else {
		for _, piece := range receipt.Chunks {
			want := held
			if piece.Key == tail.Key {
				want = tail
			}
			if piece.Key != want.Key || *piece.Start != want.CaptureStart || *piece.End != want.CaptureEnd ||
				piece.Complete != (want.Key == held.Key) {
				t.Fatalf("piece = %+v, want %s", piece, want.Key)
			}
		}
	}
	if again, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}, held.Key); err != nil || again != first {
		t.Fatalf("retry = %s %v, first %s", again, err, first)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE state='pending'`); n != 1 {
		t.Fatalf("%d chunks pending after the retry; C must be transcribed", n)
	}
}

// Only a committed receipt fixes a cut. A piece that a purge removed has no times and is not waited for.
func TestReceiptBeforeCommitAndAfterAPurge(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	if receipt := f.receipt("A+B"); receipt != nil {
		t.Fatalf("receipt before any attempt: %+v", receipt)
	}
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
		t.Fatal(err)
	}
	if receipt := f.receipt("A+B"); receipt == nil || !receipt.Committed || receipt.Chunks[0].Complete {
		t.Fatalf("a pending piece reads as finished: %+v", receipt)
	}
	for _, change := range []string{`UPDATE session_external_receipts SET committed=false`, `DELETE FROM session_chunks`} {
		if _, err := f.s.pool.Exec(t.Context(), change); err != nil {
			t.Fatal(err)
		}
	}
	receipt := f.receipt("A+B")
	if receipt == nil || receipt.Committed || len(receipt.Chunks) != 1 {
		t.Fatalf("uncommitted receipt: %+v", receipt)
	}
	if piece := receipt.Chunks[0]; piece.Key != whole.Key || piece.Start != nil || piece.End != nil || !piece.Complete {
		t.Fatalf("removed piece: %+v", piece)
	}
}

// A deleted recording is never a proof, and covering it neither revives it
// nor issues a receipt; the edge then sends the audio again.
func TestRepeatOfDeletedRecordingIsRefused(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
		t.Fatal(err)
	}
	f.settle(whole.Key)
	if _, err := f.s.pool.Exec(t.Context(), `UPDATE sessions SET deleted_at=clock_timestamp()`); err != nil {
		t.Fatal(err)
	}
	if got := f.candidates(1060, 1120, nil); len(got) != 0 {
		t.Fatalf("deleted audio offered: %v", got)
	}
	if _, err := f.admit(repeatContent("B"), nil, whole.Key); !errors.Is(err, session.ErrCoveredChanged) {
		t.Fatalf("covering deleted audio: %v", err)
	}
	f.unchanged(whole.Key.UploadID())
	if n := f.count(`SELECT count(*) FROM sessions WHERE deleted_at IS NULL`); n != 0 {
		t.Fatalf("%d sessions revived", n)
	}
}

// Two groups admitted at the same moment each saw nothing held: neither may
// cover the other's chunk, which was not committed when it looked.
func TestRepeatCannotCoverUncommittedAudio(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	racing := repeatChunk(t, repeatOwner, 1000, 1120, "racing", nil)
	if _, err := f.admit(repeatContent("B"), nil, racing.Key); !errors.Is(err, session.ErrCoveredChanged) {
		t.Fatalf("covered a chunk that does not exist: %v", err)
	}
	if n := f.count(`SELECT count(*) FROM session_external_receipts`); n != 0 {
		t.Fatalf("refused repeat registered %d receipts", n)
	}
}

// An exact retry of a covered upload returns the same receipt.
func TestRepeatRetryKeepsItsReceipt(t *testing.T) {
	t.Parallel()
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
		t.Fatal(err)
	}
	f.settle(whole.Key)
	tail := repeatChunk(t, repeatOwner, 1120, 1180, "C", nil)
	first, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}, whole.Key)
	if err != nil {
		t.Fatal(err)
	}
	again, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}, whole.Key)
	if err != nil || again != first {
		t.Fatalf("retry: %s %v, first %s", again, err, first)
	}
	if _, err := f.admit(repeatContent("B+C"), []session.Chunk{tail}); !errors.Is(err, ErrReceiptConflict) {
		t.Fatalf("an upload's receipt must not change: %v", err)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks`); n != 2 {
		t.Fatalf("%d chunks after a retry", n)
	}
}
