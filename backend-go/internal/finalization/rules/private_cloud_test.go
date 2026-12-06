package rules

import "testing"

func TestPrivateCloudMissingIsEnabled(t *testing.T) {
	t.Parallel()
	if !PrivateCloudSyncEnabled(false, false) || !PrivateCloudSyncEnabled(true, true) {
		t.Fatal("missing and explicit true must be enabled")
	}
	if PrivateCloudSyncEnabled(true, false) {
		t.Fatal("explicit false must deny")
	}
}

func TestPrivateCloudExplicitFalseSkips(t *testing.T) {
	t.Parallel()
	if StrandedPrivateCloudRepair("batch_live_v1", false, false, true, false, false) {
		t.Fatal("explicit user false must not backfill")
	}
	if StrandedPrivateCloudRepair("batch_live_v1", true, false, false, false, false) {
		t.Fatal("explicit conversation false is not a stranded missing flag")
	}
}

func TestStrandedMissingFlagBackfill(t *testing.T) {
	t.Parallel()
	if !StrandedPrivateCloudRepair("batch_live_v1", false, false, false, false, false) {
		t.Fatal("absent conversation and user flags must schedule")
	}
	if !StrandedPrivateCloudRepair("batch_live_v1", false, false, true, true, false) {
		t.Fatal("absent conversation flag with user true must schedule")
	}
	if StrandedPrivateCloudRepair("batch_live_v1", false, false, false, false, true) {
		t.Fatal("custom STT must still skip")
	}
	if StrandedPrivateCloudRepair("ordinary", false, false, false, false, false) {
		t.Fatal("non-batch lane is not this fence")
	}
}
