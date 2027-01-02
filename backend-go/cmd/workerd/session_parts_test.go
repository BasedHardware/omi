package main

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math/rand/v2"
	"slices"
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	partsSecret    = "0123456789abcdef0123456789abcdef"
	partsStart     = 1_766_000_000.0
	partsChunkSecs = 106.0
)

// partsVocabulary is a fixed set of made-up words, with no word list from the host. Drawn by a
// Zipf law, speech built from it repeats words as real speech does. The words are long, so a
// transcript reaches the size limit with few words for each flush to decode.
var partsVocabulary = func() []string {
	rng := rand.New(rand.NewPCG(3, 5))
	words := make([]string, 20000)
	for i := range words {
		b := make([]byte, 64+rng.IntN(128))
		for j := range b {
			b[j] = byte('a' + rng.IntN(26))
		}
		words[i] = string(b)
	}
	return words
}()

// partsResults caches each chunk's result, because every flush sends every chunk again.
var partsResults = struct {
	sync.Mutex
	byChunk map[int]partsResult
}{byChunk: map[int]partsResult{}}

type partsResult struct {
	body   []byte
	speech float64
}

// partsChunk is chunk i of a long upload: 106 s of word-level speech, about 50 KB of result. Long
// chunks keep the piece count, and so the number of emulator flushes, small for a long recording.
func partsChunk(row session.Session, i int, revision int64) session.Chunk {
	meta, err := json.Marshal(row.Metadata)
	if err != nil {
		panic(err)
	}
	partsResults.Lock()
	result, ok := partsResults.byChunk[i]
	if !ok {
		result = partsSpeech(i)
		partsResults.byChunk[i] = result
	}
	partsResults.Unlock()
	capture := partsStart + float64(i)*partsChunkSecs
	return session.Chunk{Metadata: meta, UID: row.UID, Key: session.IdempotencyKey(fmt.Sprintf("chunk-%05d", i)), SessionID: row.ID,
		State: session.Complete, CaptureStart: capture, CaptureEnd: capture + partsChunkSecs, SpeechSeconds: result.speech,
		ResultRevision: revision, Kind: session.ExternalUpload, Result: slices.Clone(result.body)}
}

func partsSpeech(i int) partsResult {
	rng := rand.New(rand.NewPCG(uint64(i), 11))
	zipf := rand.NewZipf(rng, 1.07, 2, uint64(len(partsVocabulary)-1))
	type word struct {
		Word      string    `json:"word"`
		Speaker   string    `json:"speaker"`
		Timestamp []float64 `json:"timestamp"`
	}
	type turn struct {
		Start   float64 `json:"start"`
		End     float64 `json:"end"`
		Speaker string  `json:"speaker"`
	}
	var words []word
	var turns []turn
	speaker, run, at, speech := "SPEAKER_0"+strconv.Itoa(rng.IntN(3)), 0, 0.2, 0.0
	for at < partsChunkSecs-0.5 {
		if run > 6+rng.IntN(8) {
			speaker, run, at = "SPEAKER_0"+strconv.Itoa(rng.IntN(3)), 0, at+0.3
		}
		d := 0.15 + rng.Float64()*0.3
		if at+d > partsChunkSecs-0.05 {
			break
		}
		start, end := float64(int64(at*1000))/1000, float64(int64((at+d)*1000))/1000
		words = append(words, word{Word: partsVocabulary[zipf.Uint64()], Speaker: speaker, Timestamp: []float64{start, end}})
		if len(turns) == 0 || turns[len(turns)-1].Speaker != speaker {
			turns = append(turns, turn{Start: start, End: end, Speaker: speaker})
		} else {
			turns[len(turns)-1].End = end
		}
		speech += end - start
		at += d + 0.02 + rng.Float64()*0.08
		run++
	}
	result, err := json.Marshal(map[string]any{"audio_seconds": partsChunkSecs, "speech_seconds": speech, "words_provider": "deepgram",
		"language": "en", "words": words, "diarization": map[string]any{"turns": turns}, "speech_spans": turns})
	if err != nil {
		panic(err)
	}
	return partsResult{body: result, speech: speech}
}

type partsBench struct {
	db     docstoretest.Bench
	writer batchconv.SessionWriter
	ops    map[string]int
}

