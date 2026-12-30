package goalstore

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type beforeEdit func()

func (beforeEdit) BumpListVersion(context.Context, string) {}

func (f beforeEdit) Begin(context.Context, string) func(context.Context, bool) {
	f()
	return func(context.Context, bool) {}
}

// Both events happen after the initial existence check, before the edit.
func TestDeveloperEditCommitGuards(t *testing.T) {
	for _, event := range []string{"concurrent edit", "deletion"} {
		t.Run(event, func(t *testing.T) {
			b, s, call := fixture(t)
			seed(t, b, "/goals/a", goals.Document{"title": "old"})
			expected := "old"
			s.cache = beforeEdit(func() {
				if event == "concurrent edit" {
					expected = "new"
					seed(t, b, "/goals/a", goals.Document{"title": expected})
				} else if _, err := b.Raw.Doc("account_deletions/owner").Set(t.Context(), goals.Document{"wipe_status": "pending"}); err != nil {
					t.Fatal(err)
				}
			})
			_, err := s.WriteGoal(t.Context(), call, "patch", "a", goals.Document{"title": "stale"})
			if err == nil || event == "deletion" && !errors.Is(err, docstore.ErrOwnerDeleting) {
				t.Fatalf("edit error = %v", err)
			}
			snap, err := b.Raw.Doc("users/owner/goals/a").Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			if snap.Data()["title"] != expected {
				t.Fatal("unexpected edit")
			}
		})
	}
}
