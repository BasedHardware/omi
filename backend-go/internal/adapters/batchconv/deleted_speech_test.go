package batchconv

import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type deletedCase struct {
	Name          string                    `json:"name"`
	Device        string                    `json:"device"`
	Deleted       map[string]map[string]any `json:"deleted"`
	Conversations map[string]map[string]any `json:"conversations"`
	DayList       []any                     `json:"day_list"`
	Words         [][2]float64              `json:"words"`
	Expect        []string                  `json:"expect"`
}

func deletedCases(t *testing.T) (time.Time, []deletedCase) {
	t.Helper()
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/deleted_speech_cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var shared struct {
		Start time.Time     `json:"start"`
		Cases []deletedCase `json:"cases"`
	}
	if err = json.Unmarshal(raw, &shared); err != nil || len(shared.Cases) == 0 {
		t.Fatalf("fixture: %v", err)
	}
	return shared.Start, shared.Cases
}

// dated turns the fixture's seconds after start into stored times.
func dated(start time.Time, raw any, key string) any {
	switch v := raw.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for name, item := range v {
			if out[name] = item; name != "transcript_segments" { // Its times count from the start of the conversation.
				out[name] = dated(start, item, name)
			}
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = dated(start, item, "")
		}
		return out
	case float64:
		if slices.Contains([]string{"created_at", "started_at", "finished_at", "deleted_at", "start", "end"}, key) {
			return start.Add(time.Duration(v) * time.Second)
		}
	}
	return raw
}

func (b *v3Bench) arrange(t *testing.T, start time.Time, tc deletedCase) {
	t.Helper()
	user := b.Raw.Collection("users").Doc(testSessionOwner)
	set := func(collection, id string, fields any) {
		if _, err := user.Collection(collection).Doc(id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	for id, mark := range tc.Deleted {
		set("deleted_conversations", id, dated(start, mark, ""))
	}
	for id, row := range tc.Conversations {
		set("conversations", id, dated(start, row, ""))
	}
	if len(tc.DayList) > 0 {
		set("sync_assignment", start.Format(time.DateOnly), map[string]any{"entries": dated(start, tc.DayList, "")})
	}
}

func TestWhichWordsOfLateSoundMayStillBeShown(t *testing.T) {
	start, cases := deletedCases(t)
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			b := openV3(t)
			b.arrange(t, start, tc)
			first, last := tc.Words[0][0], tc.Words[len(tc.Words)-1][1]
			at := float64(start.Unix()) + first
			media := rules.AssignmentMedia{CaptureAt: at}
			for i, word := range tc.Words {
				media.Words = append(media.Words, rules.AssignmentWord{Text: fmt.Sprint(i), Start: word[0] - first, End: word[1] - first})
			}
			deleted, err := b.writer.deletedWhile(t.Context(), b.a, b.row,
				[]session.Chunk{{CaptureStart: at, CaptureEnd: at + last - first}})
			if err != nil {
				t.Fatal(err)
			}
			var got, want []string
			gone, _, _ := b.writer.deletedIn(deleted, media, tc.Device)
			for i, word := range media.Words {
				if !gone[i] {
					got = append(got, word.Text)
				}
			}
			for i, verdict := range tc.Expect {
				if verdict == "keep" {
					want = append(want, fmt.Sprint(i))
				}
			}
			if !slices.Equal(got, want) {
				t.Fatalf("shown %v, want %v", got, want)
			}
			// Sound is left untranscribed only when every word of it is certainly deleted.
			untranscribed, err := b.writer.Deleted(t.Context(), b.a, session.Chunk{UID: b.row.UID, CaptureStart: at, CaptureEnd: at + last - first,
				Metadata: json.RawMessage(fmt.Sprintf(`{"client_device_id":%q}`, tc.Device))})
			certain := !slices.ContainsFunc(tc.Expect, func(verdict string) bool { return verdict != "drop" })
			if err != nil || untranscribed != certain {
				t.Fatalf("untranscribed %v, want %v: %v", untranscribed, certain, err)
			}
		})
	}
}

