package batchconv

import (
	"fmt"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// testSessionWriter's clock stands at Unix 200, in January 1970.
const running, over = int64(1000), int64(100)

// An upload that arrived locked and waited is saved open once its owner pays, and only then.
func TestLockedUploadOpensForARunningPaidPlan(t *testing.T) {
	plan := func(id, status string, end int64) map[string]any {
		return map[string]any{"plan": id, "status": status, "current_period_end": end}
	}
	with := func(sub map[string]any, key string, v any) map[string]any {
		sub[key] = v
		return sub
	}
	promo := func(id string, end int64) map[string]any {
		return map[string]any{"plan": id, "status": "active", "granted_at": time.Unix(50, 0), "expires_at": time.Unix(end, 0)}
	}
	for name, tc := range map[string]struct {
		subscription any
		promotion    map[string]any
		used         []any // transcription_seconds of this month's hours
		stored       map[string]any
		locked       bool
	}{
		"unlimited":                             {subscription: plan("unlimited_v2", "active", running)},
		"cancelled, still paid":                 {subscription: with(plan("unlimited", "active", running), "cancel_at_period_end", true)},
		"trial":                                 {subscription: with(plan("operator", "active", running), "trial_end", running)},
		"plus with hours":                       {subscription: plan("plus", "active", running), used: []any{int64(89000), nil, int64(999)}},
		"plus without hours":                    {subscription: plan("plus", "active", running), used: []any{int64(89000), int64(1000)}, locked: true},
		"plus, usage unreadable":                {subscription: plan("plus", "active", running), used: []any{"many"}, locked: true},
		"period over":                           {subscription: plan("unlimited_v2", "active", over), locked: true},
		"inactive":                              {subscription: plan("unlimited_v2", "inactive", running), locked: true},
		"ended by a refund or a failed payment": {subscription: plan("basic", "active", 0), locked: true},
		"never paid":                            {locked: true},
		"plan unreadable":                       {subscription: "broken", locked: true},
		"promotion or prepaid plan":             {subscription: plan("basic", "active", 0), promotion: promo("unlimited_v2", running)},
		"promotion after the paid plan":         {subscription: plan("unlimited", "active", over), promotion: promo("unlimited_v2", running)},
		"promotion over":                        {promotion: promo("unlimited_v2", over), locked: true},
		"promotion revoked":                     {promotion: with(promo("unlimited_v2", running), "status", "revoked"), locked: true},
		"promotion not started":                 {promotion: with(promo("unlimited_v2", running), "granted_at", time.Unix(running-1, 0)), locked: true},
		"plus promotion without hours":          {promotion: promo("plus", running), used: []any{int64(90000)}, locked: true},
		"promotion beside a plan without end":   {subscription: map[string]any{"plan": "unlimited", "status": "active"}, promotion: promo("unlimited_v2", running), locked: true},
		"promotion beside an unreadable plan":   {subscription: "broken", promotion: promo("unlimited_v2", running), locked: true},
		"deferred row":                          {subscription: plan("unlimited_v2", "active", running), stored: map[string]any{"processing_deferred": true}, locked: true},
	} {
		t.Run(name, func(t *testing.T) {
			db, ctx := docstoretest.Open(t), t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			owner := map[string]any{"data_protection_level": "standard"}
			if tc.subscription != nil {
				owner["subscription"] = tc.subscription
			}
			if tc.promotion != nil {
				owner["subscription_promo"] = tc.promotion
			}
			if _, err := user.Set(ctx, owner); err != nil {
				t.Fatal(err)
			}
			for i, seconds := range tc.used {
				hour := map[string]any{"year": 1970, "month": 1, "day": 1, "hour": i, "transcription_seconds": seconds}
				if _, err := user.Collection("hourly_usage").Doc(fmt.Sprintf("1970-01-01-%02d", i)).Set(ctx, hour); err != nil {
					t.Fatal(err)
				}
			}
			row, stored, flush := lockedUpload(t, db)
			if len(tc.stored) > 0 {
				edited := stored()
				maps.Copy(edited, tc.stored)
				if _, err := user.Collection("conversations").Doc(row.ID).Set(ctx, edited); err != nil {
					t.Fatal(err)
				}
			}
			if stored()["is_locked"] != true {
				t.Fatal("the upload arrived locked")
			}
			flush(1)
			if got := stored(); got["is_locked"] != tc.locked || got["has_content"] != true {
				t.Fatalf("is_locked=%v has_content=%v, want locked %v with its words", got["is_locked"], got["has_content"], tc.locked)
			}
			hours, err := user.Collection("hourly_usage").Documents(ctx).GetAll()
			if err != nil || len(hours) != len(tc.used) {
				t.Fatalf("opening booked usage: %d hours, %v", len(hours), err)
			}
		})
	}
}

// Words saved while the plan could not be read stay locked, and the next words ask again.
func TestLockedUploadAsksForThePlanAgain(t *testing.T) {
	db, ctx := docstoretest.Open(t), t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	set := func(subscription any) {
		t.Helper()
		if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard", "subscription": subscription}); err != nil {
			t.Fatal(err)
		}
	}
	set("broken")
	_, stored, flush := lockedUpload(t, db)
	if flush(1); stored()["is_locked"] != true {
		t.Fatal("an unreadable plan opened the conversation")
	}
	set(map[string]any{"plan": "unlimited_v2", "status": "active", "current_period_end": running})
	if flush(2); stored()["is_locked"] != false {
		t.Fatal("the next words did not ask again")
	}
}

func lockedUpload(t *testing.T, db docstoretest.Bench) (session.Session, func() map[string]any, func(revision int64)) {
	t.Helper()
	ctx, writer, a := t.Context(), testSessionWriter(t, db, map[string]int{}), queuetest.Admitting(t, testSessionOwner)
	row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, FirstFlush: true}
	row.Metadata.Locked = true
	target, err := writer.Initialize(ctx, a, row)
	if err != nil {
		t.Fatal(err)
	}
	row.ConversationID, row.Protection, row.ConversationVersion = target.ID, target.Protection, target.Version
	stored := func() map[string]any {
		t.Helper()
		snap, readErr := db.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc(target.ID).Get(ctx)
		if readErr != nil {
			t.Fatal(readErr)
		}
		return snap.Data()
	}
	return row, stored, func(revision int64) {
		t.Helper()
		row.Revision = revision
		chunk := sessionResult(row, 100, "speech")
		chunk.ReceivedAt = time.Unix(110, 0)
		if flushErr := writer.Flush(ctx, a, row, []session.Chunk{chunk}); flushErr != nil {
			t.Fatal(flushErr)
		}
		row.FirstFlush = false
	}
}
