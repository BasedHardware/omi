package entitlementstore_test

import (
	"bytes"
	"encoding/json"
	"encoding/json/jsontext"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Expected totals and ordered history come from backend/database/user_usage.py
// get_current_user_usage and _local_period_usage, run on these rows with
// backend/models/user_usage.py UserUsageResponse supplying response defaults.
func TestUsageAtLosAngelesYearEndMatchesPython(t *testing.T) {
	bench := docstoretest.Open(t)
	store := entitlementstore.NewUsage(bench.Store)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	// Local December runs from Dec 1 08:00 UTC up to (but excluding) Jan 1 08:00 UTC.
	now := time.Date(2026, 1, 1, 7, 30, 0, 0, time.UTC)
	for i, row := range []map[string]any{
		{"year": 2025, "month": 12, "day": 1, "hour": 7, "words_transcribed": 11},
		{"year": 2025, "month": 12, "day": 1, "hour": 8, "transcription_seconds": 13},
		{"year": 2025, "month": 12, "day": 31, "hour": 23, "speech_seconds": 17},
		{"year": 2026, "month": 1, "day": 1, "hour": 7, "words_transcribed": "19", "insights_gained": 2, "memories_created": nil},
		{"year": 2026, "month": 1, "day": 1, "hour": 8, "memories_created": 23},
		{"year": 2025, "month": 12, "day": 15, "memories_created": 29}, // Missing hour is skipped.
	} {
		seed(t, bench, "users/"+owner+"/hourly_usage/"+strconv.Itoa(i), row)
	}

	for period, want := range map[string]string{
		"monthly": `{
			"today":null, "yearly":null, "all_time":null,
			"monthly":{"transcription_seconds":13,"words_transcribed":19,"insights_gained":2,"memories_created":0,"speech_seconds":17},
			"history":[
				{"transcription_seconds":13,"words_transcribed":0,"insights_gained":0,"memories_created":0,"speech_seconds":0,"date":"2025-12-01"},
				{"transcription_seconds":0,"words_transcribed":19,"insights_gained":2,"memories_created":0,"speech_seconds":17,"date":"2025-12-31"}
			]
		}`,
		"yearly": `{
			"today":null, "monthly":null, "all_time":null,
			"yearly":{"transcription_seconds":13,"words_transcribed":30,"insights_gained":2,"memories_created":0,"speech_seconds":17},
			"history":[
				{"transcription_seconds":0,"words_transcribed":11,"insights_gained":0,"memories_created":0,"speech_seconds":0,"date":"2025-11-01"},
				{"transcription_seconds":13,"words_transcribed":19,"insights_gained":2,"memories_created":0,"speech_seconds":17,"date":"2025-12-01"}
			]
		}`,
	} {
		usage, err := store.Usage(t.Context(), call, period, "America/Los_Angeles", now)
		if err != nil {
			t.Fatalf("%s: %v", period, err)
		}
		raw, err := json.Marshal(usage)
		if err != nil {
			t.Fatal(err)
		}
		actual, expected := jsontext.Value(raw), jsontext.Value(want)
		if err := actual.Canonicalize(); err != nil {
			t.Fatal(err)
		}
		if err := expected.Canonicalize(); err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(actual, expected) {
			t.Errorf("%s: got %s, want %s", period, actual, expected)
		}
	}
}