// deletedUpload is an upload that names no conversation, beside one its owner deleted.
func deletedUpload(t *testing.T, from, until int64, v3 bool) (*v3Bench, map[string]int) {
	t.Helper()
	b := openV3(t)
	b.row.Metadata.V3 = v3
	ops := map[string]int{}
	b.writer.Count = func(path, op string, n int) { ops[path+"/"+op] += n }
	if _, err := b.Raw.Collection("users").Doc(testSessionOwner).Collection("deleted_conversations").Doc("gone").Set(t.Context(),
		map[string]any{"created_at": time.Unix(from, 0), "started_at": time.Unix(from, 0), "finished_at": time.Unix(until, 0),
			"deleted_at": time.Unix(180, 0), "client_device_id": "ios_01234567", "client_session_id": nil}); err != nil {
		t.Fatal(err)
	}
	b.initialize(t)
	return b, ops
}

// decided takes the deleted words out of chunks that are first shown, as Store.flush does.
func (b *v3Bench) decided(t *testing.T, chunks ...session.Chunk) (shown []session.Chunk, found map[session.IdempotencyKey]session.DeletedWords) {
	t.Helper()
	found, err := b.writer.DeletedWords(t.Context(), b.a, b.row, chunks)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range chunks {
		words, gone := found[c.Key]
		if gone && words.Shown == nil {
			continue
		}
		if gone {
			c.Result, c.Metadata = words.Shown, apart(t, words.ShownWithout)
		}
		shown = append(shown, c)
	}
	return shown, found
}

