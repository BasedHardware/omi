package queue

import "testing"

func TestHeartbeatPoolCoversEveryWorker(t *testing.T) {
	t.Parallel()
	// jobd defaults to 8. workerd allows 64. A cap of 4 cannot renew either
	// set inside one Lease/3 when a renew waits on lock_timeout.
	for _, workers := range []int{1, 4, 8, 64} {
		if got := int(heartbeatMaxConns(workers)); got < workers {
			t.Fatalf("workers=%d heartbeat conns=%d, want one per worker", workers, got)
		}
	}
}
