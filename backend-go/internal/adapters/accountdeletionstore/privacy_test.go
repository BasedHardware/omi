// Verify owner invalidation and post-window sweep obligations across wipe transitions.
package accountdeletionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestDeletionInvalidatesAndSchedulesOnlyCompletedWipe(t *testing.T) {
	b, s, c, now, _ := setup(t)
	ctx := t.Context()
	id := fmt.Sprintf("%x", sha256.Sum256([]byte(c.Tenant())))
	token := b.Raw.Collection("batch_pipeline_privacy").Doc(id)
	var commits []time.Time
	b.Store.OnPrivacyCommits(func(_ context.Context, tokens []string, committed time.Time) {
		if len(tokens) != 1 || tokens[0] != id || committed.IsZero() {
			t.Fatal("missing owner invalidation")
		}
		commits = append(commits, committed)
	})
	var previous string
	verify := func(count int) {
		t.Helper()
		snap, err := token.Get(ctx)
		check(t, err)
		value, ok := snap.Data()["memo_token"].(string)
		if !ok || len(commits) != count || len(value) != 32 || value == previous || snap.Data()["memo_schema"] != int64(1) {
			t.Fatalf("transition %d did not rotate exactly once", count)
		}
		previous = value
	}
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 1})
	check(t, err)
	verify(1)
	check(t, s.Cancel(ctx, c, a.Job))
	verify(2)
	a, err = s.Request(ctx, c, api.Admission{EraseNow: true})
	check(t, err)
	verify(3)
	claim, err := s.Claim(ctx, c, a.Job)
	check(t, err)
	verify(4)
	check(t, s.Finish(ctx, c, claim, false))
	verify(5)
	intents := b.Raw.Collection("batch_privacy_late_sweeps")
	pending, err := intents.Documents(ctx).GetAll()
	check(t, err)
	if len(pending) != 0 {
		t.Fatal("premature sweep")
	}
	claim, err = s.Claim(ctx, c, a.Job)
	check(t, err)
	verify(6)
	check(t, s.Finish(ctx, c, claim, true))
	verify(7)
	if !errors.Is(s.Finish(ctx, c, claim, true), api.ErrBusy) || len(commits) != 7 {
		t.Fatal("replayed completion")
	}
	rows, err := intents.Documents(ctx).GetAll()
	check(t, err)
	if len(rows) != 1 {
		t.Fatalf("want one post-window sweep, got %d", len(rows))
	}
	row := rows[0].Data()
	marker, err := b.Raw.Collection(docstore.MarkerCollection).Doc(c.Tenant()).Get(ctx)
	check(t, err)
	changed, ok := row["changed_at"].(time.Time)
	if !ok || changed.IsZero() || changed.After(marker.UpdateTime) || row["uid"] != c.Tenant() || row["reason"] != "account_deleted" || row["conversation_id"] != "" ||
		row["execute_at"] != now.T.UTC().Add(10*time.Minute) || !rows[0].UpdateTime.Equal(marker.UpdateTime) {
		t.Fatalf("wrong scope, schedule or non-atomic sweep: %v, marker %v, intent %v", row, marker.UpdateTime, rows[0].UpdateTime)
	}
}