func openPartsBench(t *testing.T, enabled bool) *partsBench {
	t.Helper()
	b := &partsBench{db: docstoretest.Open(t), ops: map[string]int{}}
	b.writer = batchconv.SessionWriter{Docs: b.db.Store, Codec: crypt.New(partsSecret), Clock: clock.Fixed{T: time.Unix(1_766_100_000, 0)},
		Count: func(path, op string, n int) { b.ops[path+"/"+op] += n }}
	if enabled {
		b.writer.PartsEnabled = func(string) bool { return true }
	}
	return b
}

// start binds a new upload session for owner at level and publishes its first ten chunks.
func (b *partsBench) start(t *testing.T, owner, level string, keys []int) session.Session {
	t.Helper()
	ctx := t.Context()
	if _, err := b.db.Raw.Collection("users").Doc(owner).Set(ctx, map[string]any{"data_protection_level": level}); err != nil {
		t.Fatal(err)
	}
	row := session.Session{UID: owner, ID: "session", CaptureStart: partsStart, CaptureEnd: partsStart + 10*partsChunkSecs,
		Revision: 1, Kind: session.ExternalUpload}
	row.Metadata.ClientDeviceID, row.Metadata.Source = "ios_01234567", "omi"
	target, err := b.writer.Initialize(ctx, queuetest.Admitting(t, owner), row)
	if err != nil {
		t.Fatal(err)
	}
	row.ConversationID, row.Protection, row.ConversationVersion = target.ID, target.Protection, target.Version
	row.FirstFlush = true
	if err := b.flush(t, &row, keys[:10]); err != nil {
		t.Fatalf("first flush: %v", err)
	}
	row.FirstFlush = false
	return row
}

// flush publishes the next revision with the chunks named by keys.
func (b *partsBench) flush(t *testing.T, row *session.Session, keys []int) error {
	t.Helper()
	return b.flushContext(t.Context(), t, row, keys)
}

func (b *partsBench) flushContext(ctx context.Context, t *testing.T, row *session.Session, keys []int) error {
	t.Helper()
	chunks := make([]session.Chunk, len(keys))
	last := 0.0
	for i, key := range keys {
		chunks[i] = partsChunk(*row, key, row.Revision)
		last = max(last, chunks[i].CaptureEnd)
	}
	slices.SortFunc(chunks, func(a, b session.Chunk) int { return cmp.Compare(a.CaptureStart, b.CaptureStart) })
	row.CaptureEnd = last
	err := b.writer.Flush(ctx, queuetest.Admitting(t, row.UID), *row, chunks)
	if err == nil {
		row.Revision++
	}
	return err
}

func (b *partsBench) doc(t *testing.T, row session.Session) map[string]any {
	t.Helper()
	snap, err := b.db.Raw.Doc("users/" + row.UID + "/conversations/" + row.ConversationID).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

// children lists the transcript_parts documents under the conversation.
func (b *partsBench) children(t *testing.T, row session.Session) map[string][]byte {
	t.Helper()
	docs, err := b.db.Raw.Collection("users/" + row.UID + "/conversations/" + row.ConversationID + "/transcript_parts").Documents(t.Context()).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string][]byte{}
	for _, d := range docs {
		if d.Ref.ID == transcriptparts.MarkerID {
			out[d.Ref.ID] = nil // the retirement marker holds no blob
			continue
		}
		out[d.Ref.ID] = as[[]byte](t, d.Data()["blob"])
	}
	return out
}

// read is the Go API reader (storedcodec) on the stored document, loading parts from Firestore.
func (b *partsBench) read(t *testing.T, row session.Session) []any {
	t.Helper()
	fields := b.doc(t, row)
	children := b.children(t, row)
	got := storedcodec.Transcript(b.writer.Codec, row.UID, fields, func(m map[string]any) ([]any, error) {
		var blobs []any
		for _, key := range as[[]any](t, m["parts"]) {
			blob, ok := children[as[string](t, key)]
			if !ok {
				return nil, errors.New("missing part")
			}
			blobs = append(blobs, blob)
		}
		return blobs, nil
	})
	if got.Outcome != "ok" {
		t.Fatalf("reader outcome %s for form %s", got.Outcome, got.Form)
	}
	return got.Segments
}

func sequence(from, to int, skip ...int) []int {
	var out []int
	for i := from; i < to; i++ {
		if !slices.Contains(skip, i) {
			out = append(out, i)
		}
	}
	return out
}

