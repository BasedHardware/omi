package finalizationdocs

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
)

func pendingSyncRow(level any, present bool) document {
	row := document{
		"finalization_engine":      "pending",
		"finalization_owner_epoch": int64(1),
		"finalization_revision":    int64(0),
		"sync_content_revision":    int64(1),
		"status":                   "completed",
	}
	if present {
		row["data_protection_level"] = level
	}
	return row
}

func TestMissingProtectionLevelBinds(t *testing.T) {
	t.Parallel()
	ref := finalization.Ref{Owner: "owner", ID: "conversation"}
	if got := plannedSyncIntent(ref, pendingSyncRow(nil, false)); got.JobID == "" || got.Trigger != rules.SyncUpdate {
		t.Fatalf("missing level did not bind: %+v", got)
	}
	if plannedSyncIntent(ref, pendingSyncRow("enhanced", true)).JobID == "" {
		t.Fatal("explicit enhanced did not bind")
	}
	if plannedSyncIntent(ref, pendingSyncRow("standard", true)).JobID == "" {
		t.Fatal("explicit standard did not bind")
	}
	if plannedSyncIntent(ref, pendingSyncRow("private", true)).JobID != "" {
		t.Fatal("explicit private bound")
	}
	if plannedSyncIntent(ref, pendingSyncRow("other", true)).JobID != "" {
		t.Fatal("explicit other level bound")
	}
	locked := pendingSyncRow(nil, false)
	locked["is_locked"] = true
	if plannedSyncIntent(ref, locked).JobID != "" {
		t.Fatal("a locked row with a missing level bound")
	}
}
