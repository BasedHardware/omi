package syncfinalization

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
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
			e := TextEvidence{Ref: ref, SyncRevision: 2, Profile: TextProfile, Words: 2, ResponseLanguage: "en", Timezone: "UTC", StartedAt: time.Unix(1, 0), Context: "test"}
			resolved := false
			resolve := TextNotes(func(context.Context, queue.Guarded, finalization.Claim, finalization.Conversation) (TextEvidence, error) {
				resolved = true
				return e, nil
			})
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
				e.Words = 1500
			case "empty":
				e.Context = "FULL TRANSCRIPT\n "
			case "actions":
				if _, err := resolve.ValidateActions(ctx, g, claim, row, []json.RawMessage{json.RawMessage("{}")}); !errors.Is(err, want) {
					t.Fatal("unvalidated action accepted")
				}
				return
			}
			plan, err := resolve.PrepareNotes(ctx, g, claim, row)
			if !errors.Is(err, want) || len(plan.Messages) != 0 {
				t.Fatalf("unsupported input produced a plan or wrong error: %v", err)
			}
			if resolved && name != "other_source" && name != "stale_evidence" && name != "unsupported_profile" && name != "agent" && name != "empty" {
				t.Fatal("read evidence before validating claim")
			}
		})
	}
}