func apart(t *testing.T, without [][2]float64) json.RawMessage {
	t.Helper()
	raw, err := json.Marshal(session.Metadata{ClientDeviceID: "ios_01234567", TakenApart: true, DeletedTime: without})
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func onPhone(c session.Chunk) session.Chunk {
	c.Metadata = json.RawMessage(`{"client_device_id":"ios_01234567"}`)
	return c
}

// The words of late sound wait to be asked for, and nothing that is shown has them, also not when more sound arrives.
func TestLateSoundOfADeletedConversationMakesNoNewOne(t *testing.T) {
	for name, v3 := range map[string]bool{"v3": true, "before v3": false} {
		t.Run(name, func(t *testing.T) {
			b, ops := deletedUpload(t, 90, 130, v3)
			first, second := onPhone(sessionResult(b.row, 100, "first")), onPhone(sessionResult(b.row, 101.5, "second"))
			shown, found := b.decided(t, first, second)
			if len(shown) != 0 || len(found) != 2 || ops["deleted_speech/deleted"] != 2 {
				t.Fatalf("%d shown, %d hidden, %v", len(shown), len(found), ops)
			}
			b.row.CaptureEnd = 151
			chunks, _ := b.decided(t, onPhone(sessionResult(b.row, 140, "later")), onPhone(sessionResult(b.row, 150, "end")))
			for i, want := range []string{"Later", "Later end"} {
				b.row.Revision = int64(i + 2)
				b.flush(t, chunks[:1+i]...)
				b.row.Flushed, b.row.FirstFlush = b.row.Revision, false
				if text := b.text(t, "session"); !strings.EqualFold(strings.Join(strings.Fields(text), " "), want) {
					t.Fatalf("text %q, want %q", text, want)
				}
			}
			// What an operator brings back is a chunk like any other. Another deletion can hide it once more.
			back := second
			back.Key, back.Result, back.Metadata = "back", found["second"].Hidden, found["second"].Metadata
			var meta session.Metadata
			if err := json.Unmarshal(back.Metadata, &meta); err != nil || !meta.Returned || meta.TakenApart || meta.ClientDeviceID != "ios_01234567" || len(meta.DeletedTime) != 0 {
				t.Fatalf("%+v %v", meta, err)
			}
			if again, _ := b.decided(t, back); len(again) != 0 {
				t.Fatal("words that are still deleted came back")
			}
		})
	}
}

// Every word of a piece is in one of its two parts, with the sound around it, and nothing else of the result changes.
func TestATakenApartPieceLosesNothing(t *testing.T) {
	media := rules.AssignmentMedia{AudioSeconds: 10, Words: []rules.AssignmentWord{{Start: 1, End: 2}, {Start: 4, End: 5}, {Start: 8, End: 9}}}
	c := session.Chunk{Result: json.RawMessage(`{"audio_seconds":10,"words":[{"word":"a","x":1},{"word":"b"},{"word":"c"}],"other":{"kept":true}}`)}
	meta := session.Metadata{ClientDeviceID: "ios", PhoneRetry: true, HoldContent: "held", ConversationID: "donor", Language: "en"}
	part, err := takeApart(c, meta, media, []bool{false, true, false})
	if err != nil {
		t.Fatal(err)
	}
	same := func(name string, got json.RawMessage, want string) {
		t.Helper()
		ordered := func(raw []byte) string { // JSON with its keys in order.
			var value any
			if bad := json.Unmarshal(raw, &value); bad != nil {
				t.Fatalf("%s: %s: %v", name, raw, bad)
			}
			out, bad := json.Marshal(value)
			if bad != nil {
				t.Fatal(bad)
			}
			return string(out)
		}
		if ordered(got) != ordered([]byte(want)) {
			t.Fatalf("%s: %s, want %s", name, got, want)
		}
	}
	same("shown", part.Shown, `{"audio_seconds":10,"words":[{"word":"a","x":1},{"word":"c"}],"other":{"kept":true}}`)
	same("hidden", part.Hidden, `{"audio_seconds":10,"words":[{"word":"b"}],"other":{"kept":true}}`)
	back, err := json.Marshal(session.Metadata{ClientDeviceID: "ios", Language: "en", Returned: true, DeletedTime: [][2]float64{{0, 4}, {5, 10}}})
	if err != nil {
		t.Fatal(err)
	}
	same("metadata", part.Metadata, string(back))
	if !slices.Equal(part.ShownWithout, [][2]float64{{2, 8}}) {
		t.Fatalf("shown without %v", part.ShownWithout)
	}
	if part, err = takeApart(c, meta, media, []bool{true, true, true}); err != nil || part.Shown != nil {
		t.Fatalf("%s %v", part.Shown, err)
	}
	c.Result = json.RawMessage(`{"words":[]}`)
	if _, err = takeApart(c, meta, media, []bool{true, false, false}); !errors.Is(err, session.ErrInvalid) {
		t.Fatalf("%v", err)
	}
}

// A conversation protects late sound of a deleted time when it shows some of that time itself. If its transcript cannot
// be read, it may.
func TestOnlyAConversationThatShowsDeletedTimeProtectsIt(t *testing.T) {
	line := func(start, end float64) map[string]any {
		return map[string]any{"text": "words", "start": start, "end": end}
	}
	for name, tc := range map[string]struct {
		lines any
		more  map[string]any
		want  string
	}{
		"it shows a line of it":          {lines: []any{line(5, 7.5), line(13, 17)}, want: "before deleted after"},
		"it reaches over it":             {lines: []any{line(5, 7.5), line(22, 24)}, want: "before after"},
		"its line reaches over it":       {lines: []any{line(5, 24)}, want: "before after"},
		"it has a short line next to it": {lines: []any{line(5, 9), line(20.1, 20.7), line(22, 24)}, want: "before after"},
		"it ends before it":              {lines: []any{line(5, 8)}, want: "before"},
		"it was cut from this one":       {lines: []any{line(5, 7.5), line(22, 24)}, more: map[string]any{"v3_recording_ids": []any{"session"}}, want: "before after"},
		"its transcript is damaged":      {lines: []byte("damaged"), more: map[string]any{"transcript_segments_compressed": true}, want: "before deleted after"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			card := map[string]any{"client_device_id": "ios", "created_at": time.Unix(100, 0), "started_at": time.Unix(100, 0),
				"finished_at": time.Unix(130, 0), "transcript_segments": tc.lines}
			maps.Copy(card, tc.more)
			for path, fields := range map[string]map[string]any{"conversations/card": card, "deleted_conversations/gone": {
				"client_session_id": nil, "client_device_id": "ios", "created_at": time.Unix(110, 0), "started_at": time.Unix(110, 0),
				"finished_at": time.Unix(120, 0), "deleted_at": time.Unix(500, 0)}} {
				if _, err := b.Raw.Doc("users/"+testSessionOwner+"/"+path).Set(t.Context(), fields); err != nil {
					t.Fatal(err)
				}
			}
			reader, err := b.writer.deletedWhile(t.Context(), b.a, b.row, []session.Chunk{{CaptureStart: 100, CaptureEnd: 130}})
			if err != nil {
				t.Fatal(err)
			}
			media := rules.AssignmentMedia{CaptureAt: 100, Words: []rules.AssignmentWord{
				{Text: "before", Start: 7, End: 8}, {Text: "deleted", Start: 15, End: 16}, {Text: "after", Start: 22, End: 23}}}
			gone, _, _ := b.writer.deletedIn(reader, media, "ios")
			var texts []string
			for i, word := range media.Words {
				if !gone[i] {
					texts = append(texts, word.Text)
				}
			}
			if got := strings.Join(texts, " "); got != tc.want {
				t.Fatalf("%q, want %q", got, tc.want)
			}
		})
	}
}

