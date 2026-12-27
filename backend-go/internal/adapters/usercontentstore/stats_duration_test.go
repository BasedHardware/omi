package usercontentstore_test

import (
	"context"
	"math"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestPeopleStatsIgnoreNaNSegmentTimes(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	path := "users/" + b.owner + "/"
	b.setDoc(t, path+"people/friend", map[string]any{"name": "Friend", "id": "friend"})
	b.setDoc(t, path+"conversations/talk", map[string]any{"created_at": time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC), "discarded": false, "transcript_segments": []any{
		map[string]any{"person_id": "friend", "start": 0, "end": math.NaN()},
		map[string]any{"person_id": "friend", "start": 1, "end": 3},
	}})
	b.base.PersonView = func(row map[string]any, _ string) (map[string]any, error) { return row, nil }
	b.base.PrepareSpeech = func(context.Context, docstore.TenantReadTx, string, string, map[string]any, *int, bool) error {
		return nil
	}
	rows, _, err := b.base.People(ctx, call, usercontent.PersonOptions{Stats: true})
	if err != nil || len(rows) != 1 || rows[0]["talk_seconds"] != apix.Float(2) || rows[0]["conversation_count"] != 1 {
		t.Fatalf("people: %v, %v", rows, err)
	}
}
