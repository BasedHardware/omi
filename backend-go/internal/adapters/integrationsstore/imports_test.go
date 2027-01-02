package integrationsstore

import "testing"

func TestImportJobCancellationPending(t *testing.T) {
	t.Parallel()
	row := map[string]any{"id": "job", "status": "cancelled"}
	for _, detail := range []bool{false, true} {
		delete(row, "cancellation_pending")
		if job, ok := jobView(row, detail); !ok || job.CancellationPending {
			t.Fatalf("legacy job: %+v, valid = %v", job, ok)
		}
		for _, pending := range []bool{false, true} {
			row["cancellation_pending"] = pending
			if job, ok := jobView(row, detail); !ok || job.CancellationPending != pending {
				t.Fatalf("pending = %v: %+v, valid = %v", pending, job, ok)
			}
		}
	}
}
