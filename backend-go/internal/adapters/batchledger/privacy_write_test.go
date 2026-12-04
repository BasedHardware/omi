package batchledger

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestPrivacyAuthorityRotatesMemoWitnessAtomically(t *testing.T) {
	t.Parallel()
	f := setup(t)
	a := queue.AdmittingForTest(t, ownerID)
	ctx := t.Context()
	_, first := f.row(t, privacyPath)
	stale := first["memo_token"].(string)
	next, err := f.ledger.WritePrivacyAuthority(ctx, a, stale, PrivacyAuthority{Generation: 8, Blocked: true, Purging: true, MemoBlocked: true})
	if err != nil || !validMemoToken(next) || next == stale {
		t.Fatalf("memo rotation failed: %v", err)
	}
	version, current := f.row(t, privacyPath)
	if current["memo_token"] != next || current["memo_schema"] != int64(1) || current["generation"] != int64(8) ||
		current["blocked"] != true || current["purging"] != true || current["memo_blocked"] != true {
		t.Fatal("authority and memo witness did not publish together")
	}
	if _, err := f.ledger.WritePrivacyAuthority(ctx, a, stale, PrivacyAuthority{Generation: 8}); !errors.Is(err, ErrConflict) {
		t.Fatalf("stale token accepted: %v", err)
	}
	if latest, _ := f.row(t, privacyPath); !version.Equal(latest) {
		t.Fatal("stale writer changed the document")
	}
}