func sameSegments(t *testing.T, got, want []any) {
	t.Helper()
	a, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	if string(a) != string(b) {
		t.Fatalf("read %d segments (%d bytes), want %d (%d bytes)", len(got), len(a), len(want), len(b))
	}
}

const longSession = 32

// A long enhanced upload passes 1 MiB inline. It saves in parts under the same conversation,
// reads back in full, takes late and new words, and retires the part they replace. Turning the
// switch off stops new promotions only: a new oversized session is refused as before, while
// the conversation already in parts keeps taking words in parts.
func TestLongSessionSavesInPartsAndTakesLateWords(t *testing.T) {
	t.Parallel()
	keys := sequence(0, longSession, 10, 20)
	off := openPartsBench(t, false)
	refused := off.start(t, "owner-off", "enhanced", keys)
	refusal := off.flush(t, &refused, keys)
	if refusal == nil || transcriptparts.Is(off.doc(t, refused)["transcript_segments"]) {
		t.Fatalf("an oversized transcript was stored with the switch off: %v", refusal)
	}
	t.Logf("without parts the flush fails: %v (cause %s)", refusal, sessionFailureCause(refusal))

	b := openPartsBench(t, true)
	row := b.start(t, "owner-parts", "enhanced", keys)
	if err := b.flush(t, &row, keys); err != nil {
		t.Fatalf("long flush: %v", err)
	}
	doc := b.doc(t, row)
	manifest, isManifest := doc["transcript_segments"].(map[string]any)
	if !isManifest || manifest["format"] != transcriptparts.Format || doc[transcriptparts.PresentField] != true {
		t.Fatalf("transcript is not in parts: %T", doc["transcript_segments"])
	}
	first := b.children(t, row)
	t.Logf("stored in %d parts and a tail", len(first))
	if size := transcriptparts.DocumentBytes("users/"+row.UID+"/conversations/"+row.ConversationID, doc); size > 900<<10 {
		t.Fatalf("parent holds %d bytes", size)
	}
	if doc[transcriptparts.TrackedField] != transcriptparts.Tracked(slices.Collect(func(yield func(string) bool) {
		for _, p := range as[[]any](t, manifest["parts"]) {
			if !yield(as[string](t, p)) {
				return
			}
		}
	})) {
		t.Fatal("the tracked fingerprint does not name the live parts")
	}

	// The same speech at the standard level fits inline: it is what the reader must return.
	inline := openPartsBench(t, true)
	plain := inline.start(t, "owner-parts", "standard", keys)
	if err := inline.flush(t, &plain, keys); err != nil {
		t.Fatal(err)
	}
	if _, isList := inline.doc(t, plain)["transcript_segments"].([]byte); !isList {
		t.Fatal("a standard transcript under the budget left the inline form")
	}
	sameSegments(t, b.read(t, row), inline.read(t, plain))

	// A late chunk inside the recording and new speech after its end.
	all := sequence(0, longSession+2, 20)
	if err := b.flush(t, &row, all); err != nil {
		t.Fatalf("late flush: %v", err)
	}
	if err := inline.flush(t, &plain, all); err != nil {
		t.Fatal(err)
	}
	sameSegments(t, b.read(t, row), inline.read(t, plain))
	after := b.children(t, row)
	live := as[[]any](t, as[map[string]any](t, b.doc(t, row)["transcript_segments"])["parts"])
	var retired []string
	for key := range first {
		if !slices.Contains(live, any(key)) {
			retired = append(retired, key)
			if _, kept := after[key]; !kept {
				t.Fatal("a retired part was deleted before its sweep")
			}
		}
	}
	snap, err := b.db.Raw.Doc("users/" + row.UID + "/conversations/" + row.ConversationID + "/transcript_parts/" + transcriptparts.MarkerID).Get(t.Context())
	if err != nil || len(retired) == 0 {
		t.Fatalf("late words retired %d parts: %v", len(retired), err)
	}
	queued := as[map[string]any](t, snap.Data()["parts"])
	for _, key := range retired {
		if _, ok := queued[key]; !ok {
			t.Fatal("a replaced part is not queued for retirement")
		}
	}

	// With the switch off, a second late chunk is still written in parts and adds to the
	// stored retirement queue.
	b.writer.PartsEnabled = nil
	if err = b.flush(t, &row, sequence(0, longSession+4)); err != nil {
		t.Fatalf("second late flush, switched off: %v", err)
	}
	if !transcriptparts.Is(b.doc(t, row)["transcript_segments"]) {
		t.Fatal("switching off took the conversation out of parts")
	}
	if err = inline.flush(t, &plain, sequence(0, longSession+4)); err != nil {
		t.Fatal(err)
	}
	sameSegments(t, b.read(t, row), inline.read(t, plain))
	snap, err = b.db.Raw.Doc("users/" + row.UID + "/conversations/" + row.ConversationID + "/transcript_parts/" + transcriptparts.MarkerID).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if again := as[map[string]any](t, snap.Data()["parts"]); len(again) <= len(queued) {
		t.Fatalf("the second retirement queued %d parts after %d", len(again), len(queued))
	}
}

