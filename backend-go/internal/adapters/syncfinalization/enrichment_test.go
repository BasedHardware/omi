package syncfinalization

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestEnrichmentPythonPrompt(t *testing.T) {
	data, err := os.ReadFile("testdata/enrichment_notes.json")
	if err != nil {
		t.Fatal(err)
	}
	var oracle struct {
		Hash  string `json:"system_sha256"`
		Cases map[string]struct {
			Input TextEvidence `json:"input"`
			User  string       `json:"user"`
		} `json:"cases"`
	}
	if err = json.Unmarshal(data, &oracle); err != nil {
		t.Fatal(err)
	}
	if len(oracle.Cases) < 4 || fmt.Sprintf("%x", sha256.Sum256([]byte(textSystem))) != oracle.Hash {
		t.Fatal("incomplete or stale Python oracle")
	}
	for name, c := range oracle.Cases {
		t.Run(name, func(t *testing.T) {
			c.Input.Profile = TextProfile
			for range 2 {
				plan, err := c.Input.plan()
				if err != nil || plan.RichSections || !plan.OpenLoopsEnabled || len(plan.Messages) != 2 ||
					plan.Messages[0] != (finalization.Message{Role: "system", Text: textSystem}) ||
					plan.Messages[1] != (finalization.Message{Role: "user", Text: c.User}) {
					t.Fatalf("Python one_shot_notes_prompt mismatch: %v", err)
				}
			}
		})
	}
}

func TestEnrichmentClaimBoundaries(t *testing.T) {
	ref := finalization.Ref{Owner: "owner", ID: "conversation"}
	job := finalization.JobID(ref, 1)
	live := queuetest.Guarded(t, ref.Owner, job)
	for _, name := range []string{"no_guard", "other_owner", "other_job", "wrong_revision", "byok", "live_byok", "not_sync", "discarded", "desktop", "cancelled", "other_source", "stale_evidence", "unsupported_profile", "agent", "empty", "actions"} {
		t.Run(name, func(t *testing.T) {
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			g := live
			claim := finalization.Claim{Epoch: 1, Intent: finalization.Intent{Ref: ref, Revision: 1, JobID: job, Trigger: rules.SyncUpdate}}
			row := finalization.Conversation{JobID: job, Revision: 1, SyncRevision: 2}
			row.Transcript = []json.RawMessage{json.RawMessage(`{"id":"s","text":"hello","speaker_id":1}`)}
			e := TextNotes{Ref: ref, SyncRevision: 2, Profile: TextProfile, Clock: clock.System{}, Language: "en", ResponseLanguage: "en", Timezone: "UTC", StartedAt: time.Unix(1, 0)}
			want := finalization.ErrInvalid
			switch name {
			case "no_guard":
				g = queue.Guarded{}
				want = queue.ErrLease
			case "other_owner":
				g = queuetest.Guarded(t, "another", job)
			case "other_job":
				g = queuetest.Guarded(t, ref.Owner, "another")
			case "wrong_revision":
				row.Revision++
			case "byok":
				claim.Intent.RequiresBYOK = true
			case "live_byok":
				claim.LiveBYOK = true
			case "not_sync":
				claim.Intent.Trigger = rules.CaptureEnd
			case "discarded":
				row.Discarded = true
			case "desktop":
				row.AppPlatform = "desktop"
			case "cancelled":
				cancel()
				want = context.Canceled
			case "other_source":
				e.Ref.ID = "other"
				want = finalization.ErrSourceChanged
			case "stale_evidence":
				e.SyncRevision--
				want = finalization.ErrSourceChanged
			case "unsupported_profile":
				e.Profile = "packet-v2"
			case "agent":
				row.Transcript[0] = json.RawMessage(`{"id":"s","speaker_id":1,"text":"` + strings.Repeat("word ", 1500) + `"}`)
			case "empty":
				row.Transcript = nil
			case "actions":
				counts := map[string]int{}
				e.Count = func(o TaskOutcome) { counts[string(o)]++ }
				raw := []json.RawMessage{json.RawMessage(`{"description":"wake","reminder_intent":{}}`), json.RawMessage(`{}`)}
				items, err := e.ValidateActions(ctx, g, claim, row, raw)
				if err != nil || len(items) != 1 || counts[string(ChangedReminder)] != 1 || counts[string(DroppedMalformed)] != 1 {
					t.Fatalf("a bad tag cost the task: %v, %v, %v", items, counts, err)
				}
				return
			}
			plan, err := e.PrepareNotes(ctx, g, claim, row)
			if !errors.Is(err, want) || len(plan.Messages) != 0 {
				t.Fatalf("unsupported input produced a plan or wrong error: %v", err)
			}
		})
	}
}

