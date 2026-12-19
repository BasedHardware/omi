package pushdrecord

import (
	"errors"

	"testing"
	"time"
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
		if _, err := s.Seal(ctx, "owner", "capture"); !errors.Is(err, ErrRetained) {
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
