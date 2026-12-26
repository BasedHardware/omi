package main

import "testing"

func TestDeletionAdmission(t *testing.T) {
	t.Setenv("ACCOUNT_DELETION_GRACE_ENABLED", "true")
	for raw, want := range map[string]int{"": 14, "bad": 14, "-1": 0, "0": 0, "30": 30, "400": 365} {
		t.Setenv("ACCOUNT_DELETION_GRACE_WINDOW_DAYS", raw)
		got := deletionAdmission(true, false)
		if got.WindowDays != want || !got.Grace || got.EraseNow {
			t.Errorf("%q: %+v", raw, got)
		}
	}
	t.Setenv("ACCOUNT_DELETION_GRACE_ENABLED", " False ")
	if got := deletionAdmission(false, true); got.WindowDays != 0 || got.Grace || !got.EraseNow {
		t.Fatal(got)
	}
}
