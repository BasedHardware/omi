// Keep mixed-class native claims bounded by the first eligible capture and
// the same tenant funding and readiness checks as the rest of the pack.
package sessionstore

import (
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestNativeClaimOnlyPullsEligiblePredecessors(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	var chunks []session.Chunk
	for i := 100; i <= 105; i++ {
		chunks = append(chunks, recordChunk(float64(i), strconv.Itoa(i), "recording"))
	}
	_, err := admitRecord(t, s, q, session.UploadDetails{
		Files: 1, Lane: "fresh", Kind: session.NativeRecord,
		RecordRanges: []session.RecordRange{{Start: 100, End: 106, Revision: 1}},
	}, chunks...)
	if err != nil {
		t.Fatal(err)
	}
	// 105 wins the seed by receipt time, but 103 starts the foreground pack.
	// 100 is platform-funded, 101 isn't due and 104 is not a predecessor.
	ctx := t.Context()
	if _, err = s.pool.Exec(ctx, `
		UPDATE queue_tenants SET entitlement_check_at=now();
		UPDATE session_chunks SET
			received_at=to_timestamp(CASE capture_start_s WHEN 105 THEN 200 WHEN 103 THEN 201 ELSE 2000 END),
			ready_at=CASE WHEN capture_start_s=101 THEN now()+interval '1 hour' ELSE now() END,
			metadata=CASE WHEN capture_start_s=100 THEN metadata ELSE metadata || '{"funding":"byok"}' END`); err != nil {
		t.Fatal(err)
	}
	leases, err := s.ClaimGPU(ctx, 4, 4, 10, time.Minute, 3)
	if err != nil {
		t.Fatal(err)
	}
	var got []float64
	for _, l := range leases {
		got = append(got, l.Chunk.CaptureStart)
	}
	if !slices.Equal(got, []float64{102, 103, 105}) {
		t.Fatalf("native pack = %v, want only the eligible earlier sibling and foreground chunks", got)
	}
}
