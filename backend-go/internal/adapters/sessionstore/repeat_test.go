package sessionstore

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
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

func (f repeatFixture) candidates(start, end float64, content string, change func(*RepeatQuery)) []session.IdempotencyKey {
	q := RepeatQuery{Epoch: 1, Source: "omi", Device: "phone", Start: start, End: end, ContentID: content}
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

func (f repeatFixture) count(query string) int {
	var n int
	if err := f.s.pool.QueryRow(f.t.Context(), query).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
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

// The phone sends A+B, loses the reply, then sends B alone and later B+C. The
// edge proved B identical to the held A+B chunk, so only C is transcribed.
func TestRebundledFileIsNotTranscribedTwice(t *testing.T) {
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	first, err := f.admit(repeatContent("A+B"), []session.Chunk{whole})
	if err != nil {
		t.Fatal(err)
	}
	if got := f.candidates(1060, 1120, repeatContent("B"), nil); len(got) != 1 || got[0] != whole.Key {
		t.Fatalf("held A+B is not offered for B: %v", got)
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
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE state='pending'`); n != 2 {
		t.Fatalf("%d chunks pending transcription for A+B and C", n)
	}
	// Each receipt reports the earlier piece it repeats: nothing is done yet.
	for handle, total := range map[string]int{first: 1, alone: 1, both: 2} {
		if st := f.status(handle); st.Total != total || st.Status != "queued" {
			t.Fatalf("%s: %+v", handle, st)
		}
	}
	if _, err := f.s.pool.Exec(t.Context(), `UPDATE session_chunks SET state='failed',settled_at=clock_timestamp()
		WHERE chunk_key=$1`, whole.Key); err != nil {
		t.Fatal(err)
	}
	if st := f.status(alone); st.Status != "failed" {
		t.Fatalf("a repeat of failed audio must not read as done: %+v", st)
	}
	if got := f.candidates(1060, 1120, repeatContent("D"), nil); len(got) != 0 {
		t.Fatalf("failed audio is no proof: %v", got)
	}
}

// Three groups in a chain: A+B, then B+C covering A+B, then C+D covering both.
func TestRepeatChainCoversEachHeldPiece(t *testing.T) {
	f := newRepeatFixture(t)
	ab := repeatChunk(t, repeatOwner, 1000, 1060, "A+B", nil)
	c := repeatChunk(t, repeatOwner, 1060, 1090, "C", nil)
	d := repeatChunk(t, repeatOwner, 1090, 1120, "D", nil)
	if _, err := f.admit(repeatContent("1"), []session.Chunk{ab}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.admit(repeatContent("2"), []session.Chunk{c}, ab.Key); err != nil {
		t.Fatal(err)
	}
	if got := f.candidates(1050, 1120, repeatContent("3"), nil); len(got) != 2 {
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
	if got := f.candidates(1010, 1050, repeatContent("z"), nil); len(got) != 1 || got[0] != base.Key {
		t.Fatalf("only the same scope may be offered: %v", got)
	}
	if got := f.candidates(1010, 1050, repeatContent("z"), func(q *RepeatQuery) { q.Epoch = 2 }); len(got) != 0 {
		t.Fatalf("another epoch's chunk was offered: %v", got)
	}
	if got := f.candidates(1061, 1100, repeatContent("z"), nil); len(got) != 0 {
		t.Fatalf("audio outside the capture was offered: %v", got)
	}
	// An upload's own earlier attempt is not a repeat of itself.
	if got := f.candidates(1010, 1050, repeatContent("a"), nil); len(got) != 0 {
		t.Fatalf("own content offered: %v", got)
	}
}

// A deleted recording is never a proof, and covering it neither revives it
// nor issues a receipt; the edge then sends the audio again.
func TestRepeatOfDeletedRecordingIsRefused(t *testing.T) {
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.s.pool.Exec(t.Context(), `UPDATE sessions SET deleted_at=clock_timestamp()`); err != nil {
		t.Fatal(err)
	}
	if got := f.candidates(1060, 1120, repeatContent("B"), nil); len(got) != 0 {
		t.Fatalf("deleted audio offered: %v", got)
	}
	if _, err := f.admit(repeatContent("B"), nil, whole.Key); !errors.Is(err, session.ErrCoveredChanged) {
		t.Fatalf("covering deleted audio: %v", err)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE cardinality(upload_ids)>1`) +
		f.count(`SELECT count(*) FROM sessions WHERE deleted_at IS NULL`) +
		f.count(`SELECT count(*) FROM session_external_receipts WHERE handle<>'`+whole.Key.UploadID()+`'`); n != 0 {
		t.Fatalf("a refused repeat left %d rows behind", n)
	}
}

// Two groups admitted at the same moment each saw nothing held: neither may
// cover the other's chunk, which was not committed when it looked.
func TestRepeatCannotCoverUncommittedAudio(t *testing.T) {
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
	f := newRepeatFixture(t)
	whole := repeatChunk(t, repeatOwner, 1000, 1120, "A+B", nil)
	if _, err := f.admit(repeatContent("A+B"), []session.Chunk{whole}); err != nil {
		t.Fatal(err)
	}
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