func TestEnrichmentResolvedPythonParity(t *testing.T) {
	var fixture struct {
		Now   time.Time         `json:"now"`
		Raw   []json.RawMessage `json:"raw"`
		Cases map[string]struct {
			Segments []json.RawMessage `json:"segments"`
			Started  time.Time         `json:"started_at"`
			Timezone string            `json:"timezone"`
			Owner    string            `json:"owner"`
			Language string            `json:"language"`
			User     string            `json:"user"`
			Words    int               `json:"words"`
			Actions  []map[string]any  `json:"actions"`
		} `json:"cases"`
	}
	data, err := os.ReadFile("testdata/enrichment_source.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &fixture); err != nil || len(fixture.Cases) != 3 {
		t.Fatalf("oracle: %v", err)
	}
	ref := finalization.Ref{Owner: "owner", ID: "conversation"}
	job := finalization.JobID(ref, 1)
	g := queuetest.Guarded(t, ref.Owner, job)
	claim := finalization.Claim{Epoch: 1, Intent: finalization.Intent{Ref: ref, Revision: 1, JobID: job, Trigger: rules.SyncUpdate}}
	for name, c := range fixture.Cases {
		t.Run(name, func(t *testing.T) {
			row := finalization.Conversation{JobID: job, Revision: 1, SyncRevision: 2, Transcript: c.Segments}
			n := TextNotes{Profile: TextProfile, Ref: ref, SyncRevision: 2, Clock: clock.Fixed{T: fixture.Now},
				StartedAt: c.Started, Timezone: c.Timezone, ProfileName: c.Owner, Language: c.Language, ResponseLanguage: c.Language}
			e, _, _, err := n.resolve(row.Transcript)
			if err != nil || e.Words != c.Words {
				t.Fatalf("word count %d != %d, %v", e.Words, c.Words, err)
			}
			plan, err := n.PrepareNotes(t.Context(), g, claim, row)
			if err != nil || len(plan.Messages) != 2 || plan.Messages[1].Text != c.User {
				t.Fatalf("prefix mismatch: %v", err)
			}
			actions, err := n.ValidateActions(t.Context(), g, claim, row, fixture.Raw)
			if err != nil {
				t.Fatal(err)
			}
			encoded, err := json.Marshal(actions)
			if err != nil {
				t.Fatal(err)
			}
			want, err := json.Marshal(c.Actions)
			if err != nil || string(want) != string(encoded) {
				t.Fatalf("actions mismatch: %s, %v", encoded, err)
			}
			n.SyncRevision++
			if _, err = n.ValidateActions(t.Context(), g, claim, row, fixture.Raw); !errors.Is(err, finalization.ErrSourceChanged) {
				t.Fatal("accepted stale action evidence")
			}
		})
	}
}

func TestEnrichmentRejectsUnsupportedEvidence(t *testing.T) {
	n := TextNotes{Timezone: "UTC", Language: "en"}
	first := json.RawMessage(`{"id":"a","speaker_id":1,"text":"one"}`)
	for _, v := range []string{
		`{"id":"a","speaker_id":2,"text":"duplicate"}`,
		`{"id":"b","speaker_id":1,"text":"two","speaker_id_scope":"other"}`,
		`{"id":"b","speaker_id":1,"text":"two","is_user":true}`,
		`{"id":"b","speaker_id":1,"text":"two","person_id":"named"}`,
		`{"id":"b","text":"two"}`,
	} {
		if _, _, _, err := n.resolve([]json.RawMessage{first, json.RawMessage(v)}); !errors.Is(err, finalization.ErrInvalid) {
			t.Fatal("accepted unsupported evidence")
		}
	}
}

func TestEnrichmentLocalDueFold(t *testing.T) {
	zone, err := time.LoadLocation("America/New_York")
	if err != nil {
		t.Fatal(err)
	}
	// ZoneInfo.replace(tzinfo=zone) chooses the earlier offset in both cases.
	for local, utc := range map[string]string{
		"2026-03-08T02:30:00": "2026-03-08T07:30:00Z",
		"2026-03-08T03:30:00": "2026-03-08T07:30:00Z",
		"2026-11-01T01:30:00": "2026-11-01T05:30:00Z",
		"2026-11-01T02:30:00": "2026-11-01T07:30:00Z",
	} {
		if got := parseDue(local, zone).UTC().Format(time.RFC3339); got != utc {
			t.Errorf("%s: got %s, want %s", local, got, utc)
		}
	}
}

func TestSpokenDueMatchesPython(t *testing.T) {
	var cases []struct {
		Token   string         `json:"token"`
		Words   string         `json:"words"`
		Heard   string         `json:"heard"`
		Person  string         `json:"person"`
		Capture string         `json:"capture"`
		Started time.Time      `json:"started"`
		Ended   time.Time      `json:"ended"`
		Now     time.Time      `json:"now"`
		IDs     []string       `json:"ids"`
		Due     map[string]any `json:"due"`
	}
	data, err := os.ReadFile("testdata/enrichment_spoken.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) < 60 {
		t.Fatalf("oracle: %d, %v", len(cases), err)
	}
	a, b := 30.0, 90.0
	for _, c := range cases {
		n := TextNotes{Timezone: c.Person, CaptureTimezone: c.Capture, StartedAt: c.Started, EndedAt: c.Ended}
		clock := n.spokenClock([]turn{{ID: "a", Text: c.Heard, Start: &a}, {ID: "b", Start: &b}}, c.Now)
		got, err := json.Marshal(clock.resolve(c.Token, c.Words, c.IDs))
		if err != nil {
			t.Fatal(err)
		}
		want, err := json.Marshal(c.Due)
		if err != nil || string(got) != string(want) {
			t.Errorf("%q at %s in %q: got %s, want %s", c.Token, c.Started, c.Heard, got, want)
		}
	}
}
