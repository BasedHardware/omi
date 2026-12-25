package conversations

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestBoundCompletedMinimumMustStillOweNotes(t *testing.T) {
	t.Parallel()
	row := map[string]any{
		"status":                   "completed",
		"finalization_job_id":      "current-job",
		"summary_title_provenance": "server_minimum",
	}
	structured := map[string]any{"title": "Recorded capture", "title_provenance": "server_minimum"}
	if !finalizerMinimum(row, structured, nil) {
		t.Fatal("the bound finalizer skipped an unfinished server minimum")
	}
	if finalizerMinimum(row, structured, []finalization.NoteSection{{Heading: "Recap", Body: "Existing summary"}}) {
		t.Fatal("a stored summary reopened notes debt")
	}
	row["relevance_decision"] = map[string]any{"verdict": "keep", "decided_by": "rule", "reason": "content_below_floor"}
	if finalizerMinimum(row, structured, nil) {
		t.Fatal("an intentional short-clip minimum reopened notes debt")
	}
	delete(row, "relevance_decision")
	row["pre_pairing_quarantined"] = true
	if finalizerMinimum(row, structured, nil) {
		t.Fatal("a pre-pairing quarantined row reopened notes debt")
	}
	if err := readable(true, row); !errors.Is(err, ErrRestricted) {
		t.Fatalf("readable on quarantined row: got %v, want ErrRestricted", err)
	}
	delete(row, "pre_pairing_quarantined")
	row["home_hidden_reason"] = "pre_account_untrusted_capture"
	if finalizerMinimum(row, structured, nil) {
		t.Fatal("a pre_account_untrusted_capture row reopened notes debt")
	}
	if err := readable(true, row); !errors.Is(err, ErrRestricted) {
		t.Fatalf("readable on quarantine-reason row: got %v, want ErrRestricted", err)
	}
	delete(row, "home_hidden_reason")
	delete(row, "finalization_job_id")
	if finalizerMinimum(row, structured, nil) {
		t.Fatal("a worker took unbound notes debt")
	}
}