// How long hidden words can be brought back is counted from the last deletion that hid some of them, and no other one.
func TestHiddenWordsKnowTheLastDeletionBehindThem(t *testing.T) {
	mark := func(id string, from, until, deleted int64) timedMark {
		return timed(map[string]any{"client_session_id": nil, "client_device_id": "ios", "started_at": time.Unix(from, 0),
			"finished_at": time.Unix(until, 0), "deleted_at": time.Unix(deleted, 0)}, id)
	}
	reader := &deletedReader{marks: []timedMark{mark("second", 120, 130, 700), mark("first", 100, 118, 500), mark("later one", 300, 400, 900)}}
	media := rules.AssignmentMedia{CaptureAt: 100, Words: []rules.AssignmentWord{{Text: "one", Start: 7, End: 8}, {Text: "two", Start: 25, End: 26}}}
	if _, deleted, _ := (SessionWriter{}).deletedIn(reader, media, "ios"); !deleted.at.Equal(time.Unix(700, 0)) || !slices.Equal(deleted.by, []string{"second", "first"}) {
		t.Fatalf("deleted at %v by %v", deleted.at, deleted.by)
	}
}

func TestSoundOfDeletedWordsIsLeftOutOfTheSavedAudio(t *testing.T) {
	b, _ := deletedUpload(t, 50, 96, true)
	chunks, found := b.decided(t, onPhone(sessionResult(b.row, 100, "first")), onPhone(sessionResult(b.row, 101.5, "second")))
	if len(chunks) != 1 || DeletedSound(chunks[0]) != nil || !slices.Equal(found["first"].ShownWithout, [][2]float64{{0, 1}}) {
		t.Fatalf("%d shown, %v", len(chunks), found)
	}
	if sound := DeletedSound(session.Chunk{Metadata: apart(t, found["first"].ShownWithout)}); !slices.Equal(sound, [][2]float64{{0, 1}}) {
		t.Fatalf("%v", sound)
	}
	media := rules.AssignmentMedia{AudioSeconds: 10}
	for _, start := range []float64{8, 0, 2, 5} {
		media.Words = append(media.Words, rules.AssignmentWord{Start: start, End: start + 1})
	}
	for _, tc := range []struct {
		gone []bool // For the words at 8, 0, 2 and 5 s.
		want [][2]float64
	}{
		{[]bool{false, false, false, false}, nil},
		{[]bool{false, true, true, false}, [][2]float64{{0, 5}}},
		{[]bool{false, false, true, false}, [][2]float64{{1, 5}}},
		{[]bool{true, true, false, false}, [][2]float64{{0, 2}, {6, 10}}},
		{[]bool{true, true, true, true}, [][2]float64{{0, 10}}},
	} {
		if got := between(media, tc.gone); !slices.Equal(got, tc.want) {
			t.Fatalf("%v: %v, want %v", tc.gone, got, tc.want)
		}
	}
}

