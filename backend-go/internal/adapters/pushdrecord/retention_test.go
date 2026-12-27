package pushdrecord

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestRetainedRecovery(t *testing.T) {
	b, s := recordBench(t)
	s.Leases = LeaseSettings{Mode: "serve", ServePercent: "100"}
	ctx := t.Context()
	write(t, b, conversation, row{"record_lane_owner": "batch_live_v1"})
	begin(t, s, "held", false)
	fields := read(t, b, conversation)
	fields["finished_at"], fields[closedField] = time.Unix(9900, 0), true
	for _, marker := range []any{nil, false, "bad", time.Unix(9999, 0)} {
		fields["retained_without_transcription_at"] = marker
		write(t, b, conversation, fields)
		before, readErr := b.Raw.Doc(conversation).Get(ctx)
		if readErr != nil {
			t.Fatal(readErr)
		}
		for _, token := range []string{"held", "fresh"} {
			if ok, _, err := s.Begin(ctx, "owner", "capture", token); ok || !errors.Is(err, ErrRetained) {
				t.Fatalf("begin: %t %v", ok, err)
			}
		}
		if _, err := s.Renew(ctx, "owner", "capture", "held"); !errors.Is(err, ErrRetained) {
			t.Fatalf("renew: %v", err)
		}
		if _, _, err := s.Seal(ctx, "owner", "capture"); !errors.Is(err, ErrRetained) {
			t.Fatalf("seal: %v", err)
		}
		after, err := b.Raw.Doc(conversation).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if !before.UpdateTime.Equal(after.UpdateTime) || b.Exists(t, "batch_pipeline_prod_jobs/"+digest("record-lease-recovery-v1:owner:capture")) {
			t.Fatal("retained recovery changed custody")
		}
	}
}

func TestRetainedTokenReplayBudget(t *testing.T) {
	reads, writes := 0, 0
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads += count },
		Write:   func(_, _, _ string) { writes++ },
	})
	s := Store{Docs: b.Store, Producer: Producer{Pod: "pushd-test", StartedAt: 9900}}
	fields := row{"record_lane_owner": "batch_live_v1", sessionsField: row{"held": s.identity()}}
	for _, marked := range []bool{false, true} {
		if marked {
			fields["retained_without_transcription_at"] = nil
		}
		write(t, b, conversation, fields)
		reads, writes = 0, 0
		ok, _, err := s.Begin(t.Context(), "owner", "capture", "held")
		t.Logf("marked=%t registered=%t reads=%d writes=%d", marked, ok, reads, writes)
		if ok == marked || (marked && !errors.Is(err, ErrRetained)) || (!marked && err != nil) || reads != 3 || writes != 0 {
			t.Fatalf("unexpected token replay: %v", err)
		}
	}
}
