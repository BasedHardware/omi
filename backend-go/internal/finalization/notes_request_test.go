package finalization

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const fixtureNotesPrompt = "Summarize this conversation. Return JSON containing title, overview and sections (an array of section body strings)."

func TestBackfillTranscriptText(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name     string
		segments []string
		want     []string
		invalid  bool
	}{
		{name: "nil", want: []string{}},
		{name: "blank and whitespace dropped", segments: []string{`{"text":"  "}`, `{"text":"\n"}`, `{"text":"hello"}`, `null`}, want: []string{"hello"}},
		{name: "nonblank text is not trimmed", segments: []string{`{"text":" hello "}`}, want: []string{" hello "}},
		{name: "missing text field is empty and dropped", segments: []string{`{"id":"s1"}`}, want: []string{}},
		{name: "non object is invalid", segments: []string{`1`}, invalid: true},
		{name: "string segment is invalid", segments: []string{`"hello"`}, invalid: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			var raw []json.RawMessage
			for _, segment := range tc.segments {
				raw = append(raw, json.RawMessage(segment))
			}
			got, err := transcriptText(raw)
			if tc.invalid {
				if !errors.Is(err, ErrInvalid) {
					t.Fatalf("err = %v, want ErrInvalid", err)
				}
				if _, ok := errors.AsType[queue.Classified](err); !ok {
					t.Fatal("invalid segment was not a classified queue error")
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			if len(got) != len(tc.want) {
				t.Fatalf("transcriptText() = %#v, want %#v", got, tc.want)
			}
			for i := range got {
				if got[i] != tc.want[i] {
					t.Fatalf("transcriptText()[%d] = %q, want %q", i, got[i], tc.want[i])
				}
			}
		})
	}
}

func TestBackfillNotesRequestDropsBlankTextAndKeepsSecretOutOfThePrompt(t *testing.T) {
	t.Parallel()
	claim := Claim{Intent: Intent{Trigger: rules.CaptureEnd, RequiresBYOK: true}}
	snapshot := Conversation{
		AppPlatform: "ios",
		Transcript: []json.RawMessage{
			json.RawMessage(`{"text":"  "}`),
			json.RawMessage(`{"text":"hello"}`),
		},
	}
	req, hash, err := notesRequest(claim, snapshot, "provider:not-a-secret")
	if err != nil {
		t.Fatal(err)
	}
	if req.Messages[0].Role != "system" || req.Messages[0].Text != fixtureNotesPrompt {
		t.Fatalf("system prompt = %#v", req.Messages[0])
	}
	if strings.Contains(req.Messages[1].Text, "not-a-secret") || strings.Contains(req.Step, "not-a-secret") || strings.Contains(hash, "not-a-secret") {
		t.Fatal("secret leaked into the notes request or its hash")
	}
	if !strings.Contains(req.Messages[1].Text, `"transcript":["hello"]`) {
		t.Fatalf("user message did not drop the blank segment: %s", req.Messages[1].Text)
	}
	sum := sha256.Sum256([]byte(req.Messages[1].Text))
	wantHash := hex.EncodeToString(sum[:])
	if hash != wantHash || req.Step != StepNotes+":json-v1:"+wantHash || req.Feature != notesFeature || req.AppPlatform != "ios" {
		t.Fatalf("hash/step = %s %s, want %s", hash, req.Step, wantHash)
	}
	if req.BYOK == nil || req.BYOK.Provider != "provider" || req.BYOK.Key != "not-a-secret" {
		t.Fatalf("BYOK = %#v", req.BYOK)
	}
	var parsed notesInput
	if err := json.Unmarshal([]byte(req.Messages[1].Text), &parsed); err != nil {
		t.Fatal(err)
	}
	if parsed.Feature != notesFeature || parsed.Trigger != rules.CaptureEnd || parsed.AppPlatform != "ios" || len(parsed.Transcript) != 1 || parsed.Transcript[0] != "hello" {
		t.Fatalf("parsed input = %+v", parsed)
	}
}