// Such a session waits for a result that can be read, as it does without the deletion.
func TestAnUnreadableChunkBesideDeletedOnesIsNotSilence(t *testing.T) {
	b, _ := deletedUpload(t, 90, 130, true)
	bad := onPhone(sessionResult(b.row, 200, "bad"))
	bad.Result = []byte(`{"audio_seconds":"x"}`)
	b.row.CaptureEnd = 201
	chunks, _ := b.decided(t, onPhone(sessionResult(b.row, 100, "gone")), bad)
	if err := b.writer.Flush(t.Context(), b.a, b.row, chunks); !errors.Is(err, ErrPlan) {
		t.Fatalf("%v", err)
	}
}

func TestOnlyDeletedWordsAreMissing(t *testing.T) {
	b, ops := deletedUpload(t, 50, 96, true)
	chunks, _ := b.decided(t, onPhone(sessionResult(b.row, 100, "first")), onPhone(sessionResult(b.row, 101.5, "second")))
	b.flush(t, chunks...)
	if text := b.text(t, "session"); text != "Second" || ops["deleted_speech/deleted"] != 1 || ops["flush/skipped_result"] != 0 {
		t.Fatalf("text %q, %v", text, ops)
	}
}

func TestAnUploadWithNothingDeletedNearItCostsOneEmptyQuery(t *testing.T) {
	b := openV3(t)
	ops := map[string]int{}
	b.writer.Count = func(path, op string, n int) { ops[path+"/"+op] += n }
	b.initialize(t)
	chunks, _ := b.decided(t, onPhone(sessionResult(b.row, 100, "speech")))
	b.flush(t, chunks...)
	if text := b.text(t, "session"); text != "Speech" || ops["deleted_speech/read"] != 2 {
		t.Fatalf("text %q, %v", text, ops)
	}
}

func TestSoundAnsweredElsewhereIsNotCompared(t *testing.T) {
	b, ops := deletedUpload(t, 90, 130, true)
	native, untrusted := b.row, b.row
	native.Kind, untrusted.Metadata.UntrustedCapture = session.NativeRecord, true
	for _, row := range []session.Session{native, untrusted} {
		if deleted, err := b.writer.deletedWhile(t.Context(), b.a, row, []session.Chunk{sessionResult(row, 100, "speech")}); len(deleted.marks) != 0 || err != nil {
			t.Fatalf("%v %v", deleted, err)
		}
	}
	if ops["deleted_speech/read"] != 0 {
		t.Fatalf("operations: %v", ops)
	}
}

func TestTooManyConversationsToTellLeavesTheWords(t *testing.T) {
	r := &deletedReader{full: true, marks: []timedMark{{id: "gone", device: "ios", start: 0, end: 60, fields: map[string]any{"client_session_id": nil}}}}
	if gone := r.at("ios", 10, 20); len(gone.known)+len(gone.possible) != 0 {
		t.Fatalf("%v", gone)
	}
}

func TestAFailedCheckLeavesTheSoundForTheNextTry(t *testing.T) {
	b, _ := deletedUpload(t, 90, 130, true)
	other := queuetest.Admitting(t, "someone-else")
	if _, err := b.writer.deletedWhile(t.Context(), other, b.row, []session.Chunk{sessionResult(b.row, 100, "speech")}); !errors.Is(err, docstore.ErrOwnerMismatch) {
		t.Fatalf("%v", err)
	}
	if text := b.text(t, "session"); strings.Contains(text, "Speech") {
		t.Fatal(text)
	}
}