// A small session keeps exactly the stored form it has today.
func TestSmallSessionStoredBytesAreUnchanged(t *testing.T) {
	t.Parallel()
	keys := sequence(0, 12)
	on, off := openPartsBench(t, true), openPartsBench(t, false)
	for _, level := range []string{"standard", "enhanced"} {
		a, b := on.start(t, "small-"+level, level, keys), off.start(t, "small-"+level, level, keys)
		if err := on.flush(t, &a, keys); err != nil {
			t.Fatal(err)
		}
		if err := off.flush(t, &b, keys); err != nil {
			t.Fatal(err)
		}
		withParts, without := on.doc(t, a), off.doc(t, b)
		if transcriptparts.Is(withParts["transcript_segments"]) || withParts[transcriptparts.PresentField] != nil ||
			withParts[transcriptparts.TrackedField] != nil || len(on.children(t, a)) != 0 {
			t.Fatalf("%s: a small transcript was changed for parts", level)
		}
		if len(withParts) != len(without) {
			t.Fatalf("%s: %d fields with parts allowed, %d without", level, len(withParts), len(without))
		}
		if level == "standard" && string(as[[]byte](t, withParts["transcript_segments"])) != string(as[[]byte](t, without["transcript_segments"])) {
			t.Fatal("standard transcript bytes changed")
		}
	}
}

// A write cut off after staging its parts commits nothing: the old transcript stays readable
// and no part exists that the parent does not name.
func TestAbortedPartsWriteLeavesNoOrphans(t *testing.T) {
	t.Parallel()
	keys := sequence(0, longSession)
	b := openPartsBench(t, true)
	row := b.start(t, "owner-abort", "enhanced", keys)
	before := b.read(t, row)
	ctx, cancel := context.WithCancel(t.Context())
	writes := 0
	count := b.writer.Count
	b.writer.Count = func(path, op string, n int) {
		count(path, op, n)
		if path == "flush" && op == "write" {
			if writes++; writes == 2 { // the parent update, then the first part
				cancel()
			}
		}
	}
	if err := b.flushContext(ctx, t, &row, keys); err == nil {
		t.Fatal("the cut-off write committed")
	}
	if writes < 2 {
		t.Fatal("the write was cut off before it staged a part")
	}
	if transcriptparts.Is(b.doc(t, row)["transcript_segments"]) || len(b.children(t, row)) != 0 {
		t.Fatal("a cut-off promotion left parts or a manifest")
	}
	sameSegments(t, b.read(t, row), before)

	b.writer.Count = count
	if err := b.flush(t, &row, keys); err != nil {
		t.Fatal(err)
	}
	stored := b.children(t, row)
	before = b.read(t, row)
	ctx, cancel = context.WithCancel(t.Context())
	writes = 0
	b.writer.Count = func(path, op string, n int) {
		count(path, op, n)
		if path == "flush" && op == "write" {
			if writes++; writes == 2 {
				cancel()
			}
		}
	}
	if err := b.flushContext(ctx, t, &row, sequence(0, longSession+6)); err == nil {
		t.Fatal("the cut-off rewrite committed")
	}
	after := b.children(t, row)
	if len(after) != len(stored) {
		t.Fatalf("a cut-off rewrite left %d parts where %d were stored", len(after), len(stored))
	}
	sameSegments(t, b.read(t, row), before)

}

// as asserts a stored value's type.
func as[T any](t *testing.T, v any) T {
	t.Helper()
	out, ok := v.(T)
	if !ok {
		t.Fatalf("stored %T, want %T", v, out)
	}
	return out
}
