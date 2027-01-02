package sessionstore

import (
	"slices"
	"testing"
)

// TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten keeps a recorded
// vendor path out of the sweep for the grace, hands each due path to one
// sweeper per grace, and refuses anything but a Soniox object path.
func TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	const file = "/files/0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11"
	const transcription = "/transcriptions/1b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11"
	for _, path := range []string{file, transcription, file} {
		if err := s.RecordSonioxStaging(ctx, path); err != nil {
			t.Fatal(err)
		}
	}
	for _, path := range []string{"/files/../keys", "/files/0B8A1C1E-58C7-4D65-9D44-8F1B0F0E6D11", "/other/0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11"} {
		if err := s.RecordSonioxStaging(ctx, path); err == nil {
			t.Errorf("recorded %q", path)
		}
	}
	if due, err := s.DueSonioxStaging(ctx, 10); err != nil || len(due) != 0 {
		t.Fatalf("swept a live pass: %v %v", due, err)
	}
	// The pass ended without removing either copy.
	if _, err := s.pool.Exec(ctx, "UPDATE soniox_staging SET retry_at=statement_timestamp()"); err != nil {
		t.Fatal(err)
	}
	due, err := s.DueSonioxStaging(ctx, 10)
	slices.Sort(due)
	if err != nil || !slices.Equal(due, []string{file, transcription}) {
		t.Fatalf("due = %v %v", due, err)
	}
	if again, err := s.DueSonioxStaging(ctx, 10); err != nil || len(again) != 0 {
		t.Fatalf("a failed DELETE was handed out again within the grace: %v %v", again, err)
	}
	if err := s.ForgetSonioxStaging(ctx, file); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, "UPDATE soniox_staging SET retry_at=statement_timestamp()"); err != nil {
		t.Fatal(err)
	}
	if due, err := s.DueSonioxStaging(ctx, 10); err != nil || !slices.Equal(due, []string{transcription}) {
		t.Fatalf("retry = %v %v", due, err)
	}
}