func TestBackfillNotesRequestRejectsASecretThatCannotBeSplit(t *testing.T) {
	t.Parallel()
	claim := Claim{Intent: Intent{Trigger: rules.SyncUpdate, RequiresBYOK: true}}
	cases := []struct {
		name, secret string
	}{
		{"empty", ""},
		{"no separator", "noseparator"},
		{"empty provider", ":key"},
		{"empty key", "provider:"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, _, err := notesRequest(claim, Conversation{}, tc.secret)
			if !errors.Is(err, ErrInvalid) {
				t.Fatalf("secret %q err = %v, want ErrInvalid", tc.secret, err)
			}
		})
	}
}

func TestBackfillNotesRequestIgnoresSecretWhenNotBYOK(t *testing.T) {
	t.Parallel()
	req, _, err := notesRequest(Claim{Intent: Intent{Trigger: rules.CaptureEnd}}, Conversation{}, "ignored:value")
	if err != nil {
		t.Fatal(err)
	}
	if req.BYOK != nil {
		t.Fatalf("non-BYOK claim stored a secret: %#v", req.BYOK)
	}
	if strings.Contains(req.Messages[1].Text, "ignored") {
		t.Fatal("non-BYOK secret leaked into the prompt")
	}
}

// notesPromptStub satisfies NotesPrompt. PrepareNotes is never called.
type notesPromptStub struct{}

func (notesPromptStub) PrepareNotes(context.Context, queue.Guarded, Claim, Conversation) (NotesPlan, error) {
	return NotesPlan{}, nil
}

func TestBackfillUsesServingNotesOnlyForSyncUpdateWithAPrompt(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		svc  Service
		trig rules.Trigger
		want bool
	}{
		{name: "nil prompt sync update uses the fixture", svc: Service{}, trig: rules.SyncUpdate, want: false},
		{name: "nil prompt capture end", svc: Service{}, trig: rules.CaptureEnd, want: false},
		{name: "prompt plus capture end stays on the fixture", svc: Service{NotesPrompt: notesPromptStub{}}, trig: rules.CaptureEnd, want: false},
		{name: "prompt plus client finalize stays on the fixture", svc: Service{NotesPrompt: notesPromptStub{}}, trig: rules.ClientFinalize, want: false},
		{name: "prompt plus silent backfill stays on the fixture", svc: Service{NotesPrompt: notesPromptStub{}}, trig: rules.SilentBackfill, want: false},
		{name: "prompt plus sync update uses serving notes", svc: Service{NotesPrompt: notesPromptStub{}}, trig: rules.SyncUpdate, want: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := tc.svc.usesServingNotes(Claim{Intent: Intent{Trigger: tc.trig}})
			if got != tc.want {
				t.Fatalf("usesServingNotes() = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestClassifyNoteActionErrorMarksInvalidPermanent(t *testing.T) {
	t.Parallel()
	classified := classifyNoteActionError(ErrInvalid)
	if !errors.Is(classified, ErrInvalid) {
		t.Fatalf("err = %v, want ErrInvalid", classified)
	}
	got, ok := errors.AsType[queue.Classified](classified)
	if !ok {
		t.Fatal("ErrInvalid was not classified for the queue")
	}
	if want := queue.Fail(CauseInvalid); got.Outcome() != want {
		t.Fatalf("outcome = %+v, want %+v", got.Outcome(), want)
	}
	for _, keep := range []error{ErrSourceChanged, queue.ErrLease, context.Canceled} {
		gotErr := classifyNoteActionError(keep)
		if !errors.Is(gotErr, keep) {
			t.Fatalf("classifyNoteActionError(%v) = %v, want %v", keep, gotErr, keep)
		}
		if _, isClassified := errors.AsType[queue.Classified](gotErr); isClassified {
			t.Fatalf("classifyNoteActionError(%v) unexpectedly classified", keep)
		}
	}
}
